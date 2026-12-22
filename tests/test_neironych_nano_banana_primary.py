from __future__ import annotations

import sqlite3
from unittest.mock import AsyncMock, Mock

import psycopg
import pytest

from bot.services.nano_banana_2_service import NanoBanana2Service
from bot.services.neironych_nano_banana_admin_service import (
    NanoLabError,
    NeironychNanoBananaAdminService,
)
from bot.services.neironych_nano_banana_provider import (
    NeironychNanoBanana3Provider,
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
    provider.api.build_payload = NeironychNanoBananaAdminService.build_payload
    intent = AsyncMock()
    assert await provider.submit(
        "Test", "1:1", "1K", [], local_task_id="local", before_submit=intent
    ) is None
    intent.assert_not_awaited()
    provider.api.generate.assert_not_awaited()


@pytest.mark.asyncio
async def test_native_status_must_match_client_id_and_model(monkeypatch):
    monkeypatch.setenv("NEIRONYCH_API_BASE_URL", "https://api.example")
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
    assert (await provider.get_task_status(task))["status"] == "pending"
    url = "https://api.example/api/v1/media/results/gen_123/123/" + "a" * 64
    provider.api.status.return_value.update(id="gen_123", result_url=url)
    assert await provider.get_task_status(task) == {"status": "completed", "result_url": url}
    provider.api.status.return_value["id"] = "other"
    assert (await provider.get_task_status(task))["status"] == "pending"


def test_signed_result_url_trust_is_exact_origin_and_path(monkeypatch):
    monkeypatch.setenv("NEIRONYCH_API_BASE_URL", "https://api.example")
    assert trusted_native_result_url("https://api.example/api/v1/media/results/id/123/" + "a" * 64)
    assert not trusted_native_result_url("https://api.example.evil.org/api/v1/media/results/id/123/" + "a" * 64)
    assert not trusted_native_result_url("https://api.example/admin")
    assert not trusted_native_result_url("https://api.example/api/v1/media/results/id/123/" + "a" * 64 + "?x=1")


@pytest.mark.asyncio
@pytest.mark.parametrize("native_result", [
    {"task_id": "native", "provider": "neironych", "provider_model": "nano-banana-2.1"},
    {"error": "provider_rejected", "retryable": False},
    None,
])
async def test_service_uses_kie_only_if_native_never_submitted(native_result):
    legacy = Mock()
    legacy.generate_image = AsyncMock()
    service = NanoBanana2Service(legacy)
    service.neironych_provider = Mock(configured=True)
    service.neironych_provider.submit = AsyncMock(return_value=native_result)
    service.neironych_primary_enabled = True
    service.create_task = AsyncMock(return_value="kie-task")
    result = await service.generate_image(
        "Prompt", "1:1", "2K", [], local_task_id="task1"
    )
    service.neironych_provider.submit.assert_awaited_once()
    legacy.generate_image.assert_not_awaited()
    if native_result is None:
        service.create_task.assert_awaited_once()
        assert result["provider"] == "kie"
    else:
        service.create_task.assert_not_awaited()
        assert result == native_result


@pytest.mark.asyncio
async def test_lite_and_legacy_polling_unchanged():
    legacy = Mock()
    legacy.get_task_status = AsyncMock(return_value={"status": "running"})
    service = NanoBanana2Service(legacy)
    service.neironych_provider = Mock(configured=True)
    service.neironych_provider.submit = AsyncMock()
    service.neironych_provider.get_task_status = AsyncMock(return_value={"status": "pending"})
    service.neironych_primary_enabled = True
    service.create_task = AsyncMock(return_value="lite-task")
    result = await service.generate_image("Prompt", model="nano-banana-2-lite", local_task_id="task")
    assert result["provider"] == "kie_market"
    service.neironych_provider.submit.assert_not_awaited()
    assert await service.get_task_status("legacy-id") == {"status": "running"}
    legacy.get_task_status.assert_awaited_once_with("legacy-id")
    service.neironych_primary_enabled = False
    task_id = native_task_id("old-native-task")
    assert await service.get_task_status(task_id) == {"status": "pending"}
    service.neironych_provider.get_task_status.assert_awaited_once_with(task_id)


@pytest.mark.asyncio
async def test_native_web_poll_uses_original_id(monkeypatch):
    from bot import web_generation
    from bot.services.nano_banana_2_service import nano_banana_2_service

    task_id = native_task_id("web_123")
    status = AsyncMock(return_value={"status": "completed", "result_url": "https://example.test/image"})
    monkeypatch.setattr(nano_banana_2_service, "get_task_status", status)
    assert await web_generation._provider_check("web_123", task_id, "banana_2") == (
        "completed", "https://example.test/image",
    )
    status.assert_awaited_once_with(task_id)


@pytest.mark.asyncio
async def test_web_submitting_lease_recovery_does_not_resubmit_or_release(monkeypatch):
    import time

    from bot import web_generation

    update = AsyncMock()
    submit = AsyncMock()
    release = AsyncMock()
    monkeypatch.setattr(web_generation, "_task_update", update)
    monkeypatch.setattr(web_generation, "_submit_to_provider", submit)
    monkeypatch.setattr(web_generation, "_release_failed", release)
    row = ["web_123", 123, "image", "banana_2", "pending", "submitting",
           native_task_id("web_123"), "{}", 1, "reservation", int(time.time()) + 600]
    await web_generation._process_task(row, claimed_from="submitting")
    assert update.await_args.args == ("web_123", "provider")
    submit.assert_not_awaited()
    release.assert_not_awaited()


@pytest.mark.asyncio
async def test_native_preserves_order_of_all_fourteen_references():
    provider = NeironychNanoBananaProvider()
    provider.api = AsyncMock()
    provider.api.enabled = True
    provider.api.available_models.return_value = {"nano-banana-2.1"}
    provider.api.build_payload = NeironychNanoBananaAdminService.build_payload
    refs = [f"https://cdn.example/ref-{i}.png" for i in range(14)]
    result = await provider.submit("Test", "9:16", "2K", refs, local_task_id="fourteen")
    assert result["provider_model"] == "nano-banana-2.1"
    body = provider.api.generate.await_args.args[1]
    assert body["images"] == [{"image_url": ref} for ref in refs]


@pytest.mark.asyncio
async def test_native_preflight_miss_never_truncates_more_than_eight_references():
    service = NanoBanana2Service(Mock())
    service.neironych_provider = Mock(configured=True)
    service.neironych_provider.submit = AsyncMock(return_value=None)
    service.neironych_primary_enabled = True
    service.create_task = AsyncMock(return_value="legacy")
    result = await service.generate_image("Test", "1:1", "2K",
        [f"https://cdn.example/{i}.png" for i in range(14)], local_task_id="overflow")
    assert result["error"] == "reference_limit_exceeded"
    service.create_task.assert_not_awaited()


@pytest.mark.asyncio
async def test_classic_without_native_intent_uses_legacy_route():
    legacy = Mock(spec=[])
    service = NanoBanana2Service(legacy)
    service.neironych_provider = Mock(configured=True)
    service.neironych_provider.submit = AsyncMock()
    service.neironych_primary_enabled = True
    service.create_task = AsyncMock(return_value="legacy")
    result = await service.generate_image("Test", "1:1", "2K", ["https://cdn.example/ref.png"])
    assert result["provider"] == "kie"
    service.neironych_provider.submit.assert_not_awaited()


def test_catalog_and_preparation_keep_classic_separate_from_native():
    from bot import miniapp
    from bot.creator_tariff import image_quality_rates
    from bot.handlers.generation import (
        _get_max_image_references,
        _prepare_banana_reference_images,
    )

    models = {model["id"]: model for model in miniapp.IMAGE_MODELS}
    assert models["banana_2"]["label"] == "Nano Banana 2.1"
    assert models["banana_2_classic"]["label"] == "Nano Banana 2"
    assert models["banana_2"]["max_references"] == _get_max_image_references("banana_2") == 14
    assert models["banana_2_classic"]["max_references"] == _get_max_image_references("banana_2_classic") == 8
    refs = [f"https://cdn.example/ref-{i}.png" for i in range(14)]
    assert _prepare_banana_reference_images("banana_2", refs) == refs
    assert image_quality_rates("banana_2") == image_quality_rates("banana_2_classic")


@pytest.mark.asyncio
@pytest.mark.parametrize("provider_class", [NeironychNanoBananaProvider, NeironychNanoBanana3Provider])
async def test_http_503_retries_only_original_request_after_confirmed_missing_receipt(provider_class):
    provider = provider_class()
    build = provider.api.build_payload
    provider.api = AsyncMock()
    provider.api.enabled = True
    provider.api.available_models.return_value = {provider.model}
    provider.api.build_payload = build
    provider.api.generate.side_effect = [NanoLabError("503", status=503), None]
    provider.api.status.side_effect = NanoLabError("not found", status=404, definitive=True)
    intent = AsyncMock()
    result = await provider.submit("Test", "9:16", "2K", ["https://cdn.example/ref.png"],
                                   local_task_id="retry", before_submit=intent)
    key = provider.client_id(result["task_id"])
    assert provider.api.generate.await_count == 2
    assert provider.api.generate.await_args_list[0] == provider.api.generate.await_args_list[1]
    provider.api.status.assert_awaited_once_with(key)
    assert intent.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("lookup", ["receipt", "mismatch", "503", "timeout"])
async def test_http_503_never_reposts_without_confirmed_missing_receipt(lookup):
    provider = NeironychNanoBananaProvider()
    provider.api = AsyncMock()
    provider.api.enabled = True
    provider.api.available_models.return_value = {provider.model}
    provider.api.build_payload = NeironychNanoBananaAdminService.build_payload
    provider.api.generate.side_effect = NanoLabError("503", status=503)
    key = provider.client_id(provider.task_id("retry"))
    if lookup == "receipt":
        provider.api.status.return_value = {"client_request_id": key, "model_slug": provider.model, "status": "processing"}
    elif lookup == "mismatch":
        provider.api.status.return_value = {"client_request_id": "other", "model_slug": provider.model, "status": "processing"}
    else:
        provider.api.status.side_effect = NanoLabError(lookup, status=503 if lookup == "503" else 0)
    result = await provider.submit("Test", "1:1", "1K", [], local_task_id="retry", before_submit=AsyncMock())
    assert result["task_id"] == provider.task_id("retry")
    provider.api.status.assert_awaited_once_with(key)
    provider.api.generate.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("second_status", [402, 503])
async def test_http_503_retry_never_refunds_or_falls_back_on_second_error(second_status):
    provider = NeironychNanoBananaProvider()
    provider.api = AsyncMock()
    provider.api.enabled = True
    provider.api.available_models.return_value = {provider.model}
    provider.api.build_payload = NeironychNanoBananaAdminService.build_payload
    provider.api.generate.side_effect = [NanoLabError("503", status=503), NanoLabError("second", status=second_status, definitive=second_status == 402)]
    provider.api.status.side_effect = NanoLabError("not found", status=404, definitive=True)
    result = await provider.submit("Test", "1:1", "1K", [], local_task_id="retry", before_submit=AsyncMock())
    assert result["task_id"] == provider.task_id("retry")
    assert provider.api.generate.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("blocker", ["missing_intent", "retry_after", "fence_lost", "sqlite_failure", "postgres_failure", "timeout", "invalid_metadata"])
async def test_http_503_retry_defers_if_replay_cannot_be_authorized(blocker):
    provider = NeironychNanoBananaProvider()
    provider.api = AsyncMock()
    provider.api.enabled = True
    provider.api.available_models.return_value = {provider.model}
    provider.api.build_payload = NeironychNanoBananaAdminService.build_payload
    provider.api.generate.side_effect = NanoLabError("503", status=503, retry_after="30" if blocker == "retry_after" else "")
    provider.api.status.side_effect = NanoLabError("not found", status=404, definitive=True)
    intent = None if blocker == "missing_intent" else AsyncMock()
    fence_errors = {
        "fence_lost": RuntimeError("intent missing"),
        "sqlite_failure": sqlite3.OperationalError("database unavailable"),
        "postgres_failure": psycopg.OperationalError("commit failed"),
        "timeout": TimeoutError("storage unavailable"),
        "invalid_metadata": ValueError("metadata invalid"),
    }
    if blocker in fence_errors:
        intent.side_effect = [None, fence_errors[blocker]]
    result = await provider.submit("Test", "1:1", "1K", [], local_task_id="retry", before_submit=intent)
    assert result["task_id"] == provider.task_id("retry")
    provider.api.generate.assert_awaited_once()
    if blocker in fence_errors:
        provider.api.status.assert_awaited_once()
    else:
        provider.api.status.assert_not_awaited()
