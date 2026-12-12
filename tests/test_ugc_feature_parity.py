import copy

import pytest

from scripts.ci.ugc_feature_parity import validate_parity

SHA = "a" * 40


def fixture():
    rows = [
        {"model": "happywan", "scenario": "saved_prompt", "surface": "telegram", "role": "user", "feature": "generation.launch", "expected": "supported", "required_tests": ["happywan.launch"]},
        {"model": "seedance_2_5", "scenario": "trend_repeat", "surface": "miniapp", "role": "user", "feature": "trend.choice", "expected": "supported", "required_tests": ["seedance.choice"]},
    ]
    base = {"schema_version": 1, "coverage_complete": True, "expectations": rows}
    head = copy.deepcopy(base)
    report = {"sha": SHA, "exit_code": 0, "results": [{"id": test, "outcome": "passed"} for test in ("happywan.launch", "seedance.choice")]}
    return base, head, report


def test_unchanged_supported_journeys_with_executed_evidence_pass():
    assert validate_parity(*fixture(), SHA) == []


@pytest.mark.parametrize("index", [0, 1])
def test_removing_either_required_feature_blocks(index):
    base, head, report = fixture()
    del head["expectations"][index]
    assert validate_parity(base, head, report, SHA)


@pytest.mark.parametrize("outcome", ["failed", "skipped", "xfailed", "xpassed", "error"])
def test_only_passed_required_execution_is_accepted(outcome):
    base, head, report = fixture()
    report["results"][0]["outcome"] = outcome
    assert validate_parity(base, head, report, SHA)


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "wrong_sha", "incomplete", "reclassified", "replaced_test", "duplicate_row", "missing_result_list"])
def test_fail_closed_on_untrustworthy_or_weakened_inputs(mutation):
    base, head, report = fixture()
    if mutation == "missing":
        report["results"].pop()
    elif mutation == "duplicate":
        report["results"].append(report["results"][0])
    elif mutation == "wrong_sha":
        report["sha"] = "b" * 40
    elif mutation == "incomplete":
        head["coverage_complete"] = False
    elif mutation == "reclassified":
        head["expectations"][0]["expected"] = "unsupported"
    elif mutation == "replaced_test":
        head["expectations"][0]["required_tests"] = ["seedance.choice"]
    elif mutation == "duplicate_row":
        head["expectations"].append(head["expectations"][0])
    else:
        del report["results"]
    assert validate_parity(base, head, report, SHA)


def test_new_supported_journey_also_needs_executed_evidence():
    base, head, report = fixture()
    row = copy.deepcopy(head["expectations"][0])
    row.update(model="happywan_prime", required_tests=["prime.launch"])
    head["expectations"].append(row)
    assert validate_parity(base, head, report, SHA)
    report["results"].append({"id": "prime.launch", "outcome": "passed"})
    assert validate_parity(base, head, report, SHA) == []


@pytest.mark.parametrize("exit_code", [1, 2, 5, None, False])
def test_non_success_or_missing_session_exit_code_blocks(exit_code):
    base, head, report = fixture()
    report["exit_code"] = exit_code
    assert validate_parity(base, head, report, SHA)
