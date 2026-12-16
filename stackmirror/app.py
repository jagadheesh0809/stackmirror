from pathlib import Path
from io import BytesIO
import json
import os
from typing import Any

from flask import Flask, jsonify, make_response, redirect, render_template, request, send_file, url_for

from ai_service import AIAnalysisError, analyze_finding
from reports import build_html_report, build_report
from scanner import scan_repository

BASE_DIR = Path(__file__).resolve().parent
DEMO_REPO = BASE_DIR / "demo_repo"
app = Flask(__name__)
app.config.from_mapping(
    SCAN_MAX_FILES=10_000,
    SCAN_MAX_FILE_SIZE=1_000_000,
    SCAN_MAX_TOTAL_BYTES=20_000_000,
)
_latest_scan: dict[str, Any] | None = None


def normalize_scan_result(scan: dict[str, Any]) -> dict[str, Any]:
    """Adapt scanner results for the existing dashboard without changing scanner evidence."""
    rows = []
    for index, result in enumerate(scan.get("results", []), start=1):
        rows.append({**result, "id": index, "severity": None, "confidence": None})

    matched_routes = {
        (row["backend_method"], row["backend_route"])
        for row in rows
        if row["status"] in {"Exact match", "Pattern match"}
        and row.get("backend_method")
        and row.get("backend_route")
    }
    return {
        **scan,
        "matched_backend_endpoints_count": len(matched_routes),
        "results": rows,
    }


def _error(message: str, status: int):
    return jsonify({"error": message}), status


def _scan_and_cache(repo_path: str) -> dict[str, Any]:
    global _latest_scan

    try:
        root = Path(repo_path.strip()).expanduser().resolve()
    except (OSError, RuntimeError) as exc:
        raise ValueError("Repository path cannot be resolved.") from exc
    if not root.is_dir():
        raise ValueError("Repository path must be an existing directory.")
    if not os.access(root, os.R_OK | os.X_OK):
        raise ValueError("Repository folder is not readable.")

    _latest_scan = normalize_scan_result(
        scan_repository(
            root,
            max_files=app.config["SCAN_MAX_FILES"],
            max_file_size=app.config["SCAN_MAX_FILE_SIZE"],
            max_total_bytes=app.config["SCAN_MAX_TOTAL_BYTES"],
        )
    )
    return _latest_scan


@app.get("/")
def index():
    return render_template("index.html", demo_path=str(DEMO_REPO), initial_error=None)


@app.get("/scan")
def legacy_scan_page():
    return index()


@app.post("/scan")
def legacy_scan_form():
    repo_path = request.form.get("repo_path", "")
    if not repo_path.strip():
        return render_template(
            "index.html",
            demo_path=str(DEMO_REPO),
            initial_error="Choose a repository folder path.",
        ), 400

    try:
        _scan_and_cache(repo_path)
    except ValueError as exc:
        return render_template(
            "index.html",
            demo_path=str(DEMO_REPO),
            initial_error=str(exc),
        ), 400
    except OSError:
        app.logger.exception("Failed to scan repository")
        return render_template(
            "index.html",
            demo_path=str(DEMO_REPO),
            initial_error="Unable to read the repository. Check folder and file permissions.",
        ), 500

    return redirect(url_for("index"))


@app.post("/api/scan")
def api_scan():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("Send a JSON object containing repo_path.", 400)

    repo_path = payload.get("repo_path")
    if not isinstance(repo_path, str) or not repo_path.strip():
        return _error("repo_path must be a non-empty path string.", 400)

    try:
        scan = _scan_and_cache(repo_path)
    except ValueError as exc:
        return _error(str(exc), 400)
    except OSError:
        app.logger.exception("Failed to scan repository")
        return _error("Unable to read the repository. Check folder and file permissions.", 500)

    return jsonify(scan)


@app.get("/api/results")
def api_results():
    return jsonify({"scan": _latest_scan})


@app.post("/api/ai/explain")
def explain_finding():
    if _latest_scan is None:
        return _error("Run a successful scan before requesting an explanation.", 404)

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("Send a JSON object containing finding_id.", 400)
    finding_id = payload.get("finding_id")
    if isinstance(finding_id, bool) or not isinstance(finding_id, int) or finding_id < 1:
        return _error("finding_id must be a positive integer.", 400)

    finding = next(
        (item for item in _latest_scan["results"] if item["id"] == finding_id),
        None,
    )
    if finding is None:
        return _error("That finding does not exist in the latest scan.", 404)
    if finding["status"] == "Exact match":
        return _error(
            "AI explanations are available for potential mismatches and unverified calls.",
            409,
        )

    try:
        explanation = analyze_finding(finding)
    except AIAnalysisError as exc:
        return _error(exc.public_message, exc.status_code)

    _latest_scan.setdefault("ai_analyses", {})[str(finding_id)] = explanation
    finding["ai_analysis"] = explanation
    return jsonify({"finding_id": finding_id, **explanation})


@app.get("/api/reports/json")
def json_report():
    if _latest_scan is None:
        return _error("Run a successful scan before downloading a report.", 404)
    content = BytesIO(
        (json.dumps(build_report(_latest_scan), indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    )
    response = send_file(
        content,
        mimetype="application/json",
        as_attachment=True,
        download_name="stackmirror-scan-report.json",
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/reports/html")
def html_report():
    if _latest_scan is None:
        return _error("Run a successful scan before downloading a report.", 404)
    response = make_response(build_html_report(_latest_scan))
    response.headers["Content-Type"] = "text/html; charset=utf-8"
    response.headers["Content-Disposition"] = (
        'attachment; filename="stackmirror-scan-report.html"'
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'unsafe-inline';"
    )
    return response


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8000, debug=False)
