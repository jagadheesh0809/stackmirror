"""Sanitized standalone JSON and HTML scan-report generation."""

from __future__ import annotations

from html import escape
import re
from typing import Any

REPORT_SCHEMA_VERSION = "1.0"
_SECRET_PATTERNS = (
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*"),
    re.compile(r"\b(?:gsk_|sk-|gh[pousr]_|github_pat_)[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}\b"),
)


def _sanitize(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _sanitize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_sanitize(item) for item in value]
    if isinstance(value, str):
        for pattern in _SECRET_PATTERNS:
            value = pattern.sub("[REDACTED]", value)
    return value


def _relative_repository_label(scan: dict[str, Any]) -> str:
    label = str(scan.get("repository_label") or "repository")
    label = label.replace("\\", "/").rstrip("/").split("/")[-1]
    return label or "repository"


def build_report(scan: dict[str, Any]) -> dict[str, Any]:
    """Return a report DTO containing no absolute paths or source excerpts."""
    results = []
    analyses = scan.get("ai_analyses", {})
    for index, item in enumerate(scan.get("results", []), start=1):
        report_finding = {
                "id": item.get("id", index),
                "status": item.get("status", "Unverified"),
                "match_type": item.get("match_type"),
                "frontend": {
                    "method": item.get("frontend_method"),
                    "route": item.get("frontend_route"),
                    "file": item.get("frontend_file"),
                    "line": item.get("frontend_line"),
                },
                "backend": {
                    "method": item.get("backend_method"),
                    "route": item.get("backend_route"),
                    "file": item.get("backend_file"),
                    "line": item.get("backend_line"),
                },
                "reason": item.get("reason") or item.get("message"),
                "severity": item.get("severity"),
                "suggested_steps": (
                    "Compare the controller and client mappings, confirm HTTP "
                    "method and gateway/base-path behavior, then verify the "
                    "endpoint in the application contract."
                ),
            }
        ai_analysis = item.get("ai_analysis") or analyses.get(str(report_finding["id"]))
        if ai_analysis:
            report_finding["ai_analysis"] = ai_analysis
        results.append(report_finding)

    return _sanitize({
        "schema_version": REPORT_SCHEMA_VERSION,
        "scan_timestamp": scan.get("scan_timestamp"),
        "repository": _relative_repository_label(scan),
        "scanner_version": scan.get("scanner_version"),
        "files_scanned": scan.get("files_scanned_count", 0),
        "summary": {
            "frontend_api_calls": scan.get("frontend_calls_count", 0),
            "backend_routes": scan.get("backend_endpoints_count", 0),
            "exact_matches": scan.get("exact_matches_count", 0),
            "pattern_matches": scan.get("pattern_matches_count", 0),
            "potential_mismatches": scan.get("potential_mismatches_count", 0),
            "unverified_calls": scan.get("unverified_calls_count", 0),
            "skipped_files": scan.get("skipped_file_count", 0),
        },
        "findings": results,
        "warnings": list(scan.get("warnings", [])),
        "unresolved_items": [
            item for item in results if item["status"] == "Unverified"
        ],
        "limitations": list(scan.get("limitations", [])),
        "analysis_notice": (
            "Static-analysis results only. Potential mismatches are not "
            "confirmed runtime failures."
        ),
    })


