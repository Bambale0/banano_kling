from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import bot.services.nano_banana_3_operator as operator_module
from bot.services.nano_banana_3_operator import (
    Nano3OperatorPublisher,
    PublishRejected,
    _prepare_socket_directory,
    _serve,
)

REVISION = "a" * 40
STANDARD = {"1K": 3, "2K": 4, "4K": 5}
CREATOR = {"1K": 2, "2K": 3, "4K": 4}


class Runtime:
    def __init__(self, path):
        self.path = path
        self.available = True
        self.bad_readback = False
        self.reloaded = 0

    async def models(self):
        return {"nano-banana-3"} if self.available else {"nano-banana-2.1"}

    def reload(self):
        self.reloaded += 1
        return True

    def snapshot(self):
        raw = json.loads(self.path.read_bytes())
        base = raw["costs_reference"]["image_models"]
        rates = raw["creator_tariff"]["image_models"].get("banana_3", {}).get("quality_costs", {})
        return {
            "standard": {q: base.get(f"banana_3_{q.lower()}") for q in STANDARD},
            "creator": rates,
            "enabled": raw["nano_banana_3"]["enabled"] and not self.bad_readback,
        }


@pytest.fixture
def operator(tmp_path):
    path = tmp_path / "price.json"
    initial = {
        "costs_reference": {"image_models": {"banana_2": 1.25, "model_x": 7}},
        "creator_tariff": {"enabled": True, "image_models": {
            "banana_2": {"quality_costs": {"1K": 2, "2K": 2, "4K": 2}},
        }},
        "nano_banana_3": {"enabled": False, "preserve": "sentinel"},
        "other": {"untouched": [1, 2]},
    }
    path.write_text(json.dumps(initial), encoding="utf-8")
    runtime = Runtime(path)

    def validate(creator):
        assert creator["enabled"] and creator["image_models"]["banana_3"]["quality_costs"] == CREATOR

    publisher = Nano3OperatorPublisher(
        release=REVISION, price_path=path, creator_validator=validate,
        provider_models=runtime.models, reload_configuration=runtime.reload, runtime_state=runtime.snapshot,
        publish_lock=asyncio.Lock(), is_admitted=lambda: True,
    )
    request = {"action": "preview", "release": REVISION, "standard": STANDARD, "creator": CREATOR, "enabled": True}
    return publisher, runtime, request, initial


