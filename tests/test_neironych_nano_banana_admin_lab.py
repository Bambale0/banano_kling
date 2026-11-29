from __future__ import annotations

import base64
import io
import uuid
from unittest.mock import AsyncMock

import pytest
from bot.services.neironych_nano_banana_admin_service import (
    NanoLabError,
    NeironychNanoBananaAdminService,
)
from PIL import Image


@pytest.mark.parametrize("model", ["nano-banana-2.1", "nano-banana-pro"])
def test_native_text_and_edit_contract(model):
    service = NeironychNanoBananaAdminService
    path, body = service.build_payload(
        model=model, prompt="A red cup", ratio="21:9", resolution="4K", references=[]
    )
    assert path == "/v1/images/generations"
    assert body == {
        "model": model, "prompt": "A red cup", "aspect_ratio": "21:9",
        "resolution": "4k", "n": 1, "response_format": "b64_json",
    }
    refs = [f"https://cdn.example/ref{i}.png" for i in range(14)]
    path, body = service.build_payload(
        model=model, prompt="Edit", ratio="1:1", resolution="2K", references=refs
    )
    assert path == "/v1/images/edits"
    assert body["images"] == [{"image_url": ref} for ref in refs]
    assert "size" not in body and "input" not in body


@pytest.mark.parametrize("changes", [
    {"model": "nano-banana-2"},
    {"prompt": " "},
    {"resolution": "8K"},
    {"ratio": "1:8"},
    {"references": ["http://cdn.example/a.png"]},
    {"references": ["https://user:pass@cdn.example/a.png"]},
    {"references": [f"https://cdn.example/{i}.png" for i in range(15)]},
])
def test_invalid_contract_rejected_before_provider(changes):
    fields = {"model": "nano-banana-pro", "prompt": "Test", "ratio": "1:1",
              "resolution": "1K", "references": []}
    fields.update(changes)
    with pytest.raises(ValueError):
        NeironychNanoBananaAdminService.build_payload(**fields)


def test_21_only_extreme_ratios():
    for ratio in ("1:4", "4:1", "1:8", "8:1"):
        _, body = NeironychNanoBananaAdminService.build_payload(
            model="nano-banana-2.1", prompt="Test", ratio=ratio,
            resolution="1K", references=[]
        )
        assert body["aspect_ratio"] == ratio


@pytest.mark.asyncio
async def test_exact_native_path_idempotent_recovery_and_original():
    service = NeironychNanoBananaAdminService(api_key="test-key")
    buf = io.BytesIO()
    Image.new("RGB", (16, 16)).save(buf, "PNG")
    original = buf.getvalue()
    service._json = AsyncMock(side_effect=[
        ({"data": [{"id": "nano-banana-2.1"}]}, ""),
        ({"data": [{"b64_json": base64.b64encode(original).decode()}]}, "provider-id"),
        ({"data": [{"b64_json": base64.b64encode(original).decode()}]}, "provider-id"),
    ])
    path, body = service.build_payload(
        model="nano-banana-2.1", prompt="Test", ratio="1:1",
        resolution="1K", references=[]
    )
    request_id = str(uuid.uuid4())
    first = await service.generate(path, body, request_id)
    second = await service.generate(path, body, request_id, recovery=True)
    assert first == second
    assert first.data == original and first.extension == "png"
    assert service._json.await_args_list[1] == service._json.await_args_list[2]
    args = service._json.await_args_list[1]
    assert args.args == ("POST", "/v1/images/generations")
    assert args.kwargs["headers"] == {
        "Idempotency-Key": request_id, "X-Client-Request-Id": request_id
    }
    assert args.kwargs["body"] == body


@pytest.mark.asyncio
async def test_catalog_absent_no_paid_post():
    service = NeironychNanoBananaAdminService(api_key="test-key")
    service._json = AsyncMock(return_value=({"data": []}, ""))
    path, body = service.build_payload(
        model="nano-banana-pro", prompt="Test", ratio="1:1",
        resolution="1K", references=[]
    )
    with pytest.raises(NanoLabError) as exc:
        await service.generate(path, body, str(uuid.uuid4()))
    assert exc.value.definitive
    assert service._json.await_count == 1


@pytest.mark.asyncio
async def test_status_uses_client_id_not_new_generation():
    service = NeironychNanoBananaAdminService(api_key="test-key")
    service._json = AsyncMock(return_value=({"status": "completed"}, ""))
    request_id = str(uuid.uuid4())
    assert (await service.status(request_id))["status"] == "completed"
    service._json.assert_awaited_once_with(
        "GET", f"/api/v1/generations/by-client-request-id/{request_id}"
    )


@pytest.mark.asyncio
async def test_malformed_success_cannot_trigger_new_charge():
    service = NeironychNanoBananaAdminService(api_key="test-key")
    service._json = AsyncMock(return_value=({"data": [{"b64_json": "garbage"}]}, "id"))
    path, body = service.build_payload(
        model="nano-banana-pro", prompt="Test", ratio="1:1",
        resolution="1K", references=[]
    )
    with pytest.raises(NanoLabError) as exc:
        await service.generate(path, body, str(uuid.uuid4()), recovery=True)
    assert not exc.value.definitive
    assert service._json.await_count == 1


