"""Cross-check this run's CI evidence reports against the tested checkout."""

import json
import subprocess
import sys
from pathlib import Path

from scripts.ci.ugc_combined_evidence import combine_evidence
from scripts.ci.ugc_reconciliation import reconcile, require_indexed_passes

# Keep expectations independent of both the producer script and uploaded results.
COMMANDS = (
    "christmas-components", "happywan-repeat", "landing-login", "payment-browser", "critical-flows",
    "reference-picker", "vk-chat-delivery", "trend-category-showcase", "astro-reports",
    "astro-paid-reports", "trend-share-clipboard", "hidden-repeat-prompt",
    "video-repeat-reference-slots", "bot-start-gate", "bot-start-media-targets",
    "bot-start-media-targets-native", "bot-start-genjutsu", "creator-tariff", "kling4",
)


HAPPYWAN_REPEAT_TESTS = (
    "HappyWan happywan viewer selects a named photo option before a fresh quote and explicit launch",
    "HappyWan happywan_prime viewer selects a named photo option before a fresh quote and explicit launch",
    "a lost submit response without task id never re-posts generation (happywan)",
    "a lost submit response without task id never re-posts generation (happywan_prime)",
    "an uncertain result with an internal id uses read-only status without a second launch (happywan)",
    "an uncertain result with an internal id uses read-only status without a second launch (happywan_prime)",
)


def verify_frontend_report(report, expected_sha):
    if report.get("checkout_sha") != expected_sha:
        raise ValueError("HappyWan Jest report is not bound to this checkout SHA")
    source_blob = report.get("source_blob")
    if not isinstance(source_blob, str) or len(source_blob) != 40:
        raise ValueError("HappyWan Jest report lacks its source blob SHA")
    expected_blob = subprocess.check_output(
        ["git", "rev-parse", f"{expected_sha}:frontend/miniapp-v0/__tests__/happywan-repeat.test.tsx"],
        text=True,
    ).strip()
    if source_blob != expected_blob:
        raise ValueError("HappyWan Jest report source blob does not match the tested checkout")
    assertions = {
        assertion.get("fullName"): assertion.get("status")
        for result in report.get("testResults", [])
        for assertion in result.get("assertionResults", [])
    }
    missing = [name for name in HAPPYWAN_REPEAT_TESTS if assertions.get(name) != "passed"]
    if missing:
        raise ValueError(f"HappyWan exact model test nodes did not pass: {missing}")
    return {"happywan_repeat_tests": len(HAPPYWAN_REPEAT_TESTS), "happywan_source_blob": source_blob}


def verify(index, backend, browser, frontend, expected_sha):
    combined = combine_evidence(backend, browser, expected_sha, COMMANDS)
    summary = reconcile(index, backend, expected_sha)
    require_indexed_passes(summary)
    frontend_summary = verify_frontend_report(frontend, expected_sha)
    return {
        **summary,
        **frontend_summary,
        "browser_commands": len(COMMANDS),
        "combined_records": len(combined["results"]),
    }


if __name__ == "__main__":
    index_path = Path("docs/architecture/ugc-01-coverage-gap-index.json")
    root = Path(sys.argv[2])
    pytest_report = root / "backend" / "ugc-pytest-evidence.json"
    browser_report = root / "browser" / "ugc-browser-evidence.jsonl"
    frontend_report = root / "browser" / "ugc-happywan-repeat-jest.json"
    result = verify(
        json.loads(index_path.read_text(encoding="utf-8")),
        json.loads(pytest_report.read_text(encoding="utf-8")),
        [json.loads(line) for line in browser_report.read_text(encoding="utf-8").splitlines()],
        json.loads(frontend_report.read_text(encoding="utf-8")),
        sys.argv[1],
    )
    print(json.dumps(result, indent=2))
