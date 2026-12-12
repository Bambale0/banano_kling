import copy

import pytest

from scripts.ci.ugc_feature_parity import validate_parity

SHA = "a" * 40


def fixture():
    row = {"model": "happywan_prime", "scenario": "generation", "surface": "independent_web", "role": "user", "feature": "generation.launch", "expected": "unsupported", "required_tests": ["prime.launch_denied"]}
    base = {"schema_version": 1, "coverage_complete": True, "expectations": [row]}
    report = {"sha": SHA, "exit_code": 0, "results": [{"id": "prime.launch_denied", "outcome": "passed"}]}
    return base, copy.deepcopy(base), report


def test_unchanged_negative_expectation_passes_with_executed_denial_test():
    assert validate_parity(*fixture(), SHA) == []


@pytest.mark.parametrize("before,after", [("supported", "unsupported"), ("unsupported", "supported")])
def test_expectation_polarity_cannot_change_silently(before, after):
    base, head, report = fixture()
    base["expectations"][0]["expected"] = before
    head["expectations"][0]["expected"] = after
    assert any("changed expectation" in error for error in validate_parity(base, head, report, SHA))


@pytest.mark.parametrize("mutation", ["removed", "missing_result", "skipped", "failed", "changed_test", "unknown"])
def test_negative_expectation_still_requires_preserved_passing_evidence(mutation):
    base, head, report = fixture()
    if mutation == "removed":
        head["expectations"].clear()
    elif mutation == "missing_result":
        report["results"].clear()
    elif mutation in ("skipped", "failed"):
        report["results"][0]["outcome"] = mutation
    elif mutation == "changed_test":
        head["expectations"][0]["required_tests"] = ["different"]
        report["results"].append({"id": "different", "outcome": "passed"})
    else:
        head["expectations"][0]["expected"] = "unknown"
    assert validate_parity(base, head, report, SHA)
