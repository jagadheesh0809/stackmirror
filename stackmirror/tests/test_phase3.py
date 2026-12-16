import json
import os
from pathlib import Path
import tempfile
import unittest

import app as dashboard
from reports import build_html_report, build_report
from route_matching import normalize_route, routes_compatible
from scanner import scan_repository


class RouteMatchingTests(unittest.TestCase):
    def test_normalizes_leading_trailing_and_repeated_slashes(self):
        self.assertEqual(normalize_route("api//users/"), "/api/users")

    def test_route_variables_match_variable_and_concrete_segments(self):
        self.assertTrue(routes_compatible("/users/{id}", "/users/123"))
        self.assertTrue(routes_compatible("/users/:id", "/users/{userId}"))
        self.assertFalse(routes_compatible("/users/{id}", "/users/123/orders"))


class ScannerPhase3Tests(unittest.TestCase):
    def test_realistic_frontend_backend_fixture(self):
        fixture = Path(__file__).parent / "fixtures" / "phase3"
        scan = scan_repository(fixture)

        self.assertEqual(scan["frontend_calls_count"], 2)
        self.assertEqual(scan["backend_endpoints_count"], 2)
        self.assertEqual(scan["exact_matches_count"], 1)
        self.assertEqual(scan["pattern_matches_count"], 1)
        self.assertEqual(
            {result["status"] for result in scan["results"]},
            {"Exact match", "Pattern match"},
        )

    def scan_source(self, frontend="", backend="", extras=None, **limits):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        if frontend:
            (root / "client.js").write_text(frontend, encoding="utf-8")
        if backend:
            java = root / "src" / "main" / "java" / "DemoController.java"
            java.parent.mkdir(parents=True, exist_ok=True)
            java.write_text(backend, encoding="utf-8")
        for name, content in (extras or {}).items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        return root, scan_repository(root, **limits)

    def test_shared_base_url_and_axios_instance_resolve_exact_match(self):
        _, scan = self.scan_source(
            frontend=(
                'const API_BASE = "/api";\n'
                "const apiClient = axios.create({ baseURL: API_BASE });\n"
                'apiClient.get("/users");\n'
            ),
            backend=(
                '@RequestMapping("/api")\n'
                "public class UserController {\n"
                '  @GetMapping("/users")\n'
                "  public Object users() { return null; }\n"
                "}\n"
            ),
        )
        self.assertEqual(scan["exact_matches_count"], 1)
        self.assertEqual(scan["results"][0]["frontend_route"], "/api/users")
        self.assertEqual(scan["results"][0]["status"], "Exact match")

    def test_template_parameter_matches_spring_path_variable(self):
        _, scan = self.scan_source(
            frontend='fetch(`/api/users/${userId}`);\n',
            backend=(
                '@RequestMapping("/api/users")\n'
                "public class UserController {\n"
                '  @GetMapping("/{id}")\n'
                "  public Object user() { return null; }\n"
                "}\n"
            ),
        )
        self.assertEqual(scan["pattern_matches_count"], 1)
        self.assertEqual(scan["results"][0]["status"], "Pattern match")

    def test_static_fetch_method_and_request_mapping_arrays(self):
        _, scan = self.scan_source(
            frontend='fetch("/api/orders", { method: "POST" });\n',
            backend=(
                "public class OrderController {\n"
                '  @RequestMapping(path = {"/api/orders", "/api/purchases"}, '
                "method = RequestMethod.POST)\n"
                "  public Object create() { return null; }\n"
                "}\n"
            ),
        )
        self.assertEqual(scan["exact_matches_count"], 1)
        self.assertEqual(scan["backend_endpoints_count"], 2)

    def test_trailing_slash_is_normalized_and_method_mismatch_is_reported(self):
        _, scan = self.scan_source(
            frontend='axios.post("/api/items/");\n',
            backend=(
                "public class ItemController {\n"
                '  @GetMapping("/api/items")\n'
                "  public Object items() { return null; }\n"
                "}\n"
            ),
        )
        self.assertEqual(scan["potential_mismatches_count"], 1)
        result = scan["results"][0]
        self.assertEqual(result["status"], "Potential mismatch")
        self.assertIn("GET instead of POST", result["reason"])

    def test_missing_route_is_potential_mismatch_not_confirmed_bug(self):
        _, scan = self.scan_source(frontend='axios.get("/api/missing");\n')
        result = scan["results"][0]
        self.assertEqual(result["status"], "Potential mismatch")
        self.assertIn("not a confirmed runtime defect", result["reason"])

    def test_unresolved_template_is_unverified(self):
        _, scan = self.scan_source(frontend="fetch(`${getApiRoot()}/users`);\n")
        self.assertEqual(scan["unverified_calls_count"], 1)
        self.assertIsNone(scan["results"][0]["frontend_route"])

    def test_unknown_gateway_prefix_is_unverified_with_candidate(self):
        _, scan = self.scan_source(
            frontend='axios.get("/gateway/api/v1/users");\n',
            backend=(
                "public class UserController {\n"
                '  @GetMapping("/users")\n'
                "  public Object users() { return null; }\n"
                "}\n"
            ),
        )
        result = scan["results"][0]
        self.assertEqual(result["status"], "Unverified")
        self.assertEqual(result["backend_route"], "/users")
        self.assertIn("gateway rewrites", result["reason"])

    def test_request_mapping_without_known_method_is_unverified(self):
        _, scan = self.scan_source(
            frontend='fetch("/api/status");\n',
            backend=(
                "public class StatusController {\n"
                '  @RequestMapping("/api/status")\n'
                "  public Object status() { return null; }\n"
                "}\n"
            ),
        )
        self.assertEqual(scan["results"][0]["status"], "Unverified")
        self.assertIsNone(scan["results"][0]["backend_method"])

    def test_distinct_identical_calls_on_one_line_are_preserved(self):
        _, scan = self.scan_source(
            frontend='axios.get("/api/items"); axios.get("/api/items");\n'
        )
        self.assertEqual(scan["frontend_calls_count"], 2)

    def test_gitignore_and_generated_directories_are_excluded(self):
        root, _ = self.scan_source(
            frontend='axios.get("/api/visible");\n',
            extras={
                ".gitignore": "ignored.js\nnested/\n",
                "ignored.js": 'axios.get("/api/ignored");\n',
                "nested/hidden.js": 'axios.get("/api/hidden");\n',
                "node_modules/dependency.js": 'axios.get("/api/dependency");\n',
            },
        )
        scan = scan_repository(root)
        self.assertEqual(scan["frontend_calls_count"], 1)
        self.assertEqual(scan["files_scanned_count"], 1)

    def test_file_count_and_file_size_limits_are_reported(self):
        root, _ = self.scan_source(
            frontend='axios.get("/one");\n',
            extras={"other.ts": 'axios.get("/two");\n'},
            max_files=1,
        )
        limited = scan_repository(root, max_files=1)
        self.assertEqual(limited["files_scanned_count"], 1)
        self.assertTrue(any("File-count limit" in warning for warning in limited["warnings"]))

        large_root, _ = self.scan_source(frontend='axios.get("/large");\n', max_file_size=4)
        large = scan_repository(large_root, max_file_size=4)
        self.assertEqual(large["files_scanned_count"], 0)
        self.assertGreater(large["skipped_file_count"], 0)

    def test_total_byte_limit_is_enforced(self):
        root, _ = self.scan_source(
            frontend='fetch("/one");\n',
            extras={"other.ts": 'fetch("/two");\n'},
            max_total_bytes=4,
        )
        scan = scan_repository(root, max_total_bytes=4)
        self.assertEqual(scan["files_scanned_count"], 0)
        self.assertTrue(any("size limits" in warning for warning in scan["warnings"]))

    def test_frontend_only_repository_is_supported(self):
        _, scan = self.scan_source(frontend='fetch("/api/users");\n')
        self.assertEqual(scan["frontend_calls_count"], 1)
        self.assertEqual(scan["backend_endpoints_count"], 0)

    def test_duplicate_call_sites_on_one_line_are_not_collapsed(self):
        _, scan = self.scan_source(
            frontend='axios.get("/one"); axios.get("/two");\n'
        )
        self.assertEqual(scan["frontend_calls_count"], 2)

    def test_symlink_source_outside_repository_is_not_followed(self):
        with tempfile.TemporaryDirectory() as external:
            outside = Path(external) / "outside.js"
            outside.write_text('axios.get("/secret");\n', encoding="utf-8")
            root, _ = self.scan_source(frontend='fetch("/local");\n')
            try:
                os.symlink(outside, root / "linked.js")
            except OSError:
                self.skipTest("Symbolic links are unavailable in this environment.")
            scan = scan_repository(root)
            self.assertEqual(scan["frontend_calls_count"], 1)

    def test_empty_unsupported_repository_is_rejected(self):
        with tempfile.TemporaryDirectory() as repository:
            with self.assertRaisesRegex(ValueError, "No supported"):
                scan_repository(repository)

    def test_unreadable_source_file_is_reported_as_partial_scan(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as repository:
            (Path(repository) / "client.js").write_text(
                'fetch("/api/items");\n',
                encoding="utf-8",
            )
            with patch("scanner._read_source", side_effect=PermissionError):
                scan = scan_repository(repository)

        self.assertEqual(scan["files_scanned_count"], 0)
        self.assertTrue(any("could not be read" in warning for warning in scan["warnings"]))


class ReportTests(unittest.TestCase):
    def setUp(self):
        dashboard._latest_scan = None
        dashboard.app.config.update(TESTING=True)
        self.client = dashboard.app.test_client()

    def test_json_report_is_sanitized_and_schema_valid(self):
        with tempfile.TemporaryDirectory(prefix="stackmirror-sensitive-") as repository:
            root = Path(repository)
            (root / "client.js").write_text(
                'axios.get("/api/<img src=x onerror=alert(1)>");\n',
                encoding="utf-8",
            )
            response = self.client.post(
                "/api/scan",
                json={"repo_path": repository},
            )
            self.assertEqual(response.status_code, 200)

            download = self.client.get("/api/reports/json")

        self.assertEqual(download.status_code, 200)
        self.assertIn("attachment;", download.headers["Content-Disposition"])
        self.assertEqual(download.headers["X-Content-Type-Options"], "nosniff")
        payload = json.loads(download.get_data(as_text=True))
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertNotIn(repository, download.get_data(as_text=True))
        self.assertNotIn("frontend_source", payload["findings"][0])
        self.assertEqual(payload["findings"][0]["frontend"]["file"], "client.js")
        self.assertNotIn("ai_analysis", payload["findings"][0])

    def test_json_and_html_reports_include_only_requested_ai_explanations(self):
        with tempfile.TemporaryDirectory() as repository:
            (Path(repository) / "client.js").write_text(
                'fetch("/api/not-found");\n',
                encoding="utf-8",
            )
            self.client.post("/api/scan", json={"repo_path": repository})
            scan = dashboard._latest_scan
            analysis = {
                "analysis": {
                    "summary": "<AI summary>",
                    "why_it_matters": "Possible integration problem.",
                    "evidence_assessment": "The scanner found no route.",
                    "possible_causes": ["A prefix may differ."],
                    "suggested_steps": ["Check gateway configuration."],
                    "suggested_fix": {
                        "description": "Verify the route first.",
                        "file": "client.js",
                        "code_example": '<script>alert("not executable")</script>',
                    },
                    "confidence": "low",
                    "uncertainties": ["Gateway configuration is unknown."],
                },
                "model": "test-model",
                "analyzed_at": "2026-01-01T00:00:00+00:00",
                "confidence_note": "Estimate only.",
            }
            scan["ai_analyses"] = {"1": analysis}

            json_response = self.client.get("/api/reports/json")
            html_response = self.client.get("/api/reports/html")

        payload = json.loads(json_response.get_data(as_text=True))
        finding = payload["findings"][0]
        self.assertEqual(finding["status"], "Potential mismatch")
        self.assertEqual(finding["ai_analysis"]["model"], "test-model")
        self.assertIn("&lt;AI summary&gt;", html_response.get_data(as_text=True))
        self.assertNotIn("<script>", html_response.get_data(as_text=True))

    def test_report_redacts_common_api_key_formats(self):
        secret = "gsk_" + "A" * 32
        scan = {
            "repository_label": "sample",
            "results": [
                {
                    "status": "Potential mismatch",
                    "frontend_route": f"/api/{secret}",
                    "frontend_method": "GET",
                    "frontend_file": "client.js",
                    "reason": f"Could not match /api/{secret}",
                }
            ],
        }

        report = build_report(scan)
        serialized = json.dumps(report)
        self.assertNotIn(secret, serialized)
        self.assertIn("[REDACTED]", serialized)

    def test_html_report_escapes_untrusted_route_and_is_standalone(self):
        scan = {
            "repository": "/private/path/repo",
            "repository_label": "repo",
            "scanner_version": "3.0",
            "scan_timestamp": "2026-01-01T00:00:00+00:00",
            "files_scanned_count": 1,
            "frontend_calls_count": 1,
            "backend_endpoints_count": 0,
            "exact_matches_count": 0,
            "pattern_matches_count": 0,
            "potential_mismatches_count": 1,
            "unverified_calls_count": 0,
            "skipped_file_count": 0,
            "warnings": [],
            "limitations": ["A limitation."],
            "results": [
                {
                    "status": "Potential mismatch",
                    "frontend_method": "GET",
                    "frontend_route": "/<img src=x>",
                    "frontend_file": "client.js",
                    "frontend_line": 1,
                    "backend_method": None,
                    "backend_route": None,
                    "backend_file": None,
                    "backend_line": None,
                    "reason": "<script>alert(1)</script>",
                    "severity": None,
                }
            ],
        }
        html = build_html_report(scan)
        self.assertIn("&lt;img", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>", html)
        self.assertNotIn("/private/path/repo", html)
        self.assertNotIn("axios.get", html)

    def test_report_downloads_require_a_completed_scan(self):
        for path in ("/api/reports/json", "/api/reports/html"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 404)

    def test_html_report_download_has_safe_attachment_headers(self):
        with tempfile.TemporaryDirectory() as repository:
            (Path(repository) / "client.js").write_text(
                'fetch("/api/items");\n',
                encoding="utf-8",
            )
            self.client.post("/api/scan", json={"repo_path": repository})
        response = self.client.get("/api/reports/html")
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment;", response.headers["Content-Disposition"])
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")


if __name__ == "__main__":
    unittest.main()
