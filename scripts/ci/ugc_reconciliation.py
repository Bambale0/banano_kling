"""Require indexed tests to pass for one checkout without asserting parity."""

import json
import sys
from pathlib import Path

from scripts.ci.ugc_combined_evidence import backend_results


def reconcile(index, backend, expected_sha):
    outcomes = {r["id"]: r["outcome"] for r in backend_results(backend, expected_sha)}
    by_model = {}
    for entry in index["entries"]:
        model = entry["model"]
        nodes = entry["historical_node_ids"]
        if not isinstance(model, str) or not model.strip() or model in by_model:
            raise ValueError("Invalid or duplicate indexed model")
        if not isinstance(nodes, list) or not all(isinstance(n, str) and n.strip() for n in nodes):
            raise ValueError("Invalid indexed node list")
        if len(set(nodes)) != len(nodes):
            raise ValueError("Duplicate indexed node for one model")
        by_model[model] = set(nodes)
    required = set().union(*by_model.values())
    if not required:
        raise ValueError("Empty historical index")
    passed = {node for node in required if outcomes.get(node) == "passed"}
    return {
        "sha": expected_sha,
        "coverage_complete": False,
        "indexed": len(required),
        "passed": len(passed),
        "missing": sorted(required - outcomes.keys()),
        "not_passed": sorted(required.intersection(outcomes) - passed),
        "models": len(by_model),
        "models_with_all_indexed_tests_passed": sum(
            bool(nodes) and nodes <= passed for nodes in by_model.values()
        ),
    }


def require_indexed_passes(summary):
    """Enforce this subset only. Full scenario approval remains separate."""
    if (
        summary["missing"]
        or summary["not_passed"]
        or summary["passed"] != summary["indexed"]
        or summary["models_with_all_indexed_tests_passed"] != summary["models"]
    ):
        raise ValueError("UGC index has missing, non-passing or unmapped cases")


if __name__ == "__main__":
    index_path = Path("docs/architecture/ugc-01-coverage-gap-index.json")
    summary = reconcile(
        json.loads(index_path.read_text(encoding="utf-8")),
        json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")),
        sys.argv[1],
    )
    print(json.dumps(summary, indent=2))
    require_indexed_passes(summary)
