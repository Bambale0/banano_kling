import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("body", "expected", "exit_code"),
    [
        ("def test_case(): assert True", "passed", 0),
        ("def test_case(): assert False", "not_passed", 1),
        ("@pytest.mark.skip\ndef test_case(): pass", "not_passed", 0),
        ("@pytest.mark.xfail\ndef test_case(): assert False", "not_passed", 0),
        ("@pytest.mark.xfail\ndef test_case(): pass", "not_passed", 0),
        ("@pytest.fixture\ndef resource():\n    yield\n    assert False\ndef test_case(resource): pass", "not_passed", 1),
    ],
)
def test_actual_pytest_session_evidence(tmp_path, body, expected, exit_code):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-q")
    git("-c", "user.name=UGC test", "-c", "user.email=ugc@example.invalid", "commit", "--allow-empty", "-qm", "fixture")
    sha = git("rev-parse", "HEAD")
    (tmp_path / "test_case.py").write_text("import pytest\n" + body + "\n")
    destination = tmp_path / "evidence.json"
    env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTEST_ADDOPTS": ""}
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "scripts.ci.ugc_pytest_evidence", "--ugc-evidence", str(destination)],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30, check=False,
    )
    assert run.returncode == exit_code, run.stdout + run.stderr
    report = json.loads(destination.read_text())
    assert report == {"sha": sha, "exit_code": exit_code, "results": [{"id": "test_case.py::TestCases::test_case" if "class TestCases" in body else "test_case.py::test_case", "outcome": expected}]}


@pytest.mark.parametrize(
    ("body", "expected", "exit_code"),
    [
        ("with self.subTest(case=1): self.assertTrue(True)\n        with self.subTest(case=2): self.assertTrue(True)", "passed", 0),
        ("with self.subTest(case=1): self.assertTrue(False)", "not_passed", 1),
        ("with self.subTest(case=1): self.skipTest('not executed')", "not_passed", 0),
    ],
)
def test_unittest_subtests_evidence(tmp_path, body, expected, exit_code):
    test_actual_pytest_session_evidence(
        tmp_path,
        "import unittest\nclass TestCases(unittest.TestCase):\n    def test_case(self):\n        " + body,
        expected,
        exit_code,
    )
