from contextlib import contextmanager
from dataclasses import replace

import pytest

from scripts.fast_rollback_core import (
    Release,
    RollbackRecovered,
    RollbackRejected,
    RollbackUncertain,
    rollback,
)


def release(sha):
    return Release(sha * 40, "sha256:" + sha * 64, "sha256:" + sha * 64, "sha256:" + "e" * 64, "sha256:" + "f" * 64)


class FakeHost:
    def __init__(self):
        self.current = release("a")
        self.target = release("b")
        self.hold = False
        self.lock = False
        self.events = []
        self.fail_artifact = set()
        self.fail_live = set()

    @contextmanager
    def locked(self):
        self.lock = True
        try:
            yield
        finally:
            self.lock = False

    def has_hold(self):
        assert self.lock
        return self.hold

    def live_pair(self):
        assert self.lock
        return self.current

    def previous_verified(self, current):
        assert self.lock and current == self.current
        return self.target

    def verify_artifacts(self, value):
        assert self.lock
        self.events.append(("artifacts", value.revision))
        if value in self.fail_artifact:
            raise RollbackRejected("artifact missing")

    def set_hold(self, current, target):
        assert self.lock and (current, target) == (self.current, self.target)
        self.hold = True

    def activate(self, value):
        assert self.lock and self.hold
        self.events.append(("activate", value.revision))

    def verify_live(self, value):
        assert self.lock and self.hold
        self.events.append(("health", value.revision))
        if value in self.fail_live:
            raise RuntimeError("health check failed")

    def clear_hold(self):
        assert self.lock
        self.hold = False


def test_switches_verified_pair_and_keeps_deploy_hold():
    host = FakeHost()
    assert rollback(host, host.current.revision) == host.target
    assert host.events == [
        ("artifacts", host.current.revision),
        ("artifacts", host.target.revision),
        ("activate", host.target.revision),
        ("health", host.target.revision),
    ]
    assert host.hold and not host.lock


@pytest.mark.parametrize("reason", ["hold", "moved", "schema", "config", "target_missing", "source_missing"])
def test_failed_preflight_does_not_activate(reason):
    host = FakeHost()
    expected = host.current.revision
    if reason == "hold":
        host.hold = True
    elif reason == "moved":
        expected = "c" * 40
    elif reason == "schema":
        host.target = replace(host.target, schema_digest="sha256:" + "a" * 64)
    elif reason == "config":
        host.target = replace(host.target, runtime_digest="sha256:" + "a" * 64)
    else:
        host.fail_artifact.add(host.target if reason == "target_missing" else host.current)
    with pytest.raises(RollbackRejected):
        rollback(host, expected)
    assert not any(action == "activate" for action, _ in host.events)
    assert host.hold is (reason == "hold")


@pytest.mark.parametrize("recovery_fails", [False, True])
def test_unhealthy_target_restores_source_or_keeps_hold(recovery_fails):
    host = FakeHost()
    host.fail_live = {host.target, host.current} if recovery_fails else {host.target}
    with pytest.raises(RollbackUncertain if recovery_fails else RollbackRecovered):
        rollback(host, host.current.revision)
    assert host.events[-2:] == [("activate", host.current.revision), ("health", host.current.revision)]
    assert host.hold is recovery_fails
