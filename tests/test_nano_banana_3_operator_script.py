from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest


def _mount_filter() -> str:
    script = Path("scripts/tanya-nano3-operator.sh").read_text()
    command = script.index('jq -e --arg src "$data_dir"')
    start = script.index("'", command) + 1
    end = script.index("\n' <<<", start)
    return script[start:end]


@pytest.mark.parametrize(
    ("extra_mount", "expected"),
    [
        ({"RW": True, "Source": "/srv/banano/logs", "Destination": "/app/logs"}, True),
        ({"RW": False, "Source": "/srv/banano/astro", "Destination": "/app/astro-assets"}, True),
        ({"RW": True, "Source": "/srv/banano", "Destination": "/app/parent"}, False),
    ],
)
def test_operator_mount_filter_preserves_mount_object_with_production_mounts(
    extra_mount, expected
):
    if not shutil.which("jq"):
        pytest.skip("jq is required to exercise the production shell filter")
    source = "/srv/banano/data"
    mounts = [{
        "Name": "/banano-kling-bot",
        "Mounts": [
            {"RW": True, "Source": source, "Destination": "/app/data"},
            extra_mount,
        ],
    }]
    result = subprocess.run(
        ["jq", "-e", "--arg", "src", source, _mount_filter()],
        input=json.dumps(mounts),
        text=True,
        capture_output=True,
        check=False,
    )
    assert (result.returncode == 0) is expected, result.stderr or result.stdout
