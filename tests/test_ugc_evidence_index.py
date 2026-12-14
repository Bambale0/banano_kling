"""Regression checks for the historical index. These do not certify parity."""

import json
import unittest
from pathlib import Path

from scripts.ci.ugc_feature_parity import KEY_FIELDS, validate_parity

DOCS = Path(__file__).resolve().parents[1] / "docs" / "architecture"


class EvidenceIndexTests(unittest.TestCase):
    def test_schema_version_must_be_an_integer(self):
        sha = "a" * 40
        row = dict.fromkeys(("model", "scenario", "surface", "role", "feature"), "example")
        row.update(expected="supported", required_tests=["case"])
        manifest = {"schema_version": 1, "coverage_complete": True, "expectations": [row]}
        report = {"sha": sha, "exit_code": 0, "results": [{"id": "case", "outcome": "passed"}]}
        self.assertEqual(validate_parity(manifest, manifest, report, sha), [])
        for version in (True, 1.0):
            invalid = {**manifest, "schema_version": version}
            self.assertTrue(validate_parity(invalid, manifest, report, sha))
            self.assertTrue(validate_parity(manifest, invalid, report, sha))

    def test_index_matches_historical_rows(self):
        index = json.loads((DOCS / "ugc-01-coverage-gap-index.json").read_text(encoding="utf-8"))
        files = sorted(DOCS.glob("ugc-01-*-evidence.json"))
        self.assertEqual(
            {path.name for path in files},
            {Path(name).name for name in index["evidence_files"] if name.endswith("-evidence.json")},
        )
        rows = [row for path in files for row in json.loads(path.read_text(encoding="utf-8"))["historical_evidence"]]
        for row in rows:
            with self.subTest(model=row["model"], feature=row["feature"]):
                for field in KEY_FIELDS:
                    self.assertIsInstance(row.get(field), str, field)
                    self.assertTrue(row[field].strip(), field)
                self.assertIn(row.get("expected"), ("supported", "unsupported"))
                self.assertNotIn("expectation", row)
        counts = index["counts"]
        entries = index["entries"]
        models = {entry["model"] for entry in entries}
        self.assertEqual(len(models), len(entries))
        self.assertEqual(len(models), counts["literal_identifiers"])
        self.assertEqual(len(rows), counts["historical_rows"])
        self.assertEqual(len({row["node_id"] for row in rows}), counts["historical_unique_nodes"])
        self.assertEqual(len(models - {row["model"] for row in rows}), counts["identifiers_without_historical_rows"])
        self.assertTrue({row["model"] for row in rows} <= models)
        for entry in entries:
            scoped = [row for row in rows if row["model"] == entry["model"]]
            self.assertEqual(entry["historical_rows"], len(scoped))
            self.assertCountEqual(entry["historical_node_ids"], {row["node_id"] for row in scoped})
            self.assertCountEqual(entry["historical_surfaces"], {row["surface"] for row in scoped})
