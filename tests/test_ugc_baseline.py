"""Regression cases for the historical subset, with no parity approval."""

import copy
import unittest

from scripts.ci.ugc_baseline import compare, load_contract, read_git


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            {"model": "wan", "scenario": "photo", "surface": "telegram", "role": "user",
             "feature": "launch", "expected": "supported", "node_id": "tests/t.py::test_launch"},
            {"model": "wan", "scenario": "photo", "surface": "web", "role": "user",
             "feature": "launch", "expected": "unsupported", "node_id": "tests/t.py::test_denied"},
        ]
        self.base = load_contract(self.rows)

    def test_removing_requirement_and_test_together_fails(self):
        with self.assertRaisesRegex(ValueError, "removed"):
            compare(self.base, load_contract(self.rows[:1]))

    def test_changing_denial_or_replacing_required_node_fails(self):
        for field, value in (("expected", "supported"), ("node_id", "tests/t.py::test_other"),
                             ("role", "admin"), ("scenario", "video")):
            rows = copy.deepcopy(self.rows)
            rows[1][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                compare(self.base, load_contract(rows))

    def test_additional_coverage_is_allowed(self):
        extra = {**self.rows[0], "node_id": "tests/t.py::test_second"}
        compare(self.base, load_contract([*self.rows, extra]))

    def test_invalid_or_ambiguous_evidence_is_rejected(self):
        for rows in ([], self.rows * 2, [{**self.rows[0], "role": " "}],
                     [{**self.rows[0], "expected": "unknown"}],
                     [*self.rows, {**self.rows[0], "expected": "unsupported", "node_id": "other"}]):
            with self.assertRaises(ValueError):
                load_contract(rows)

    def test_no_symbolic_or_untrusted_revision(self):
        for ref in ("HEAD", "main", "0" * 40, "", "--help"):
            with self.assertRaises(ValueError):
                read_git(ref)
