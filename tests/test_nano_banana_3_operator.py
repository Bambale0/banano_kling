from __future__ import annotations

import asyncio
import json
import os

import pytest

from bot.services.nano_banana_3_operator import (
    Nano3OperatorPublisher,
    PublishRejected,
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
        rates = raw["creator_tariff"]["image_models"]["banana_3"]["quality_costs"]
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
    )
    request = {"action": "preview", "release": REVISION, "standard": STANDARD, "creator": CREATOR, "enabled": True}
    return publisher, runtime, request, initial


@pytest.mark.asyncio
async def test_scoped_persist_reload_audit_and_idempotent_readback(operator):
    publisher, runtime, request, initial = operator
    before_bytes = runtime.path.read_bytes()
    before = await publisher.execute(request, uid=os.geteuid())
    assert before["status"] == "preview"
    assert runtime.path.read_bytes() == before_bytes
    assert not publisher.audit_path.exists()
    assert runtime.reloaded == 0

    applied = await publisher.execute({**request, "action": "apply", "preview": before["preview"]}, uid=os.geteuid())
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
    assert {row["principal"] for row in audit} == {"production-container-operator"}
    now = await publisher.execute(request, uid=os.geteuid())
    again = await publisher.execute({**request, "action": "apply", "preview": now["preview"]}, uid=os.geteuid())
    assert again["status"] == "already_applied" and runtime.reloaded == 1


@pytest.mark.asyncio
async def test_denies_unauthorized_wrong_release_changed_config_or_unavailable_provider(operator):
    publisher, runtime, request, initial = operator
    with pytest.raises(PublishRejected, match="operator_peer_not_authorized"):
        await publisher.execute(request, uid=os.geteuid() + 1)
    with pytest.raises(PublishRejected, match="release_mismatch"):
        await publisher.execute({**request, "release": "b" * 40}, uid=os.geteuid())
    runtime.available = False
    with pytest.raises(PublishRejected, match="provider_model_unavailable"):
        await publisher.execute(request, uid=os.geteuid())
    runtime.available = True
    preview = await publisher.execute(request, uid=os.geteuid())
    changed = {**initial, "unrelated": ["new value"]}
    runtime.path.write_text(json.dumps(changed), encoding="utf-8")
    with pytest.raises(PublishRejected, match="preview_stale"):
        await publisher.execute({**request, "action": "apply", "preview": preview["preview"]}, uid=os.geteuid())
    assert json.loads(runtime.path.read_bytes()) == changed
    assert not publisher.audit_path.exists()


@pytest.mark.asyncio
async def test_bad_runtime_readback_restores_exact_original_and_audits(operator):
    publisher, runtime, request, _ = operator
    original = runtime.path.read_bytes()
    preview = await publisher.execute(request, uid=os.geteuid())
    runtime.bad_readback = True
    with pytest.raises(PublishRejected, match="runtime_or_disk_readback_mismatch"):
        await publisher.execute({**request, "action": "apply", "preview": preview["preview"]}, uid=os.geteuid())
    assert runtime.path.read_bytes() == original and runtime.reloaded == 2
    audit = [json.loads(row) for row in publisher.audit_path.read_text().splitlines()]
    assert [row["outcome"] for row in audit] == ["requested", "rolled_back"]


@pytest.mark.asyncio
async def test_rejects_mismatched_existing_rates_and_scope(operator):
    publisher, runtime, request, initial = operator
    with pytest.raises(PublishRejected, match="invalid_request"):
        await publisher.execute({**request, "enabled": False}, uid=os.geteuid())
    initial["costs_reference"]["image_models"]["banana_3_1k"] = 42
    runtime.path.write_text(json.dumps(initial), encoding="utf-8")
    with pytest.raises(PublishRejected, match="standard_rate_already_differs"):
        await publisher.execute(request, uid=os.geteuid())
    assert not publisher.audit_path.exists()


@pytest.mark.asyncio
async def test_container_protocol_validates_real_kernel_peer_and_keeps_preview_read_only(operator, tmp_path):
    publisher, runtime, request, _ = operator
    sock = tmp_path / "sock"
    before = runtime.path.read_bytes()
    server = await asyncio.start_unix_server(lambda r, w: _serve(publisher, r, w), path=sock)
    sock.chmod(0o600)
    try:
        reader, writer = await asyncio.open_unix_connection(sock)
        try:
            writer.write(json.dumps(request).encode() + b"\n")
            await writer.drain()
            result = json.loads(await asyncio.wait_for(reader.readline(), timeout=2))
        finally:
            writer.close()
            await writer.wait_closed()
        assert result["status"] == "preview"
        assert runtime.path.read_bytes() == before and not publisher.audit_path.exists()
    finally:
        server.close()
        await server.wait_closed()
