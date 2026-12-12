import copy

import pytest

from scripts.ci.ugc_combined_evidence import combine_evidence

SHA = "a" * 40
COMMANDS = ("landing-login", "video-repeat-reference-slots")


def reports():
    backend = {"sha": SHA, "exit_code": 0, "results": [
        {"id": "tests/test_example.py::test_pass", "outcome": "passed"},
        {"id": "tests/test_example.py::test_skip", "outcome": "not_passed"},
    ]}
    browser = [{"type": "session", "sha": SHA}, *(
        {"type": "command", "id": name, "exit_code": 0} for name in COMMANDS
    ), {"type": "complete", "exit_code": 0}]
    return backend, browser


def test_combines_only_complete_same_revision_reports_with_distinct_namespaces():
    backend, browser = reports()
    result = combine_evidence(backend, browser, SHA, COMMANDS)
    assert result == {"sha": SHA, "exit_code": 0, "results": [
        {"id": "tests/test_example.py::test_pass", "outcome": "passed"},
        {"id": "tests/test_example.py::test_skip", "outcome": "not_passed"},
        {"id": "browser:landing-login", "outcome": "passed"},
        {"id": "browser:video-repeat-reference-slots", "outcome": "passed"},
    ]}


@pytest.mark.parametrize("mutation", [
    "backend_sha", "browser_sha", "backend_exit", "browser_exit", "no_complete",
    "missing_command", "duplicate_command", "reordered_commands", "extra_command",
    "duplicate_node", "namespace_collision", "unknown_outcome", "boolean_exit",
    "empty_backend", "empty_commands", "extra_session",
])
def test_rejects_untrustworthy_or_partial_evidence(mutation):
    backend, browser = reports()
    commands = COMMANDS
    if mutation == "backend_sha":
        backend["sha"] = "b" * 40
    elif mutation == "browser_sha":
        browser[0]["sha"] = "b" * 40
    elif mutation == "backend_exit":
        backend["exit_code"] = 1
    elif mutation == "browser_exit":
        browser[1]["exit_code"] = 7
    elif mutation == "no_complete":
        browser.pop()
    elif mutation == "missing_command":
        browser.pop(1)
    elif mutation == "duplicate_command":
        browser.insert(2, copy.deepcopy(browser[1]))
    elif mutation == "reordered_commands":
        browser[1], browser[2] = browser[2], browser[1]
    elif mutation == "extra_command":
        browser.insert(2, {"type": "command", "id": "extra", "exit_code": 0})
    elif mutation == "duplicate_node":
        backend["results"].append(copy.deepcopy(backend["results"][0]))
    elif mutation == "namespace_collision":
        backend["results"][0]["id"] = "browser:landing-login"
    elif mutation == "unknown_outcome":
        backend["results"][0]["outcome"] = "skipped"
    elif mutation == "boolean_exit":
        browser[-1]["exit_code"] = False
    elif mutation == "empty_backend":
        backend["results"] = []
    elif mutation == "empty_commands":
        commands = ()
    else:
        browser.insert(1, copy.deepcopy(browser[0]))
    with pytest.raises(ValueError):
        combine_evidence(backend, browser, SHA, commands)


def test_invalid_backend_record_type_has_explicit_type_error():
    backend, browser = reports()
    backend['results'][0] = 'not a record'
    with pytest.raises(TypeError, match='Invalid backend result'):
        combine_evidence(backend, browser, SHA, COMMANDS)
