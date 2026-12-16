import unittest
from pathlib import Path
from scanner import scan_repository

class ScannerTests(unittest.TestCase):
    def test_demo_finds_two_potential_mismatches(self):
        root = Path(__file__).resolve().parents[1] / "demo_repo"
        result = scan_repository(root)
        self.assertEqual(result["frontend_calls_count"], 2)
        self.assertGreaterEqual(result["backend_endpoints_count"], 2)
        self.assertEqual(result["findings_count"], 2)
        routes = {(f["method"], f["route"]) for f in result["findings"]}
        self.assertIn(("POST", "/api/orders"), routes)
        self.assertIn(("GET", "/api/products"), routes)

    def test_nonexistent_repo_raises(self):
        with self.assertRaises(ValueError):
            scan_repository("/this/path/should/not/exist/stackmirror")

if __name__ == "__main__":
    unittest.main()
