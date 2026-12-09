"""Contract tests for the separate Nano Banana 3 native provider."""
from unittest.mock import AsyncMock

import pytest

from bot.services.neironych_nano_banana_admin_service import NanoLabError
from bot.services.neironych_nano_banana_provider import (
    NeironychNanoBanana3Provider,
    NeironychNanoBananaProvider,
    native_task_id,
)


def test_model_contract():
    provider = NeironychNanoBanana3Provider()
    for quality in ("1K", "2K", "4K"):
        for ratio in provider.api.COMMON_RATIOS + provider.api.EXTRA_RATIOS:
            path, body = provider.api.build_payload(
                model="nano-banana-3", prompt="Test", ratio=ratio,
                resolution=quality, references=[],
            )
            assert path == "/v1/images/generations"
            assert body == {
                "model": "nano-banana-3", "prompt": "Test", "aspect_ratio": ratio,
                "resolution": quality.lower(), "n": 1, "response_format": "b64_json",
            }
    refs = [f"https://cdn.example/ref-{i}.png" for i in range(14)]
    path, body = provider.api.build_payload(
        model="nano-banana-3", prompt="Edit", ratio="1:8", resolution="4K", references=refs,
    )
    assert path == "/v1/images/edits"
    assert body["images"] == [{"image_url": ref} for ref in refs]
    with pytest.raises(ValueError):
        provider.api.build_payload(
            model="nano-banana-3", prompt="Edit", ratio="1:8", resolution="4K",
            references=refs + ["https://cdn.example/extra.png"],
        )
    with pytest.raises(ValueError):
        provider.api.build_payload(
            model="nano-banana-2.1", prompt="Edit", ratio="1:1", resolution="1K", references=[],
        )


@pytest.mark.asyncio
async def test_separate_native_id_and_durable_intent_before_post():
    provider = NeironychNanoBanana3Provider()
    build = provider.api.build_payload
    provider.api = AsyncMock()
    provider.api.enabled = True
    provider.api.build_payload = build
    provider.api.available_models.return_value = {"nano-banana-3"}
    intent = AsyncMock()
    task = provider.task_id("same-local-id")
    assert task.startswith("nb3:")
    assert task != native_task_id("same-local-id")
    assert NeironychNanoBananaProvider.client_id(task) is None

    async def paid(path, body, request_id, **kwargs):
        intent.assert_awaited_once_with(task)
        assert path == "/v1/images/edits"
        assert body["model"] == "nano-banana-3"
        assert request_id == task.split(":", 1)[1]
        raise NanoLabError("timeout")

    provider.api.generate.side_effect = paid
    result = await provider.submit(
        "Edit", "9:16", "4K", ["https://cdn.example/ref.png"],
        local_task_id="same-local-id", before_submit=intent,
    )
    assert result["task_id"] == task
    assert result["provider_model"] == "nano-banana-3"
    provider.api.generate.assert_awaited_once()


@pytest.mark.asyncio
async def test_missing_model_fails_closed_before_paid_post():
    provider = NeironychNanoBanana3Provider()
    build = provider.api.build_payload
    provider.api = AsyncMock()
    provider.api.enabled = True
    provider.api.build_payload = build
    provider.api.available_models.return_value = {"nano-banana-2.1"}
    intent = AsyncMock()
    result = await provider.submit(
        "Test", "1:1", "1K", [], local_task_id="local", before_submit=intent,
    )
    assert result["error"] == "provider_unavailable"
    assert result["retryable"] is False
    intent.assert_not_awaited()
    provider.api.generate.assert_not_awaited()


@pytest.mark.asyncio
async def test_status_rejects_other_model_and_accepts_bound_result(monkeypatch):
    monkeypatch.setenv("NEIRONYCH_API_BASE_URL", "https://api.example")
    provider = NeironychNanoBanana3Provider()
    provider.api = AsyncMock()
    task = provider.task_id("local")
    key = provider.client_id(task)
    url = "https://api.example/api/v1/media/results/gen_123/123/" + "a" * 64
    provider.api.status.return_value = {
        "client_request_id": key, "model_slug": "nano-banana-2.1",
        "status": "completed", "id": "gen_123", "result_url": url,
    }
    assert await provider.get_task_status(task) is None
    provider.api.status.return_value["model_slug"] = "nano-banana-3"
    assert await provider.get_task_status(task) == {"status": "completed", "result_url": url}
    assert await provider.get_task_status(native_task_id("local")) is None


@pytest.mark.asyncio
async def test_missing_durable_intent_cannot_submit():
    provider = NeironychNanoBanana3Provider()
    provider.api = AsyncMock()
    result = await provider.submit("Test", "1:1", "1K", [], local_task_id="local")
    assert result["error"] == "missing_submission_intent"
    provider.api.generate.assert_not_awaited()
