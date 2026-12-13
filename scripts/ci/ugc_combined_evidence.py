"""Combine structurally validated reports; provenance must be verified separately."""

import re


def backend_results(backend, expected_sha):
    if not isinstance(expected_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", expected_sha):
        raise ValueError("Invalid expected SHA")
    if not isinstance(backend, dict) or backend.get("sha") != expected_sha or type(backend.get("exit_code")) is not int or backend["exit_code"] != 0:
        raise ValueError("Backend session failed or SHA mismatched")
    rows = backend.get("results")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Missing backend results")
    results = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise TypeError("Invalid backend result")
        node, outcome = row.get("id"), row.get("outcome")
        if not isinstance(node, str) or not node.strip() or node.startswith("browser:") or node in seen or outcome not in ("passed", "not_passed"):
            raise ValueError("Invalid or duplicate backend result")
        seen.add(node)
        results.append({"id": node, "outcome": outcome})
    return results


def combine_evidence(backend, browser, expected_sha, expected_commands):
    """Use a trusted caller's SHA and ordered command list, not report claims."""
    results = backend_results(backend, expected_sha)
    if not isinstance(expected_commands, (list, tuple)) or not expected_commands or not all(
        isinstance(name, str) and re.fullmatch(r"[a-z0-9._-]+", name) for name in expected_commands
    ) or len(expected_commands) != len(set(expected_commands)):
        raise ValueError("Invalid trusted command list")
    if not isinstance(browser, list) or len(browser) != len(expected_commands) + 2 or not all(isinstance(row, dict) for row in browser):
        raise ValueError("Incomplete browser session")
    if browser[0] != {"type": "session", "sha": expected_sha}:
        raise ValueError("Browser SHA mismatched")
    for row, name in zip(browser[1:], expected_commands, strict=False):
        if row.get("type") != "command" or row.get("id") != name or type(row.get("exit_code")) is not int or row["exit_code"] != 0:
            raise ValueError("Browser command missing, failed or out of order")
        results.append({"id": f"browser:{name}", "outcome": "passed"})
    final = browser[-1]
    if final.get("type") != "complete" or type(final.get("exit_code")) is not int or final["exit_code"] != 0:
        raise ValueError("Browser completion missing or failed")
    return {"sha": expected_sha, "exit_code": 0, "results": results}
