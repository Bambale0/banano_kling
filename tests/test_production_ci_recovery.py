"""Production CI recovery must preserve exact-SHA and image gates."""
import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest

ROOT = Path(__file__).resolve().parents[1]
CI = ROOT / ".github/workflows/ci.yml"
DEPLOY = ROOT / ".github/workflows/deploy-production-reliable.yml"
SHA = "a" * 40


def step(path, name):
    marker = f"      - name: {name}\n"
    source = path.read_text(encoding="utf-8")
    assert marker in source
    lines = source.split(marker, 1)[1].splitlines()
    result = []
    for line in lines:
        if line.strip() and not line.startswith("        "):
            break
        result.append(line)
    return "\n".join(result)


def script(path, name):
    body = step(path, name).split("        run: |\n", 1)[1]
    return textwrap.dedent(body)


def execute(body, env):
    return subprocess.run(
        ["bash", "-c", body],
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )


@pytest.mark.parametrize("ref,expected", [
    ("refs/heads/tanyapi", 0), ("refs/heads/dev", 1),
    ("refs/heads/main", 1), ("refs/tags/tanyapi", 1),
])
def test_manual_ci_only_on_production_branch(ref, expected):
    assert "  workflow_dispatch:" in CI.read_text()
    result = execute(script(CI, "Require production branch for manual recovery"), {
        "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": ref,
    })
    assert result.returncode == expected
    lint = step(CI, "Record GitHub lint result")
    assert "RECOVERY_GUARD:" in lint
    assert '"$RECOVERY_GUARD" = success' in lint


@pytest.mark.parametrize("event,publish,expected", [
    ("workflow_dispatch", "skipped", "false"),
    ("workflow_dispatch", "success", "true"),
    ("push", "skipped", "false"),
    ("pull_request", "skipped", "true"),
])
def test_release_image_publication_is_mandatory(event, publish, expected, tmp_path):
    for name in ("Log in to GitHub Container Registry", "Publish verified image"):
        condition = step(CI, name)
        assert "github.event_name == 'workflow_dispatch'" in condition
        assert "github.ref == 'refs/heads/tanyapi'" in condition
    output = tmp_path / "output"
    env = dict.fromkeys(("CHECKOUT", "IMAGE", "BUILDX", "BUILD", "VERIFY", "COMPOSE", "LOGIN"), "success")
    env.update(EVENT_NAME=event, PUBLISH=publish, GITHUB_OUTPUT=str(output))
    assert execute(script(CI, "Record GitHub Docker result"), env).returncode == 0
    assert output.read_text().strip() == f"passed={expected}"
    status = CI.read_text().split("  publish_status:", 1)[1]
    assert "needs: [lint, test, miniapp_e2e, docker_image]" in status
    assert "github.event_name == 'workflow_dispatch'" in status


@pytest.mark.parametrize("deploy_event,ci_event,branch,sha,conclusion,expected", [
    ("workflow_dispatch", "workflow_dispatch", "tanyapi", SHA, "success", 0),
    ("workflow_dispatch", "push", "tanyapi", SHA, "success", 0),
    ("workflow_dispatch", "workflow_dispatch", "tanyapi", SHA, "failure", 1),
    ("workflow_dispatch", "workflow_dispatch", "dev", SHA, "success", 1),
    ("workflow_dispatch", "workflow_dispatch", "tanyapi", "b" * 40, "success", 1),
    ("workflow_dispatch", "pull_request", "tanyapi", SHA, "success", 1),
    ("push", "push", "tanyapi", SHA, "success", 0),
    ("push", "workflow_dispatch", "tanyapi", SHA, "success", 1),
])
def test_deploy_requires_exact_successful_production_ci(
    deploy_event, ci_event, branch, sha, conclusion, expected, tmp_path,
):
    # gh is stubbed at the process boundary, including intentionally mismatched
    # responses to verify the deploy gate fails closed independently of filters.
    gh = tmp_path / "gh"
    gh.write_text(f"#!{sys.executable}\n" + """import os, sys
from pathlib import Path
Path(os.environ["QUERY_LOG"]).write_text("\\n".join(sys.argv[1:]))
print(os.environ["MOCK_RUN"])
""")
    gh.chmod(0o700)
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps({"before": "0" * 40}))
    query = tmp_path / "query"
    run = {"id": 123, "status": "completed", "conclusion": conclusion,
           "head_sha": sha, "head_branch": branch, "event": ci_event}
    result = execute(script(DEPLOY, "Require production branch and verified code"), {
        "GITHUB_REF": "refs/heads/tanyapi", "GITHUB_SHA": SHA,
        "GITHUB_EVENT_NAME": deploy_event, "GITHUB_EVENT_PATH": str(event_path),
        "GITHUB_REPOSITORY": "example/example", "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "QUERY_LOG": str(query), "MOCK_RUN": json.dumps(run),
    })
    assert result.returncode == expected, result.stdout + result.stderr
    args = query.read_text()
    assert f"head_sha={SHA}" in args
    assert "branch=tanyapi" in args
    if deploy_event == "push":
        assert "event=push" in args
    else:
        assert 'select(.event == "push" or .event == "workflow_dispatch")' in args
