"""Preserve historical UGC obligations across two exact Git commits.

Run the base version with isolated Python. No candidate modules are imported.
The historical subset does not certify complete feature coverage.
"""

import json
import re
import subprocess
import sys
from collections import defaultdict

FIELDS = ("model", "scenario", "surface", "role", "feature")
ROOT = "docs/architecture/"
INDEX = ROOT + "ugc-01-coverage-gap-index.json"


def load_contract(rows):
    contract = {}
    for row in rows:
        if not isinstance(row, dict) or not all(
            isinstance(row.get(k), str) and row[k].strip() for k in (*FIELDS, "node_id")
        ):
            raise ValueError("Malformed UGC row")
        key = tuple(row[k] for k in FIELDS)
        expected = row.get("expected")
        if expected not in ("supported", "unsupported"):
            raise ValueError("Invalid expectation")
        polarity, nodes = contract.setdefault(key, (expected, set()))
        if polarity != expected or row["node_id"] in nodes:
            raise ValueError(f"Conflicting or duplicate evidence for {key}")
        nodes.add(row["node_id"])
    if not contract:
        raise ValueError("Empty historical baseline")
    return contract


def compare(base, candidate):
    for key, (polarity, nodes) in base.items():
        if key not in candidate:
            raise ValueError(f"UGC requirement removed: {key}")
        current, required = candidate[key]
        if current != polarity:
            raise ValueError(f"UGC expectation changed: {key}")
        if not nodes <= required:
            raise ValueError(f"UGC test removed: {key} {sorted(nodes - required)}")


def _git(*args):
    return subprocess.check_output(["git", "--no-replace-objects", *args])


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return result


def read_git(revision):
    if not re.fullmatch(r"[a-f0-9]{40}", revision) or revision == "0" * 40:
        raise ValueError("Expected an exact commit SHA")
    tree = _git("ls-tree", "-z", revision, "--", ROOT.rstrip("/") + "/").decode()
    blobs = {}
    for record in tree.split("\0"):
        if not record:
            continue
        metadata, path = record.split("\t", 1)
        mode, kind, oid = metadata.split()
        if path == INDEX or re.fullmatch(r"docs/architecture/ugc-01-[a-z0-9-]+-evidence\.json", path):
            if (mode, kind) != ("100644", "blob"):
                raise ValueError("Expected a regular evidence file")
            blobs[path] = oid
    if INDEX not in blobs:
        raise ValueError("Missing historical index")
    index = json.loads(_git("cat-file", "blob", blobs.pop(INDEX)), object_pairs_hook=_unique_keys)
    pinned = {p: oid for p, oid in index["evidence_files"].items() if p.endswith("-evidence.json")}
    if not blobs or pinned != blobs:
        raise ValueError("Evidence files do not match index blob IDs")
    rows = []
    for oid in blobs.values():
        document = json.loads(_git("cat-file", "blob", oid), object_pairs_hook=_unique_keys)
        rows.extend(document["historical_evidence"])
    contract = load_contract(rows)
    required = defaultdict(set)
    for key, (_, nodes) in contract.items():
        required[key[0]].update(nodes)
    entries = index["entries"]
    indexed = {entry["model"]: set(entry["historical_node_ids"]) for entry in entries}
    if len(indexed) != len(entries) or indexed != required:
        raise ValueError("Indexed nodes differ from historical requirements")
    return contract


if __name__ == "__main__":
    previous = read_git(sys.argv[1])
    proposed = read_git(sys.argv[2])
    compare(previous, proposed)
    print(f"Preserved {len(previous)} UGC requirements across {len(proposed)} candidate keys")
