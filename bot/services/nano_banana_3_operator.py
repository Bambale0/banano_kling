"""One-model operator publisher over a container-local, kernel-authenticated socket.

Existing Telegram admin authorization and audit paths are independent. This
publisher has no public HTTP route, Telegram impersonation, or generation method.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import re
import socket
import stat
import struct
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Keep the root-side socket client independent of app-owned price.json.
from bot.services.nano_banana_3_contract import MODEL, QUALITY_PRICE_KEYS

LOGGER = logging.getLogger(__name__)
SOCKET_DIR = Path("/tmp/banano-kling-nano3-operator")
SOCKET_PATH = SOCKET_DIR / "control.sock"
MAX_MESSAGE_BYTES = 4096
_SHA = re.compile(r"[0-9a-f]{40}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_QUALITIES = tuple(QUALITY_PRICE_KEYS)
_ACTOR = "production-container-root-operator"
_OPERATOR_UID = 0
ADMISSION_MAX_AGE_SECONDS = 75


class PublishRejected(Exception):
    """Sanitized operator error code; never contains configuration or secrets."""


def _fingerprint(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _json_bytes(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _prepare_socket_directory(path: Path) -> None:
    """Allow the root operator to traverse, but not list or modify, this directory.

    The operator socket itself grants connect permission separately; SO_PEERCRED
    remains the authorization boundary. No group/world write permission is ever
    accepted on this directory.
    """
    path.mkdir(mode=0o701, exist_ok=True)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise PublishRejected("unsafe_socket_directory") from exc
    try:
        meta = os.fstat(fd)
        if (
            not stat.S_ISDIR(meta.st_mode)
            or meta.st_uid != os.geteuid()
            or meta.st_mode & 0o022
        ):
            raise PublishRejected("unsafe_socket_directory")
        os.fchmod(fd, 0o701)
    finally:
        os.close(fd)


def _release_admitted(path: Path, release: str) -> bool:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as file:
            meta = os.fstat(file.fileno())
            return (
                stat.S_ISREG(meta.st_mode) and meta.st_uid == _OPERATOR_UID
                and stat.S_IMODE(meta.st_mode) == 0o444
                and 0 <= time.time() - meta.st_mtime <= ADMISSION_MAX_AGE_SECONDS
                and file.read(42) == f"{release}\n".encode()
            )
    except OSError:
        return False


def _rate_map(value: Any) -> dict[str, float]:
    if not isinstance(value, dict) or set(value) != set(_QUALITIES):
        raise PublishRejected("three_rates_required")
    if any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in value.values()):
        raise PublishRejected("positive_finite_rates_required")
    return {quality: float(value[quality]) for quality in _QUALITIES}


def _plan(raw: dict, standard: dict, creator: dict, validator: Callable[[dict], Any]) -> tuple[dict, str]:
    updated = deepcopy(raw)
    image = updated["costs_reference"]["image_models"]
    tariff = updated["creator_tariff"]
    if tariff.get("enabled") is not True:
        raise PublishRejected("creator_tariff_inactive")
    entry = tariff.setdefault("image_models", {}).setdefault(MODEL, {})
    custom = entry.setdefault("quality_costs", {})
    availability = updated.setdefault("nano_banana_3", {})
    for q, key in QUALITY_PRICE_KEYS.items():
        if image.get(key) is not None and image[key] != standard[q]:
            raise PublishRejected("standard_rate_already_differs")
        if custom.get(q) is not None and custom[q] != creator[q]:
            raise PublishRejected("creator_rate_already_differs")
        image[key] = standard[q]
        custom[q] = creator[q]
    already_matching = availability.get("enabled") is True
    if already_matching:
        old_image = raw["costs_reference"]["image_models"]
        old_creator = raw["creator_tariff"].get("image_models", {}).get(MODEL, {}).get("quality_costs", {})
        if not all(old_image.get(key) == standard[q] and old_creator.get(q) == creator[q]
                   for q, key in QUALITY_PRICE_KEYS.items()):
            raise PublishRejected("already_enabled_without_exact_rates")
    availability["enabled"] = True
    try:
        validator(tariff)
    except ValueError as exc:
        raise PublishRejected("creator_validation_failed") from exc
    return updated, "no_change" if updated == raw else "six_rates_and_enable"


def _append_audit(path: Path, record: dict) -> None:
    flags = os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW
    created = False
    try:
        fd = os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o600)
        created = True
    except FileExistsError:
        fd = os.open(path, flags)

    try:
        meta = os.fstat(fd)
        if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.geteuid() or meta.st_mode & 0o077:
            raise PublishRejected("unsafe_audit_file")
        start = os.lseek(fd, 0, os.SEEK_END)
        payload = _json_bytes(record) + b"\n"
        try:
            offset = 0
            while offset < len(payload):
                written = os.write(fd, payload[offset:])
                if written <= 0:
                    raise OSError("short audit write")
                offset += written
            os.fsync(fd)
        except OSError:
            # A failed fsync can happen after the full line reached the page
            # cache. Remove that possibly-visible terminal event before the
            # caller rolls back the price file and records the final outcome.
            try:
                os.ftruncate(fd, start)
                os.fsync(fd)
            except OSError as recovery_error:
                raise PublishRejected(
                    "audit_append_uncertain_requires_manual_review"
                ) from recovery_error
            raise
    finally:
        os.close(fd)

    # The directory entry is new only for the first `requested` record. Later
    # terminal appends need only file fsync; a directory fsync failure after an
    # `applied` record must never manufacture a second terminal transition.
    if created:
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def _replace_if_current(path: Path, before: bytes, next_bytes: bytes) -> None:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise PublishRejected("unsafe_price_path")
    fd, temporary = tempfile.mkstemp(prefix=".nb3-price-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            os.fchmod(file.fileno(), stat.S_IMODE(info.st_mode))
            file.write(next_bytes)
            file.flush()
            os.fsync(file.fileno())
        # No await from this compare through commit/reload. Existing admin writes
        # on this same event loop cannot interleave with these operations.
        if path.read_bytes() != before:
            raise PublishRejected("configuration_changed")
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class Nano3OperatorPublisher:
    def __init__(
        self,
        *,
        release: str,
        price_path: Path,
        creator_validator: Callable[[dict], Any],
        provider_models: Callable[[], Awaitable[set[str]]],
        reload_configuration: Callable[[], bool],
        runtime_state: Callable[[], dict],
        publish_lock: asyncio.Lock,
        is_admitted: Callable[[], bool],
    ) -> None:
        self.release = release
        self.price_path = price_path
        self.audit_path = price_path.with_name(".nano-banana-3-operator-audit.jsonl")
        self.creator_validator = creator_validator
        self.provider_models = provider_models
        self.reload_configuration = reload_configuration
        self.runtime_state = runtime_state
        self._lock = publish_lock
        self._accepting = True
        self._is_admitted = is_admitted

    def _require_admission(self) -> None:
        if not self._accepting:
            raise PublishRejected("publisher_draining")
        if not self._is_admitted():
            raise PublishRejected("operator_target_not_admitted")

    async def execute(self, request: dict, *, uid: int) -> dict:
        if type(uid) is not int or uid != _OPERATOR_UID:
            raise PublishRejected("operator_peer_not_authorized")
        if not isinstance(request, dict):
            raise PublishRejected("invalid_request")
        action = request.get("action")
        expected_keys = {"action", "release", "standard", "creator", "enabled"}
        if action == "reconcile":
            if set(request) != {"action", "release", "preview"} or request["release"] != self.release:
                raise PublishRejected("invalid_reconciliation_request")
            async with self._lock:
                self._require_admission()
                return self._reconcile(request["preview"], uid=uid)
        if action == "apply":
            expected_keys.add("preview")
        if action not in {"preview", "apply"} or set(request) != expected_keys or request["enabled"] is not True:
            raise PublishRejected("invalid_request")
        if not _SHA.fullmatch(self.release) or request["release"] != self.release:
            raise PublishRejected("release_mismatch")
        standard, creator = _rate_map(request["standard"]), _rate_map(request["creator"])
        async with self._lock:
            self._require_admission()
            try:
                if "nano-banana-3" not in await asyncio.wait_for(self.provider_models(), timeout=10):
                    raise PublishRejected("provider_model_unavailable")
            except PublishRejected:
                raise
            except Exception as exc:
                raise PublishRejected("provider_catalog_unverified") from exc
            self._require_admission()
            self._assert_audit_resolved()
            before = self.price_path.read_bytes()
            updated, plan_kind = _plan(json.loads(before), standard, creator, self.creator_validator)
            fingerprint = _fingerprint(_json_bytes({
                "current": _fingerprint(before), "release": self.release,
                "standard": standard, "creator": creator, "enabled": True,
            }))
            result = {
                "release": self.release, "model": MODEL, "standard": standard,
                "creator": creator, "enabled": True, "provider_available": True, "preview": fingerprint,
                "plan": plan_kind,
            }
            if action == "preview":
                return {"status": "preview", **result}
            preview = request.get("preview")
            if not isinstance(preview, str) or not _DIGEST.fullmatch(preview) or preview != fingerprint:
                raise PublishRejected("preview_stale_or_scope_changed")
            expected_runtime = {"standard": standard, "creator": creator, "enabled": True}
            if plan_kind == "no_change":
                if self.runtime_state() != expected_runtime:
                    raise PublishRejected("runtime_configuration_mismatch")
                return {"status": "already_applied", **result}
            after = (json.dumps(updated, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
            raw_before = json.loads(before)
            ordinary_before = raw_before["costs_reference"]["image_models"]
            creator_before = raw_before["creator_tariff"].get("image_models", {}).get(MODEL, {}).get("quality_costs", {})
            gate_before = raw_before.get("nano_banana_3", {})
            audit = {
                "prior_cells": {
                    "standard": {key: ordinary_before[key] for key in QUALITY_PRICE_KEYS.values() if key in ordinary_before},
                    "creator": {q: creator_before[q] for q in _QUALITIES if q in creator_before},
                    "enabled": {"enabled": gate_before["enabled"]} if "enabled" in gate_before else {},
                },
                "utc": datetime.now(UTC).isoformat(), "principal": _ACTOR, "peer_uid": uid,
                "release": self.release, "model": MODEL, "preview": fingerprint,
                "before_fingerprint": _fingerprint(before), "after_fingerprint": _fingerprint(after),
                "before_runtime": self.runtime_state(),
                "standard": standard, "creator": creator, "enable": True,
            }
            _append_audit(self.audit_path, {**audit, "outcome": "requested"})
            written = False
            try:
                _replace_if_current(self.price_path, before, after)
                written = True
                if (not self.reload_configuration() or self.price_path.read_bytes() != after
                        or self.runtime_state() != expected_runtime):
                    raise PublishRejected("runtime_or_disk_readback_mismatch")
                _append_audit(self.audit_path, {
                    **audit, "outcome": "applied", "after_fingerprint": _fingerprint(after),
                })
            except Exception as exc:
                # A directory fsync can fail after os.replace succeeded.
                if written or self.price_path.read_bytes() == after:
                    written = True
                    _replace_if_current(self.price_path, after, before)
                    if not self.reload_configuration() or self.price_path.read_bytes() != before:
                        raise PublishRejected("rollback_readback_failed")
                if isinstance(exc, PublishRejected) and str(exc) == "audit_append_uncertain_requires_manual_review":
                    # Do not append another terminal event to an audit stream
                    # whose attempted truncation could not be durably confirmed.
                    raise
                _append_audit(self.audit_path, {**audit, "outcome": "rolled_back" if written else "not_applied"})
                raise
            return {"status": "applied", **result}

    def _pending_audit(self) -> dict[str, dict]:
        try:
            fd = os.open(self.audit_path, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return {}
        pending = {}
        with os.fdopen(fd, "rb") as file:
            meta = os.fstat(file.fileno())
            if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.geteuid() or meta.st_mode & 0o077:
                raise PublishRejected("unsafe_audit_file")
            for line in file:
                try:
                    record = json.loads(line)
                    fingerprint = record["preview"]
                    outcome = record["outcome"]
                    if not line.endswith(b"\n") or not _DIGEST.fullmatch(fingerprint):
                        raise ValueError
                    if outcome == "requested":
                        if fingerprint in pending:
                            raise ValueError
                        pending[fingerprint] = record
                    elif outcome in {"applied", "not_applied", "rolled_back",
                                     "reconciled_applied", "reconciled_not_applied"}:
                        pending.pop(fingerprint)
                    else:
                        raise ValueError
                except (KeyError, TypeError, ValueError) as exc:
                    raise PublishRejected("audit_corrupt_requires_manual_review") from exc
        return pending

    def _assert_audit_resolved(self) -> None:
        if self._pending_audit():
            raise PublishRejected("unresolved_audit_intent")

    def _reconcile(self, preview: Any, *, uid: int) -> dict:
        if not isinstance(preview, str) or not _DIGEST.fullmatch(preview):
            raise PublishRejected("invalid_reconciliation_request")
        record = self._pending_audit().get(preview)
        if record is None:
            raise PublishRejected("requested_intent_not_found")
        disk = _fingerprint(self.price_path.read_bytes())
        runtime = self.runtime_state()
        expected = {"standard": record["standard"], "creator": record["creator"], "enabled": True}
        if disk == record["after_fingerprint"] and runtime == expected:
            outcome = "reconciled_applied"
        elif disk == record["before_fingerprint"] and runtime == record["before_runtime"]:
            outcome = "reconciled_not_applied"
        else:
            raise PublishRejected("audit_intent_unresolved_state")
        _append_audit(self.audit_path, {
            **record, "utc": datetime.now(UTC).isoformat(), "peer_uid": uid,
            "reconciled_release": self.release, "outcome": outcome,
        })
        return {"status": outcome, "release": self.release, "model": MODEL, "preview": preview}


def _peer_uid(writer: asyncio.StreamWriter) -> int:
    peer = writer.get_extra_info("socket")
    if peer is None or not hasattr(socket, "SO_PEERCRED"):
        raise PublishRejected("operator_peer_not_authorized")
    _pid, uid, _gid = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
    return uid


async def _serve(publisher: Nano3OperatorPublisher, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        uid = _peer_uid(writer)
        if uid != _OPERATOR_UID:
            raise PublishRejected("operator_peer_not_authorized")
        body = await asyncio.wait_for(reader.readline(), timeout=3)
        if not body.endswith(b"\n") or len(body) > MAX_MESSAGE_BYTES:
            raise PublishRejected("invalid_request")
        result = await publisher.execute(json.loads(body), uid=uid)
    except asyncio.CancelledError:
        writer.close()
        await writer.wait_closed()
        raise
    except PublishRejected as exc:
        result = {"status": "rejected", "code": str(exc)}
    except (ValueError, TimeoutError):
        result = {"status": "rejected", "code": "invalid_request"}
    except Exception:
        LOGGER.exception("Nano Banana 3 operator publisher failure")
        result = {"status": "rejected", "code": "publisher_failed"}
    try:
        writer.write(_json_bytes(result) + b"\n")
        await writer.drain()
    finally:
        writer.close()
        await writer.wait_closed()


class OperatorListener:
    def __init__(self, publisher: Nano3OperatorPublisher) -> None:
        self.publisher = publisher
        self.server: asyncio.AbstractServer | None = None
        self.tasks: set[asyncio.Task] = set()

    def accepted(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if not self.publisher._accepting:
            writer.close()
            return
        task = asyncio.create_task(_serve(self.publisher, reader, writer))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def close(self) -> None:
        self.publisher._accepting = False
        if self.server is not None:
            self.server.close()
        # A handler that has only awaited provider/read/lock has not changed
        # storage. The before/after commit and audit section never yields.
        tasks = tuple(self.tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self.server is not None:
            await self.server.wait_closed()


async def start_nano3_operator_publisher() -> OperatorListener | None:
    release = os.environ.get("BANANO_APP_REVISION", "")
    if not _SHA.fullmatch(release) or not hasattr(socket, "SO_PEERCRED") or os.geteuid() == 0:
        return None
    from bot.creator_tariff import image_quality_rates, validate_creator_tariff_config
    from bot.internal_admin_tariffs import _publish_lock
    from bot.services.nano_banana_3_settings import public_enabled
    from bot.services.neironych_nano_banana_provider import nano_banana_3_provider
    from bot.services.preset_manager import preset_manager

    _prepare_socket_directory(SOCKET_DIR)
    if SOCKET_PATH.exists() or SOCKET_PATH.is_symlink():
        current = SOCKET_PATH.lstat()
        if not stat.S_ISSOCK(current.st_mode) or current.st_uid != os.geteuid():
            raise PublishRejected("unsafe_socket_path")
        try:
            _reader, existing = await asyncio.open_unix_connection(SOCKET_PATH)
        except ConnectionRefusedError:
            SOCKET_PATH.unlink()
        else:
            existing.close()
            await existing.wait_closed()
            raise PublishRejected("operator_socket_already_in_use")

    def runtime_rates(tariff: str | None = None) -> dict | None:
        try:
            return image_quality_rates(MODEL, **({"tariff": tariff} if tariff is not None else {}))
        except (ValueError, KeyError):
            return None

    publisher = Nano3OperatorPublisher(
        release=release,
        price_path=preset_manager.price_path,
        creator_validator=validate_creator_tariff_config,
        provider_models=nano_banana_3_provider.api.available_models,
        reload_configuration=preset_manager.reload,
        runtime_state=lambda: {
            "standard": runtime_rates(),
            "creator": runtime_rates("creator"),
            "enabled": public_enabled(),
        },
        publish_lock=_publish_lock(),
        is_admitted=lambda: _release_admitted(preset_manager.price_path.with_name(".nano3-operator-target"), release),
    )
    listener = OperatorListener(publisher)
    listener.server = await asyncio.start_unix_server(listener.accepted, path=SOCKET_PATH, limit=MAX_MESSAGE_BYTES)
    try:
        SOCKET_PATH.chmod(0o606)
    except OSError:
        await listener.close()
        raise
    return listener


async def _client(body: bytes) -> int:
    if not body.strip() or len(body) >= MAX_MESSAGE_BYTES:
        return 2
    reader, writer = await asyncio.open_unix_connection(SOCKET_PATH, limit=MAX_MESSAGE_BYTES)
    try:
        # Only send one frame as a compact JSON object; stdin is private.
        writer.write(_json_bytes(json.loads(body)) + b"\n")
        await writer.drain()
        response = await asyncio.wait_for(reader.readline(), timeout=18)
    finally:
        writer.close()
        await writer.wait_closed()
    sys.stdout.buffer.write(response)
    return 0 if response and json.loads(response).get("status") != "rejected" else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_client(sys.stdin.buffer.read(MAX_MESSAGE_BYTES))))
