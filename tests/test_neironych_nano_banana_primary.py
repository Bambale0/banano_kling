from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from bot.services.neironych_nano_banana_admin_service import NanoLabError
from bot.services.neironych_nano_banana_provider import (
    NeironychNanoBananaProvider,
    native_task_id,
    trusted_native_result_url,
)


@pytest.mark.asyncio
async def test_native_model_and_intent_persisted_before_paid_post():
    provider = NeironychNanoBananaProvider()
    provider.api = AsyncMock()
    provider.api.enabled = True
    provider.api.available_models.return_value = {"nano-banana-2.1"}
    from bot.services.neironych_nano_banana_admin_service import NeironychNanoBananaAdminService

    provider.api.build_payload = NeironychNanoBananaAdminService.build_payload
    intent = AsyncMock()

    async def paid(path, body, request_id, **kwargs):
        intent.assert_awaited_once_with(native_task_id("local123"))
        assert path == "/v1/images/edits"
        assert body["model"] == "nano-banana-2.1"
        assert body["resolution"] == "4k"
        assert body["aspect_ratio"] == "9:16"
        assert body["images"] == [{"image_url": "https://cdn.example/ref.png"}]
        assert request_id == native_task_id("local123").split(":", 1)[1]

    provider.api.generate.side_effect = paid
    result = await provider.submit(
        "Prompt", "9:16", "4K", ["https://cdn.example/ref.png"],
        local_task_id="local123", before_submit=intent,
    )
    assert result["provider"] == "neironych"
    assert result["task_id"] == native_task_id("local123")
    assert result["provider_model"] == "nano-banana-2.1"


@pytest.mark.asyncio
async def test_ambiguous_paid_post_must_keep_original_id_and_never_fallback():
    provider = NeironychNanoBananaProvider()
    provider.api = AsyncMock()
    provider.api.enabled = True
    provider.api.available_models.return_value = {"nano-banana-2.1"}
    from bot.services.neironych_nano_banana_admin_service import NeironychNanoBananaAdminService

    provider.api.build_payload = NeironychNanoBananaAdminService.build_payload
    provider.api.generate.side_effect = NanoLabError("timeout")
    result = await provider.submit("Test", "1:1", "1K", [], local_task_id="local")
    assert result["task_id"] == native_task_id("local")
    provider.api.generate.assert_awaited_once()


@pytest.mark.asyncio
async def test_missing_model_is_safe_before_submit_fallback():
    provider = NeironychNanoBananaProvider()
    provider.api = AsyncMock()
    provider.api.enabled = True
    provider.api.available_models.return_value = set()
    from bot.services.neironych_nano_banana_admin_service import NeironychNanoBananaAdminService

    provider.api.build_payload = NeironychNanoBananaAdminService.build_payload
    intent = AsyncMock()
    assert await provider.submit(
        "Test", "1:1", "1K", [], local_task_id="local", before_submit=intent
    ) is None
    intent.assert_not_awaited()
    provider.api.generate.assert_not_awaited()


@pytest.mark.asyncio
async def test_native_status_must_match_client_id_and_model():
    provider = NeironychNanoBananaProvider()
    provider.api = AsyncMock()
    task = native_task_id("task")
    key = task.split(":", 1)[1]
    provider.api.status.return_value = {
        "client_request_id": key, "model_slug": "nano-banana-pro", "status": "completed",
    }
    assert await provider.get_task_status(task) is None
    provider.api.status.return_value = {
        "client_request_id": key, "model_slug": "nano-banana-2.1", "status": "completed",
    }
    assert (await provider.get_task_status(task))["status"] == "completed"


def test_signed_result_url_trust_is_exact_origin_and_path(monkeypatch):
    monkeypatch.setenv("NEIRONYCH_API_BASE_URL", "https://api.example")
    assert trusted_native_result_url("https://api.example/api/v1/media/results/id/123/" + "a" * 64)
    assert not trusted_native_result_url("https://api.example.evil.org/api/v1/media/results/id/123/" + "a" * 64)
    assert not trusted_native_result_url("https://api.example/admin")
    assert not trusted_native_result_url("https://api.example/api/v1/media/results/id/123/" + "a" * 64 + "?x=1")
