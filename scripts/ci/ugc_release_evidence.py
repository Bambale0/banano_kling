"""Cross-check this run's two reports against the tested checkout."""

import json
import sys
from pathlib import Path

from scripts.ci.ugc_combined_evidence import combine_evidence
from scripts.ci.ugc_reconciliation import reconcile, require_indexed_passes

# Keep expectations independent of both the producer script and uploaded results.
COMMANDS = (
    "christmas-components", "landing-login", "payment-browser", "critical-flows",
    "reference-picker", "vk-chat-delivery", "trend-category-showcase", "astro-reports",
    "astro-paid-reports", "trend-share-clipboard", "hidden-repeat-prompt",
    "video-repeat-reference-slots", "bot-start-gate", "bot-start-media-targets",
    "bot-start-media-targets-native", "bot-start-genjutsu", "creator-tariff", "kling4",
)


def verify(index, backend, browser, expected_sha):
    combined = combine_evidence(backend, browser, expected_sha, COMMANDS)
    summary = reconcile(index, backend, expected_sha)
    require_indexed_passes(summary)
    return {**summary, "browser_commands": len(COMMANDS), "combined_records": len(combined["results"])}


if __name__ == "__main__":
    index_path = Path("docs/architecture/ugc-01-coverage-gap-index.json")
    root = Path(sys.argv[2])
    pytest_report = root / "backend" / "ugc-pytest-evidence.json"
    browser_report = root / "browser" / "ugc-browser-evidence.jsonl"
    result = verify(
        json.loads(index_path.read_text(encoding="utf-8")),
        json.loads(pytest_report.read_text(encoding="utf-8")),
        [json.loads(line) for line in browser_report.read_text(encoding="utf-8").splitlines()],
        sys.argv[1],
    )
    print(json.dumps(result, indent=2))
