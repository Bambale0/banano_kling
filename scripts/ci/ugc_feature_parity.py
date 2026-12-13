"""Pure parity validation, not a protected CI gate until evidence collection is wired.

Inputs must come from trusted base/head manifests and a trusted runner, not from
model capability flags or a report supplied by the pull request author.
"""

import re

KEY_FIELDS = ("model", "scenario", "surface", "role", "feature")


def _index_manifest(manifest, label, errors):
    if (
        not isinstance(manifest, dict)
        or type(manifest.get("schema_version")) is not int
        or manifest["schema_version"] != 1
        or manifest.get("coverage_complete") is not True
    ):
        errors.append(f"{label}: incomplete or invalid manifest")
        return {}
    rows = manifest.get("expectations")
    if not isinstance(rows, list) or not rows:
        errors.append(f"{label}: empty or missing expectations")
        return {}
    index = {}
    for row in rows:
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k].strip() for k in KEY_FIELDS):
            errors.append(f"{label}: malformed expectation key")
            continue
        key = tuple(row[k] for k in KEY_FIELDS)
        tests = row.get("required_tests")
        expected = row.get("expected")
        if expected not in ("supported", "unsupported") or not isinstance(tests, list) or not tests or not all(isinstance(t, str) and t.strip() for t in tests) or len(tests) != len(set(tests)):
            errors.append(f"{label}: invalid expectation {key}")
            continue
        if key in index:
            errors.append(f"{label}: duplicate expectation {key}")
        index[key] = (expected, set(tests))
    return index


def validate_parity(base, head, report, expected_sha):
    """Return blocking diagnostics; no diagnostics means the supplied evidence agrees."""
    errors = []
    previous = _index_manifest(base, "base", errors)
    current = _index_manifest(head, "head", errors)
    for key, (expected, tests) in previous.items():
        if key not in current:
            errors.append(f"removed expectation: {key}")
        else:
            current_expected, current_tests = current[key]
            if expected != current_expected:
                errors.append(f"changed expectation: {key}")
            if not tests <= current_tests:
                errors.append(f"removed required test: {key}")
    if not isinstance(expected_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", expected_sha) or not isinstance(report, dict) or report.get("sha") != expected_sha:
        return errors + ["missing or mismatched execution SHA"]
    if type(report.get("exit_code")) is not int or report["exit_code"] != 0:
        return errors + ["execution session did not finish successfully"]
    results = report.get("results")
    if not isinstance(results, list):
        return errors + ["missing execution results"]
    outcomes = {}
    for row in results:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"].strip():
            errors.append("malformed execution result")
            continue
        test = row["id"]
        if test in outcomes:
            errors.append(f"duplicate execution result: {test}")
        outcomes[test] = row.get("outcome")
    for key, (_, tests) in current.items():
        for test in sorted(tests):
            if outcomes.get(test) != "passed":
                errors.append(f"required test not passed: {key} / {test}")
    return errors
