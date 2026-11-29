from __future__ import annotations

import base64
import io
import uuid
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from bot.services.neironych_nano_banana_admin_service import (
    NeironychNanoBananaAdminService,
    NanoLabError,
)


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
    fields = dict(model="nano-banana-pro", prompt="Test", ratio="1:1",
                  resolution="1K", references=[])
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
