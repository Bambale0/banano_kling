"""Orchestrate a paired rollback; host I/O is supplied by the production adapter."""

from __future__ import annotations

import re
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

_SHA = re.compile(r"[a-f0-9]{40}")
_DIGEST = re.compile(r"sha256:[a-f0-9]{64}")


class RollbackRejected(RuntimeError):
    """No production cutover was attempted."""


class RollbackRecovered(RuntimeError):
    """Cutover failed, and the original pair was restored and verified."""


class RollbackUncertain(RuntimeError):
    """The deploy hold stays in place. Operator intervention is required."""


@dataclass(frozen=True)
class Release:
    revision: str
    image_id: str
    frontend_digest: str
    schema_digest: str
    runtime_digest: str

    def __post_init__(self) -> None:
        if not _SHA.fullmatch(self.revision) or not all(
            _DIGEST.fullmatch(value)
            for value in (self.image_id, self.frontend_digest, self.schema_digest, self.runtime_digest)
        ):
            raise RollbackRejected("invalid release manifest")


class Host(Protocol):
    """All methods require the shared production deploy lock."""

    def locked(self) -> AbstractContextManager[None]: ...
    def has_hold(self) -> bool: ...
    def live_pair(self) -> Release: ...
    def previous_verified(self, current: Release) -> Release: ...
    def verify_artifacts(self, release: Release) -> None: ...
    def set_hold(self, current: Release, target: Release) -> None: ...
    def activate(self, release: Release) -> None: ...
    def verify_live(self, release: Release) -> None: ...
    def clear_hold(self) -> None: ...


def rollback(host: Host, expected_current: str) -> Release:
    if not _SHA.fullmatch(expected_current):
        raise RollbackRejected("expected current revision must be an exact SHA")

    with host.locked():
        if host.has_hold():
            raise RollbackRejected("an existing emergency deploy hold needs reconciliation")
        current = host.live_pair()
        if current.revision != expected_current:
            raise RollbackRejected("live revision moved; no cutover")
        target = host.previous_verified(current)
        if target.revision == current.revision:
            raise RollbackRejected("previous release must differ from current")
        if (current.schema_digest, current.runtime_digest) != (target.schema_digest, target.runtime_digest):
            raise RollbackRejected("database schema or runtime configuration is incompatible")
        # Never cut over unless we can restore the source as well as install the target.
        host.verify_artifacts(current)
        host.verify_artifacts(target)
        host.set_hold(current, target)
        try:
            host.activate(target)
            host.verify_live(target)
        except (Exception, KeyboardInterrupt) as cause:
            try:
                host.activate(current)
                host.verify_live(current)
                host.clear_hold()
            except (Exception, KeyboardInterrupt) as recovery:
                raise RollbackUncertain("original pair not verified; deploy hold retained") from recovery
            raise RollbackRecovered("cutover failed; original pair restored and verified") from cause
        # The hold remains until a separate, reconciled, protected deployment.
        return target
