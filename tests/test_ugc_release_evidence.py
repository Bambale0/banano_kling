import copy
import re
import unittest
from pathlib import Path

from scripts.ci.ugc_release_evidence import COMMANDS, verify

SHA = "a" * 40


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
        self.assertEqual(len(COMMANDS), 18)

    def test_one_checkout_and_unrelated_skip(self):
        result = verify(self.index, self.backend, self.browser, SHA)
        self.assertEqual(result["browser_commands"], 18)
        self.assertEqual(result["passed"], 1)
        self.assertFalse(result["coverage_complete"])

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
