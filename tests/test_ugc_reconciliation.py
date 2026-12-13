import copy
import unittest

from scripts.ci.ugc_reconciliation import reconcile, require_indexed_passes

SHA = "a" * 40


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.index = {"entries": [
            {"model": "alpha", "historical_node_ids": ["one", "two"]},
            {"model": "beta", "historical_node_ids": ["one"]},
        ]}
        self.report = {"sha": SHA, "exit_code": 0, "results": [
            {"id": "one", "outcome": "passed"}, {"id": "two", "outcome": "passed"},
        ]}

    def test_shared_tests_count_once_without_certifying_parity(self):
        result = reconcile(self.index, self.report, SHA)
        self.assertEqual(result["passed"], 2)
        self.assertEqual(result["models_with_all_indexed_tests_passed"], 2)
        self.assertFalse(result["coverage_complete"])

    def test_absent_and_skipped_are_distinct(self):
        self.report["results"].pop()
        self.report["results"][0]["outcome"] = "not_passed"
        result = reconcile(self.index, self.report, SHA)
        self.assertEqual(result["missing"], ["two"])
        self.assertEqual(result["not_passed"], ["one"])
        self.assertEqual(result["models_with_all_indexed_tests_passed"], 0)

    def test_empty_model_never_passes_vacuously(self):
        self.index["entries"][0]["historical_node_ids"] = []
        self.assertEqual(reconcile(self.index, self.report, SHA)["models_with_all_indexed_tests_passed"], 1)

    def test_rejects_mismatched_sha_failed_session_and_duplicates(self):
        for changed in ({"sha": "b" * 40}, {"exit_code": False}, {"exit_code": 1},
                        {"results": self.report["results"] * 2}):
            with self.assertRaises(ValueError):
                reconcile(self.index, {**self.report, **changed}, SHA)

    def test_strict_check_accepts_unrelated_skips(self):
        self.report["results"].append({"id": "other", "outcome": "not_passed"})
        require_indexed_passes(reconcile(self.index, self.report, SHA))

    def test_strict_check_blocks_missing_skipped_and_unmapped(self):
        for case in ("missing", "skipped", "empty"):
            index = copy.deepcopy(self.index)
            report = copy.deepcopy(self.report)
            if case == "missing":
                report["results"].pop()
            elif case == "skipped":
                report["results"][0]["outcome"] = "not_passed"
            else:
                index["entries"][1]["historical_node_ids"] = []
            with self.subTest(case=case), self.assertRaises(ValueError):
                require_indexed_passes(reconcile(index, report, SHA))

    def test_repeated_node_in_same_model_is_invalid(self):
        self.index["entries"][0]["historical_node_ids"].append("one")
        with self.assertRaises(ValueError):
            reconcile(self.index, self.report, SHA)
