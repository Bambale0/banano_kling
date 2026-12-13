"""Collect actual pytest outcomes for UGC; not an authenticity boundary."""

import json
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

import pytest


def pytest_addoption(parser):
    parser.addoption("--ugc-evidence", metavar="PATH", help="Write UGC pytest evidence JSON")


def pytest_configure(config):
    destination = config.getoption("--ugc-evidence")
    if destination:
        config.pluginmanager.register(Evidence(config.rootpath, destination), "ugc-evidence")


class Evidence:
    def __init__(self, root, destination):
        self.destination = Path(destination)
        self.sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=root, text=True
        ).strip()
        self.selected = Counter()
        self.reports = defaultdict(list)
        self.subreports = defaultdict(list)

    def pytest_collection_finish(self, session):
        self.selected.update(item.nodeid for item in session.items)

    def pytest_runtest_logreport(self, report):
        # pytest 9 emits unittest/pytest subtests as extra call reports.
        # They must pass, but cannot substitute for the parent call phase.
        if isinstance(report, getattr(pytest, "SubtestReport", ())):
            self.subreports[report.nodeid].append(
                (report.outcome, hasattr(report, "wasxfail"))
            )
            return
        self.reports[report.nodeid].append(
            (report.when, report.outcome, hasattr(report, "wasxfail"))
        )

    def pytest_sessionfinish(self, session, exitstatus):
        results = []
        for nodeid, count in sorted(self.selected.items()):
            reports = self.reports[nodeid]
            passed = (
                count == 1
                and Counter(phase for phase, _, _ in reports)
                == Counter(("setup", "call", "teardown"))
                and all(outcome == "passed" and not xfail for _, outcome, xfail in reports)
                and all(outcome == "passed" and not xfail for outcome, xfail in self.subreports[nodeid])
            )
            results.append({"id": nodeid, "outcome": "passed" if passed else "not_passed"})
        # Never allow a partial/failed session to satisfy an otherwise passing subset.
        if exitstatus != 0:
            results = [{**row, "outcome": "not_passed"} for row in results]
        payload = {"sha": self.sha, "exit_code": int(exitstatus), "results": results}
        self.destination.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