def build_html_report(scan: dict[str, Any]) -> str:
    report = build_report(scan)
    safe = lambda value: escape(str(value if value is not None else "Unavailable"), quote=True)
    summary = report["summary"]
    cards = [
        ("Files scanned", report["files_scanned"]),
        ("Frontend API calls", summary["frontend_api_calls"]),
        ("Backend routes", summary["backend_routes"]),
        ("Exact matches", summary["exact_matches"]),
        ("Pattern matches", summary["pattern_matches"]),
        ("Potential mismatches", summary["potential_mismatches"]),
        ("Unverified calls", summary["unverified_calls"]),
    ]
    cards_html = "".join(
        f'<article><span>{safe(label)}</span><strong>{safe(value)}</strong></article>'
        for label, value in cards
    )

    rows = []
    for finding in report["findings"]:
        frontend = finding["frontend"]
        backend = finding["backend"]
        status_class = re.sub(r"[^a-z-]", "", finding["status"].lower().replace(" ", "-"))
        backend_route = (
            f'{safe(backend["method"])} {safe(backend["route"])}'
            if backend.get("method") or backend.get("route")
            else "No backend route identified"
        )
        ai = finding.get("ai_analysis")
        ai_html = "<span>Not requested</span>"
        if ai and isinstance(ai.get("analysis"), dict):
            analysis = ai["analysis"]
            causes = "".join(f"<li>{safe(cause)}</li>" for cause in analysis.get("possible_causes", []))
            steps = "".join(f"<li>{safe(step)}</li>" for step in analysis.get("suggested_steps", []))
            uncertainties = "".join(
                f"<li>{safe(item)}</li>" for item in analysis.get("uncertainties", [])
            )
            fix = analysis.get("suggested_fix", {})
            code_example = fix.get("code_example", "")
            ai_html = (
                '<details><summary>AI-generated explanation</summary>'
                f'<p><strong>{safe(analysis.get("summary"))}</strong></p>'
                f'<p>{safe(analysis.get("why_it_matters"))}</p>'
                f'<p>{safe(analysis.get("evidence_assessment"))}</p>'
                f'<p><strong>Possible causes</strong></p><ul>{causes or "<li>None supplied.</li>"}</ul>'
                f'<p><strong>Suggested steps</strong></p><ul>{steps or "<li>None supplied.</li>"}</ul>'
                f'<p><strong>Suggested fix:</strong> {safe(fix.get("description"))}</p>'
                f'<p><strong>File:</strong> {safe(fix.get("file"))}</p>'
                f'<pre>{safe(code_example)}</pre>'
                f'<p><strong>Confidence (estimate):</strong> {safe(analysis.get("confidence"))}</p>'
                f'<p><strong>Uncertainties</strong></p><ul>{uncertainties or "<li>None supplied.</li>"}</ul>'
                f'<small>Model: {safe(ai.get("model"))} · Analyzed: {safe(ai.get("analyzed_at"))}</small>'
                "</details>"
            )
        rows.append(
            "<tr>"
            f'<td><span class="status {safe(status_class)}">{safe(finding["status"])}</span></td>'
            f'<td><strong>{safe(frontend["method"])} {safe(frontend["route"])}</strong>'
            f'<small>{safe(frontend["file"])}{":" + safe(frontend["line"]) if frontend.get("line") else ""}</small></td>'
            f'<td><strong>{backend_route}</strong>'
            f'<small>{safe(backend["file"])}{":" + safe(backend["line"]) if backend.get("line") else ""}</small></td>'
            f'<td>{safe(finding["reason"])}</td>'
            f'<td>{safe(finding["suggested_steps"])}</td>'
            f"<td>{ai_html}</td>"
            "</tr>"
        )
    if not rows:
        rows.append('<tr><td colspan="6">No API calls were detected in supported source patterns.</td></tr>')

    warnings_html = "".join(f"<li>{safe(warning)}</li>" for warning in report["warnings"])
    limitations_html = "".join(
        f"<li>{safe(limitation)}</li>" for limitation in report["limitations"]
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';">
<title>StackMirror scan report</title>
<style>
body{{margin:0;padding:32px;background:#0a1020;color:#e8edf7;font:14px/1.6 system-ui,sans-serif}}
main{{max-width:1280px;margin:auto}}h1{{margin:.2em 0}}h2{{margin-top:30px;font-size:18px}}
.muted,small{{color:#9ba9c0}}.notice{{padding:12px;border:1px solid #6d5933;background:#2c2519;border-radius:8px;color:#f5ce83}}
.metrics{{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:10px;margin:20px 0}}
article{{padding:13px;border:1px solid #2b3850;border-radius:9px;background:#121b2c}}
article span,article strong{{display:block}}article span{{color:#aab7ca;font-size:12px}}article strong{{font-size:23px;margin-top:8px}}
.table-wrap{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;min-width:920px;background:#111a2a}}
th,td{{padding:12px;text-align:left;vertical-align:top;border-bottom:1px solid #2b3549}}th{{color:#aab7ca;font-size:11px;text-transform:uppercase}}
small{{display:block;overflow-wrap:anywhere;margin-top:5px}}td{{overflow-wrap:anywhere}}
.status{{display:inline-block;padding:4px 8px;border-radius:20px;font-size:11px;white-space:nowrap}}
.exact-match{{background:#163b30;color:#7ce6bc}}.pattern-match{{background:#1b3440;color:#8edbf0}}
.potential-mismatch{{background:#45232d;color:#ffa2ae}}.unverified{{background:#43351e;color:#ffd18b}}
details{{margin-top:5px}}details summary{{cursor:pointer;color:#c9c1ff}}pre{{white-space:pre-wrap;overflow-wrap:anywhere}}
li{{margin:6px 0;color:#b6c1d3}}
@media(max-width:600px){{body{{padding:18px}}}}
</style>
</head>
<body><main>
<p class="muted">StackMirror · Static repository analysis</p>
<h1>Scan report</h1>
<p>Repository: <strong>{safe(report["repository"])}</strong> · Scan time: {safe(report["scan_timestamp"])}</p>
<p class="notice">{safe(report["analysis_notice"])}</p>
<section class="metrics" aria-label="Summary">{cards_html}</section>
<h2>API findings</h2>
<div class="table-wrap"><table><thead><tr><th>Status</th><th>Frontend evidence</th><th>Backend evidence</th><th>Rule-based reason</th><th>Suggested next steps</th><th>Optional AI analysis</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></div>
<h2>Scan warnings</h2><ul>{warnings_html or "<li>None.</li>"}</ul>
<h2>Known limitations</h2><ul>{limitations_html}</ul>
</main></body></html>"""