def test_root_socket_client_import_does_not_open_app_owned_price_config():
    script = r"""
import sys

class BlockPresetManagerImport:
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "bot.services.preset_manager":
            raise AssertionError("root socket client imported app-owned price manager")

sys.meta_path.insert(0, BlockPresetManagerImport())
import bot.services.nano_banana_3_operator  # noqa: E402
assert "bot.services.preset_manager" not in sys.modules
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


@pytest.mark.asyncio
async def test_scoped_persist_reload_audit_and_idempotent_readback(operator):
    publisher, runtime, request, initial = operator
    before_bytes = runtime.path.read_bytes()
    before = await publisher.execute(request, uid=0)
    assert before["status"] == "preview"
    assert runtime.path.read_bytes() == before_bytes
    assert not publisher.audit_path.exists()
    assert runtime.reloaded == 0

    applied = await publisher.execute({**request, "action": "apply", "preview": before["preview"]}, uid=0)
    assert applied["status"] == "applied"
    assert runtime.reloaded == 1
    assert runtime.snapshot() == {"standard": STANDARD, "creator": CREATOR, "enabled": True}
    latest = json.loads(runtime.path.read_bytes())
    for q in STANDARD:
        latest["costs_reference"]["image_models"].pop(f"banana_3_{q.lower()}")
    latest["creator_tariff"]["image_models"].pop("banana_3")
    latest["nano_banana_3"]["enabled"] = False
    assert latest == initial
    audit = [json.loads(row) for row in publisher.audit_path.read_text().splitlines()]
    assert [row["outcome"] for row in audit] == ["requested", "applied"]
    assert {row["principal"] for row in audit} == {"production-container-root-operator"}
    now = await publisher.execute(request, uid=0)
    again = await publisher.execute({**request, "action": "apply", "preview": now["preview"]}, uid=0)
    assert again["status"] == "already_applied" and runtime.reloaded == 1


@pytest.mark.asyncio
async def test_denies_unauthorized_wrong_release_changed_config_or_unavailable_provider(operator):
    publisher, runtime, request, initial = operator
    with pytest.raises(PublishRejected, match="operator_peer_not_authorized"):
        await publisher.execute(request, uid=10001)
    with pytest.raises(PublishRejected, match="release_mismatch"):
        await publisher.execute({**request, "release": "b" * 40}, uid=0)
    runtime.available = False
    with pytest.raises(PublishRejected, match="provider_model_unavailable"):
        await publisher.execute(request, uid=0)
    runtime.available = True
    preview = await publisher.execute(request, uid=0)
    changed = {**initial, "unrelated": ["new value"]}
    runtime.path.write_text(json.dumps(changed), encoding="utf-8")
    with pytest.raises(PublishRejected, match="preview_stale"):
        await publisher.execute({**request, "action": "apply", "preview": preview["preview"]}, uid=0)
    assert json.loads(runtime.path.read_bytes()) == changed
    assert not publisher.audit_path.exists()


@pytest.mark.asyncio
async def test_terminal_audit_fsync_failure_truncates_record_before_price_rollback(operator, monkeypatch):
    publisher, runtime, request, _ = operator
    original = runtime.path.read_bytes()
    preview = await publisher.execute(request, uid=0)
    real_fsync = os.fsync
    audit_fsyncs = 0

    def fail_once_after_terminal_record(fd):
        nonlocal audit_fsyncs
        try:
            target = os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            target = ""
        if target == str(publisher.audit_path):
            audit_fsyncs += 1
            if audit_fsyncs == 2:
                raise OSError("injected audit fsync failure after terminal write")
        return real_fsync(fd)

    monkeypatch.setattr(operator_module.os, "fsync", fail_once_after_terminal_record)
    with pytest.raises(OSError, match="injected audit fsync failure"):
        await publisher.execute(
            {**request, "action": "apply", "preview": preview["preview"]}, uid=0
        )

    assert runtime.path.read_bytes() == original
    audit = [json.loads(row) for row in publisher.audit_path.read_text().splitlines()]
    assert [row["outcome"] for row in audit] == ["requested", "rolled_back"]
    assert publisher._pending_audit() == {}
    assert audit_fsyncs == 4  # requested, failed applied + truncate, rolled_back


@pytest.mark.asyncio
async def test_uncertain_audit_truncation_leaves_reconcilable_intent(operator, monkeypatch):
    publisher, runtime, request, _ = operator
    original = runtime.path.read_bytes()
    preview = await publisher.execute(request, uid=0)
    real_fsync = os.fsync
    audit_fsyncs = 0

    def fail_append_and_recovery_fsync(fd):
        nonlocal audit_fsyncs
        try:
            target = os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            target = ""
        if target == str(publisher.audit_path):
            audit_fsyncs += 1
            if audit_fsyncs in {2, 3}:
                raise OSError("injected audit durability failure")
        return real_fsync(fd)

    monkeypatch.setattr(operator_module.os, "fsync", fail_append_and_recovery_fsync)
    with pytest.raises(PublishRejected, match="audit_append_uncertain_requires_manual_review"):
        await publisher.execute(
            {**request, "action": "apply", "preview": preview["preview"]}, uid=0
        )

    assert runtime.path.read_bytes() == original
    audit = [json.loads(row) for row in publisher.audit_path.read_text().splitlines()]
    assert [row["outcome"] for row in audit] == ["requested"]
    assert preview["preview"] in publisher._pending_audit()
    reconciled = await publisher.execute(
        {"action": "reconcile", "release": REVISION, "preview": preview["preview"]},
        uid=0,
    )
    assert reconciled["status"] == "reconciled_not_applied"
    assert runtime.path.read_bytes() == original


@pytest.mark.asyncio
async def test_bad_runtime_readback_restores_exact_original_and_audits(operator):
    publisher, runtime, request, _ = operator
    original = runtime.path.read_bytes()
    preview = await publisher.execute(request, uid=0)
    runtime.bad_readback = True
    with pytest.raises(PublishRejected, match="runtime_or_disk_readback_mismatch"):
        await publisher.execute({**request, "action": "apply", "preview": preview["preview"]}, uid=0)
    assert runtime.path.read_bytes() == original and runtime.reloaded == 2
    audit = [json.loads(row) for row in publisher.audit_path.read_text().splitlines()]
    assert [row["outcome"] for row in audit] == ["requested", "rolled_back"]


@pytest.mark.asyncio
async def test_rejects_mismatched_existing_rates_and_scope(operator):
    publisher, runtime, request, initial = operator
    with pytest.raises(PublishRejected, match="invalid_request"):
        await publisher.execute({**request, "enabled": False}, uid=0)
    initial["costs_reference"]["image_models"]["banana_3_1k"] = 42
    runtime.path.write_text(json.dumps(initial), encoding="utf-8")
    with pytest.raises(PublishRejected, match="standard_rate_already_differs"):
        await publisher.execute(request, uid=0)
    assert not publisher.audit_path.exists()


def test_socket_directory_is_traversable_but_not_writable_by_operator(tmp_path):
    socket_dir = tmp_path / "operator-socket"
    socket_dir.mkdir(mode=0o700)
    _prepare_socket_directory(socket_dir)
    assert (socket_dir.stat().st_mode & 0o777) == 0o701

    unsafe = tmp_path / "unsafe-socket"
    unsafe.mkdir(mode=0o700)
    unsafe.chmod(0o722)
    with pytest.raises(PublishRejected, match="unsafe_socket_directory"):
        _prepare_socket_directory(unsafe)
    assert (unsafe.stat().st_mode & 0o777) == 0o722

    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "operator-link"
    link.symlink_to(target, target_is_directory=True)
    with pytest.raises(PublishRejected, match="unsafe_socket_directory"):
        _prepare_socket_directory(link)


@pytest.mark.asyncio
async def test_container_protocol_validates_real_kernel_peer_and_keeps_preview_read_only(operator, tmp_path):
    publisher, runtime, request, _ = operator
    sock = tmp_path / "sock"
    before = runtime.path.read_bytes()
    server = await asyncio.start_unix_server(lambda r, w: _serve(publisher, r, w), path=sock)
    sock.chmod(0o606)
    assert (sock.stat().st_mode & 0o777) == 0o606
    try:
        reader, writer = await asyncio.open_unix_connection(sock)
        try:
            writer.write(json.dumps(request).encode() + b"\n")
            await writer.drain()
            result = json.loads(await asyncio.wait_for(reader.readline(), timeout=2))
        finally:
            writer.close()
            await writer.wait_closed()
        if os.geteuid() == 0:
            assert result["status"] == "preview"
        else:
            assert result == {"status": "rejected", "code": "operator_peer_not_authorized"}
        assert runtime.path.read_bytes() == before and not publisher.audit_path.exists()
    finally:
        server.close()
        await server.wait_closed()

@pytest.mark.asyncio
@pytest.mark.parametrize("old_writer_rolls_back", [True, False])
async def test_operator_serializes_around_tariff_db_commit_or_rollback(operator, old_writer_rolls_back):
    publisher, runtime, request, _ = operator
    original = runtime.path.read_bytes()
    staged = json.loads(original)
    staged["untouched_other_writer"] = True
    async with publisher._lock:
        runtime.path.write_text(json.dumps(staged))
        preview_task = asyncio.create_task(publisher.execute(request, uid=0))
        await asyncio.sleep(0)
        assert not preview_task.done()
        if old_writer_rolls_back:
            runtime.path.write_bytes(original)
    preview = await preview_task
    await publisher.execute({**request, "action": "apply", "preview": preview["preview"]}, uid=0)
    assert ("untouched_other_writer" in json.loads(runtime.path.read_bytes())) is not old_writer_rolls_back


@pytest.mark.asyncio
@pytest.mark.parametrize("crash_after_swap", [True, False])
async def test_orphan_intent_is_reconciled_without_rewriting_prices(operator, monkeypatch, crash_after_swap):
    publisher, runtime, request, _ = operator
    original_replace = operator_module._replace_if_current

    def crash(path, before, after):
        if crash_after_swap:
            original_replace(path, before, after)
        raise SystemExit

    preview = await publisher.execute(request, uid=0)
    monkeypatch.setattr(operator_module, "_replace_if_current", crash)
    with pytest.raises(SystemExit):
        await publisher.execute({**request, "action": "apply", "preview": preview["preview"]}, uid=0)
    with pytest.raises(PublishRejected, match="unresolved_audit_intent"):
        await publisher.execute(request, uid=0)
    pending_bytes = runtime.path.read_bytes()
    result = await publisher.execute({"action":"reconcile", "release":REVISION, "preview":preview["preview"]}, uid=0)
    assert result["status"] == ("reconciled_applied" if crash_after_swap else "reconciled_not_applied")
    assert runtime.path.read_bytes() == pending_bytes


@pytest.mark.asyncio
async def test_orphan_audit_does_not_overwrite_other_writer(operator, monkeypatch):
    publisher, runtime, request, _ = operator
    original_replace = operator_module._replace_if_current

    def crash(path, before, after):
        original_replace(path, before, after)
        raise SystemExit

    preview = await publisher.execute(request, uid=0)
    monkeypatch.setattr(operator_module, "_replace_if_current", crash)
    with pytest.raises(SystemExit):
        await publisher.execute({**request, "action": "apply", "preview": preview["preview"]}, uid=0)
    changed = json.loads(runtime.path.read_bytes())
    changed["new_unrelated_tariff_setting"] = True
    runtime.path.write_text(json.dumps(changed))
    bytes_from_other_writer = runtime.path.read_bytes()
    with pytest.raises(PublishRejected, match="audit_intent_unresolved_state"):
        await publisher.execute({"action":"reconcile", "release":REVISION, "preview":preview["preview"]}, uid=0)
    assert runtime.path.read_bytes() == bytes_from_other_writer


def test_admission_checks_open_fd_mode_owner_recency_revision(tmp_path, monkeypatch):
    marker = tmp_path / "approval"
    marker.write_text(REVISION + "\n")
    marker.chmod(0o444)
    if os.geteuid() != 0:
        assert not operator_module._release_admitted(marker, REVISION)
    monkeypatch.setattr(operator_module, "_OPERATOR_UID", os.geteuid())
    assert operator_module._release_admitted(marker, REVISION)
    assert not operator_module._release_admitted(marker, "b" * 40)
    link = tmp_path / "link"
    link.symlink_to(marker)
    assert not operator_module._release_admitted(link, REVISION)
    marker.chmod(0o644)
    assert not operator_module._release_admitted(marker, REVISION)
    marker.chmod(0o444)
    older = marker.stat().st_mtime - 200
    os.utime(marker, (older, older))
    assert not operator_module._release_admitted(marker, REVISION)


@pytest.mark.asyncio
async def test_live_admission_rechecked_after_provider_wait(operator):
    publisher, runtime, request, _ = operator
    admitted = True

    async def provider():
        nonlocal admitted
        admitted = False
        return {"nano-banana-3"}

    publisher._is_admitted = lambda: admitted
    publisher.provider_models = provider
    original = runtime.path.read_bytes()
    with pytest.raises(PublishRejected, match="operator_target_not_admitted"):
        await publisher.execute(request, uid=0)
    assert runtime.path.read_bytes() == original and not publisher.audit_path.exists()


@pytest.mark.asyncio
async def test_listener_drains_provider_pending_request_and_blocks_later_apply(operator):
    publisher, runtime, request, _ = operator
    preview = await publisher.execute(request, uid=0)
    original = runtime.path.read_bytes()
    entered_provider = asyncio.Event()
    cancellation = asyncio.Event()

    async def provider():
        entered_provider.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancellation.set()

    publisher.provider_models = provider
    listener = operator_module.OperatorListener(publisher)
    task = asyncio.create_task(publisher.execute({**request,"action":"apply","preview":preview["preview"]}, uid=0))
    listener.tasks.add(task)
    await entered_provider.wait()
    await listener.close()
    assert cancellation.is_set()
    with pytest.raises(PublishRejected, match="publisher_draining"):
        await publisher.execute(request, uid=0)
    assert runtime.path.read_bytes() == original and not publisher.audit_path.exists()
