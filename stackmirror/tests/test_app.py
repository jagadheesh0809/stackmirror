import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app as dashboard
from ai_service import AIConfigurationError, AIRateLimitError


class DashboardTests(unittest.TestCase):
    def setUp(self):
        dashboard.app.config.update(TESTING=True)
        dashboard._latest_scan = None
        self.client = dashboard.app.test_client()

    def test_dashboard_renders_scan_controls_and_filters(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Scan a repository", response.data)
        self.assertIn(b"Frontend API calls", response.data)
        self.assertIn(b"Potential mismatch", response.data)
        self.assertIn(b"Clear filters", response.data)
        self.assertIn(b"dashboard.js", response.data)

    def test_legacy_scan_page_and_form_remain_usable(self):
        self.assertEqual(self.client.get("/scan").status_code, 200)

        response = self.client.post(
            "/scan",
            data={"repo_path": str(dashboard.DEMO_REPO)},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/")
        self.assertEqual(
            self.client.get("/api/results").get_json()["scan"]["frontend_calls_count"],
            2,
        )

    def test_legacy_scan_form_shows_invalid_path_error(self):
        response = self.client.post("/scan", data={"repo_path": ""})

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Choose a repository folder path.", response.data)

    def test_latest_results_is_empty_before_a_scan(self):
        response = self.client.get("/api/results")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"scan": None})

    def test_demo_scan_returns_real_results_and_latest_scan(self):
        response = self.client.post(
            "/api/scan",
            json={"repo_path": str(dashboard.DEMO_REPO)},
        )

        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result["frontend_calls_count"], 2)
        self.assertEqual(result["backend_endpoints_count"], 2)
        self.assertEqual(result["matched_backend_endpoints_count"], 0)
        self.assertEqual(result["potential_mismatches_count"], 2)
        self.assertEqual(result["unverified_calls_count"], 0)
        self.assertEqual(
            {item["status"] for item in result["results"]},
            {"Potential mismatch"},
        )
        self.assertTrue(all(item["severity"] is None for item in result["results"]))

        latest = self.client.get("/api/results").get_json()
        self.assertEqual(latest["scan"], result)

    def test_invalid_scan_inputs_are_rejected(self):
        for payload in (None, {}, {"repo_path": ""}, {"repo_path": 42}):
            with self.subTest(payload=payload):
                response = self.client.post("/api/scan", json=payload)
                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.get_json())

        response = self.client.post(
            "/api/scan",
            json={"repo_path": "/path/that/does/not/exist"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("/path/that/does/not/exist", response.get_json()["error"])

    def test_empty_repository_has_zeroed_metrics(self):
        with tempfile.TemporaryDirectory() as repository:
            (Path(repository) / "client.js").write_text(
                "const noCalls = true;\n",
                encoding="utf-8",
            )
            response = self.client.post(
                "/api/scan",
                json={"repo_path": repository},
            )

        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result["frontend_calls_count"], 0)
        self.assertEqual(result["backend_endpoints_count"], 0)
        self.assertEqual(result["matched_backend_endpoints_count"], 0)
        self.assertEqual(result["potential_mismatches_count"], 0)
        self.assertEqual(result["unverified_calls_count"], 0)
        self.assertEqual(result["results"], [])

    def test_unsupported_empty_repository_returns_useful_error(self):
        with tempfile.TemporaryDirectory() as repository:
            response = self.client.post(
                "/api/scan",
                json={"repo_path": repository},
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn("No supported", response.get_json()["error"])

    def test_exact_match_includes_backend_source_evidence(self):
        with tempfile.TemporaryDirectory() as repository:
            root = Path(repository)
            frontend = root / "frontend.js"
            frontend.write_text('axios.get("/api/menu");\n', encoding="utf-8")
            backend = root / "MenuController.java"
            backend.write_text(
                'package demo;\n'
                '@RequestMapping("/api")\n'
                'public class MenuController {\n'
                '    @GetMapping("/menu")\n'
                '    public Object menu() { return null; }\n'
                '}\n',
                encoding="utf-8",
            )

            response = self.client.post(
                "/api/scan",
                json={"repo_path": repository},
            )

        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result["matched_backend_endpoints_count"], 1)
        self.assertEqual(result["results"][0]["status"], "Exact match")
        self.assertEqual(result["results"][0]["backend_route"], "/api/menu")
        self.assertEqual(result["results"][0]["backend_file"], "MenuController.java")
        self.assertEqual(result["results"][0]["backend_line"], 4)

    def test_scan_failure_is_logged_and_returns_safe_error(self):
        with patch.object(dashboard, "scan_repository", side_effect=OSError("private path")):
            with self.assertLogs(dashboard.app.logger, level="ERROR"):
                response = self.client.post(
                    "/api/scan",
                    json={"repo_path": str(dashboard.DEMO_REPO)},
                )

        self.assertEqual(response.status_code, 500)
        self.assertEqual(
            response.get_json()["error"],
            "Unable to read the repository. Check folder and file permissions.",
        )
        self.assertNotIn("private path", response.get_data(as_text=True))

    def test_unmatched_call_without_finding_is_unverified(self):
        scanner_output = {
            "repository": "/sample",
            "results": [
                {
                    "status": "Unverified",
                    "match_type": "unverified",
                    "reason": "The frontend URL could not be resolved statically.",
                    "message": "The frontend URL could not be resolved statically.",
                    "frontend_method": "GET",
                    "frontend_route": None,
                    "frontend_file": "client.js",
                    "frontend_line": 1,
                    "frontend_source": "fetch(dynamicUrl)",
                    "backend_method": None,
                    "backend_route": None,
                    "backend_file": None,
                    "backend_line": None,
                    "backend_source": None,
                    "expected_route": None,
                    "detected_route": None,
                }
            ],
            "files_scanned_count": 1,
            "backend_endpoints_count": 0,
            "frontend_calls_count": 1,
            "exact_matches_count": 0,
            "pattern_matches_count": 0,
            "potential_mismatches_count": 0,
            "unverified_calls_count": 1,
            "limitations": [],
        }
        with patch.object(dashboard, "scan_repository", return_value=scanner_output):
            response = self.client.post(
                "/api/scan",
                json={"repo_path": str(dashboard.DEMO_REPO)},
            )

        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result["unverified_calls_count"], 1)
        self.assertEqual(result["results"][0]["status"], "Unverified")

    def test_untrusted_source_is_not_interpolated_as_html(self):
        with tempfile.TemporaryDirectory() as repository:
            source = 'axios.get("/api/<img src=x onerror=alert(1)>");\n'
            (Path(repository) / "client.js").write_text(source, encoding="utf-8")
            response = self.client.post(
                "/api/scan",
                json={"repo_path": repository},
            )

        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertIn("<img", result["results"][0]["frontend_route"])

        script = (
            Path(dashboard.BASE_DIR) / "static" / "dashboard.js"
        ).read_text(encoding="utf-8")
        self.assertIn("textContent", script)
        self.assertNotIn("innerHTML", script)

    def test_ai_endpoint_uses_server_finding_not_submitted_evidence(self):
        scanned = self.client.post(
            "/api/scan",
            json={"repo_path": str(dashboard.DEMO_REPO)},
        )
        self.assertEqual(scanned.status_code, 200)
        server_finding = dashboard._latest_scan["results"][0]
        explanation = {
            "analysis": {
                "summary": "A possible method mismatch.",
                "why_it_matters": "The server may not handle this method.",
                "evidence_assessment": "The scanner found different methods.",
                "possible_causes": ["The controller may expose another operation."],
                "suggested_steps": ["Check the API contract."],
                "suggested_fix": {
                    "description": "Confirm the intended method.",
                    "file": server_finding["frontend_file"],
                    "code_example": "",
                },
                "confidence": "low",
                "uncertainties": ["Runtime configuration was not analyzed."],
            },
            "model": "test-model",
            "analyzed_at": "2026-01-01T00:00:00+00:00",
            "confidence_note": "Estimate only.",
        }

        with patch.object(dashboard, "analyze_finding", return_value=explanation) as analyze:
            response = self.client.post(
                "/api/ai/explain",
                json={
                    "finding_id": server_finding["id"],
                    "frontend_source": "untrusted browser-provided evidence",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["analysis"]["confidence"], "low")
        analyze.assert_called_once_with(server_finding)
        self.assertEqual(
            dashboard._latest_scan["results"][0]["status"],
            "Potential mismatch",
        )
        self.assertEqual(
            dashboard._latest_scan["results"][0]["frontend_source"],
            server_finding["frontend_source"],
        )
        report = json.loads(
            self.client.get("/api/reports/json").get_data(as_text=True)
        )
        self.assertEqual(
            report["findings"][0]["ai_analysis"]["model"],
            "test-model",
        )

    def test_ai_endpoint_validates_finding_ids_and_status(self):
        self.client.post(
            "/api/scan",
            json={"repo_path": str(dashboard.DEMO_REPO)},
        )
        for value in (None, {}, {"finding_id": True}, {"finding_id": "1"}, {"finding_id": 0}):
            with self.subTest(value=value):
                response = self.client.post("/api/ai/explain", json=value)
                self.assertEqual(response.status_code, 400)

        response = self.client.post("/api/ai/explain", json={"finding_id": 999})
        self.assertEqual(response.status_code, 404)

    def test_ai_missing_configuration_and_rate_limit_are_safe(self):
        self.client.post(
            "/api/scan",
            json={"repo_path": str(dashboard.DEMO_REPO)},
        )
        with patch.object(
            dashboard,
            "analyze_finding",
            side_effect=AIConfigurationError,
        ):
            missing = self.client.post("/api/ai/explain", json={"finding_id": 1})
        self.assertEqual(missing.status_code, 503)
        self.assertNotIn("test-key", missing.get_data(as_text=True))
        self.assertIn("OPENAI_API_KEY", missing.get_data(as_text=True))

        with patch.object(
            dashboard,
            "analyze_finding",
            side_effect=AIRateLimitError,
        ):
            limited = self.client.post("/api/ai/explain", json={"finding_id": 1})
        self.assertEqual(limited.status_code, 429)

    def test_dashboard_marks_ai_as_opt_in_and_safe_dom_rendered(self):
        page = self.client.get("/").get_data(as_text=True)
        script = (
            Path(dashboard.BASE_DIR) / "static" / "dashboard.js"
        ).read_text(encoding="utf-8")
        self.assertIn("Explain with AI", page)
        self.assertIn("OPTIONAL EXTERNAL ANALYSIS", page)
        self.assertIn("Sending redacted evidence", script)
        self.assertIn("textContent = analysis.suggested_fix.code_example", script)
        self.assertNotIn("innerHTML", script)


if __name__ == "__main__":
    unittest.main()
