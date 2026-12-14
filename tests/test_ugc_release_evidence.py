import copy
import re
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.ci.ugc_release_evidence import COMMANDS, verify, verify_frontend_report

SHA = "a" * 40
SOURCE_BLOB = "b" * 40


class ReleaseEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.backend = {"sha": SHA, "exit_code": 0, "results": [
            {"id": "test_one", "outcome": "passed"},
            {"id": "unrelated", "outcome": "not_passed"},
        ]}
        self.index = {"entries": [{"model": "example", "historical_node_ids": ["test_one"]}]}
        self.browser = [{"type": "session", "sha": SHA}]
        self.browser.extend({"type": "command", "id": name, "exit_code": 0} for name in COMMANDS)
        self.browser.append({"type": "complete", "exit_code": 0})

    def test_exact_browser_suite(self):
        script = Path("scripts/ci/ugc-browser-evidence.sh").read_text(encoding="utf-8")
        self.assertEqual(list(COMMANDS), re.findall(r"^run_case ([^ ]+)", script, re.MULTILINE))
        self.assertEqual(len(COMMANDS), 19)

    def test_one_checkout_and_unrelated_skip(self):
        result = verify(self.index, self.backend, self.browser, SHA)
        self.assertEqual(result["browser_commands"], 19)
        self.assertEqual(result["passed"], 1)
        self.assertFalse(result["coverage_complete"])

    def test_frontend_report_requires_six_exact_model_nodes(self):
        names = (
            "HappyWan happywan viewer selects a named photo option before a fresh quote and explicit launch",
            "HappyWan happywan_prime viewer selects a named photo option before a fresh quote and explicit launch",
            "a lost submit response without task id never re-posts generation (happywan)",
            "a lost submit response without task id never re-posts generation (happywan_prime)",
            "an uncertain result with an internal id uses read-only status without a second launch (happywan)",
            "an uncertain result with an internal id uses read-only status without a second launch (happywan_prime)",
        )
        report = {
            "checkout_sha": SHA,
            "source_blob": SOURCE_BLOB,
            "testResults": [{"assertionResults": [
                {"fullName": name, "status": "passed"} for name in names
            ]}],
        }
        with patch("scripts.ci.ugc_release_evidence.subprocess.check_output", return_value=SOURCE_BLOB):
            result = verify_frontend_report(report, SHA)
        self.assertEqual(result["happywan_repeat_tests"], 6)
        self.assertEqual(result["happywan_source_blob"], SOURCE_BLOB)

    def test_frontend_report_rejects_missing_model_node(self):
        report = {
            "checkout_sha": SHA,
            "source_blob": SOURCE_BLOB,
            "testResults": [{"assertionResults": [
                {"fullName": "HappyWan happywan viewer selects a named photo option before a fresh quote and explicit launch",
                 "status": "passed"}
            ]}],
        }
        with patch("scripts.ci.ugc_release_evidence.subprocess.check_output", return_value=SOURCE_BLOB):
            with self.assertRaises(ValueError):
                verify_frontend_report(report, SHA)

    def test_bad_browser_session_blocks(self):
        for fault in ("wrong_sha", "missing", "swapped", "no_end", "failed"):
            rows = copy.deepcopy(self.browser)
            if fault == "wrong_sha":
                rows[0]["sha"] = "b" * 40
            elif fault == "missing":
                del rows[1]
            elif fault == "swapped":
                rows[1], rows[2] = rows[2], rows[1]
            elif fault == "no_end":
                rows.pop()
            else:
                rows[1]["exit_code"] = 1
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                verify(self.index, self.backend, rows, SHA)

    def test_indexed_node_cannot_be_skipped(self):
        self.backend["results"][0]["outcome"] = "not_passed"
        with self.assertRaises(ValueError):
            verify(self.index, self.backend, self.browser, SHA)