def test_both_menu_buttons_and_model_selection():
    from bot.handlers.admin_neironych_nano_lab import _dashboard

    from bot.handlers.admin_test_lab import get_admin_test_lab_keyboard

    callbacks = [
        button.callback_data
        for row in get_admin_test_lab_keyboard().inline_keyboard for button in row
    ]
    assert "admin_nano:model:nano-banana-2.1" in callbacks
    assert "admin_nano:model:nano-banana-pro" in callbacks
    data = {"model": "nano-banana-pro", "prompt": "test", "ratio": "1:1",
            "resolution": "4K", "references": [], "nonce": "abc", "job": {}}
    text, markup = _dashboard(data, False)
    assert "Nano Banana Pro · Нейроныч" in text
    assert any(b.callback_data == "admin_nano:generate:abc"
               for row in markup.inline_keyboard for b in row)


def test_job_freezes_payload_and_rejects_stale_or_ambiguous_launch():
    from bot.handlers.admin_neironych_nano_lab import _prepare_job

    data = {"model": "nano-banana-pro", "prompt": "test", "ratio": "1:1",
            "resolution": "4K", "references": ["https://cdn.example/a.png"],
            "nonce": "abc", "job": {}}
    job = _prepare_job(data, "abc")
    assert job["status"] == "running"
    assert job["body"]["model"] == "nano-banana-pro"
    assert data["nonce"] != "abc"
    data["references"].clear()
    assert job["body"]["images"] == [{"image_url": "https://cdn.example/a.png"}]
    with pytest.raises(ValueError):
        _prepare_job(data, data["nonce"])
    job["status"] = "unknown"
    with pytest.raises(ValueError):
        _prepare_job(data, data["nonce"])
    job["status"] = "ready"
    with pytest.raises(ValueError):
        _prepare_job(data, data["nonce"])
    job["status"] = "delivered"
    with pytest.raises(ValueError):
        _prepare_job(data, "abc")


@pytest.mark.asyncio
async def test_non_admin_callback_and_message_never_load_or_submit(monkeypatch):
    from types import SimpleNamespace

    from bot.handlers import admin_neironych_nano_lab as lab

    monkeypatch.setattr(lab.config, "ADMIN_IDS_STR", "111")
    load = AsyncMock()
    monkeypatch.setattr(lab, "_load", load)
    callback = SimpleNamespace(
        from_user=SimpleNamespace(id=222),
        message=SimpleNamespace(chat=SimpleNamespace(type="private")),
        answer=AsyncMock(), data="admin_nano:generate:anything",
    )
    state = AsyncMock()
    await lab.handle_callback(callback, state)
    callback.answer.assert_awaited_once()
    await lab.receive_message(SimpleNamespace(from_user=callback.from_user,
                                            chat=callback.message.chat), state)
    state.clear.assert_awaited_once()
    load.assert_not_awaited()


@pytest.mark.asyncio
async def test_recover_delivered_uses_telegram_file_id_without_provider(monkeypatch):
    from bot.handlers import admin_neironych_nano_lab as lab

    monkeypatch.setattr(lab.config, "ADMIN_IDS_STR", "111")
    generate = AsyncMock()
    monkeypatch.setattr(lab.service, "generate", generate)
    bot = AsyncMock()
    job = {"id": str(uuid.uuid4()), "body": {"model": "nano-banana-pro"},
           "status": "delivered", "telegram_file_id": "file-id"}
    await lab._run(bot, 111, job, recovery=True)
    generate.assert_not_awaited()
    assert bot.send_document.await_args.args[:2] == (111, "file-id")


@pytest.mark.asyncio
async def test_recovery_http_failure_does_not_unlock_ambiguous_job(monkeypatch):
    from bot.handlers import admin_neironych_nano_lab as lab

    monkeypatch.setattr(lab.config, "ADMIN_IDS_STR", "111")
    monkeypatch.setattr(lab.service, "generate", AsyncMock(
        side_effect=NanoLabError("HTTP 401", definitive=True, status=401)
    ))
    update = AsyncMock()
    monkeypatch.setattr(lab, "_update_job", update)
    job = {"id": str(uuid.uuid4()), "body": {"model": "nano-banana-pro"},
           "path": "/v1/images/generations", "status": "unknown"}
    await lab._run(AsyncMock(), 111, job, recovery=True)
    assert job["status"] == "unknown"
    update.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("provider_status, expected", [("completed", "failed"), ("running", "unknown")])
async def test_expired_replay_requires_terminal_confirmation(monkeypatch, provider_status, expected):
    from bot.handlers import admin_neironych_nano_lab as lab

    monkeypatch.setattr(lab.config, "ADMIN_IDS_STR", "111")
    monkeypatch.setattr(lab.service, "generate", AsyncMock(
        side_effect=NanoLabError("HTTP 410", status=410)
    ))
    monkeypatch.setattr(lab.service, "status", AsyncMock(return_value={"status": provider_status}))
    monkeypatch.setattr(lab, "_update_job", AsyncMock())
    job = {"id": str(uuid.uuid4()), "body": {"model": "nano-banana-pro"},
           "path": "/v1/images/generations", "status": "unknown"}
    await lab._run(AsyncMock(), 111, job, recovery=True)
    assert job["status"] == expected


@pytest.mark.parametrize("configured, expected", [
    ("", 120.0), ("   ", 120.0), ("bad", 120.0), ("nan", 120.0),
    ("inf", 120.0), ("5", 15.0), ("180", 180.0),
])
def test_optional_timeout_does_not_prevent_bot_startup(monkeypatch, configured, expected):
    monkeypatch.setenv("NEIRONYCH_HTTP_TIMEOUT_SECONDS", configured)
    assert NeironychNanoBananaAdminService(api_key="").timeout == expected
