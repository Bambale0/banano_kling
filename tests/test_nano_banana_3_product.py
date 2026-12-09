"""Public product contract for independent pricing and rollout."""
from unittest.mock import AsyncMock

import pytest

from bot.services import nano_banana_3_settings as settings


def test_new_model_prices_are_independent_and_unconfigured_is_closed(monkeypatch):
    cfg = {"costs_reference": {"image_models": {"banana_2": 1.5}}}
    monkeypatch.setattr(settings.preset_manager, "get_price_config", lambda: cfg)
    assert not settings.public_enabled()
    with pytest.raises(ValueError):
        settings.quality_prices()
    cfg["costs_reference"]["image_models"].update({
        "banana_3_1k": 3, "banana_3_2k": 4, "banana_3_4k": 5,
    })
    cfg["nano_banana_3"] = {"enabled": True}
    assert settings.quality_prices() == {"1K": 3, "2K": 4, "4K": 5}
    monkeypatch.setattr(settings, "provider_configured", lambda: True)
    assert settings.public_enabled()
    cfg["costs_reference"]["image_models"]["banana_3_2k"] = float("nan")
    assert not settings.public_enabled()


def test_creator_and_standard_rates(monkeypatch):
    from bot import creator_tariff

    monkeypatch.setattr(settings, "quality_prices", lambda: {"1K": 3, "2K": 4, "4K": 5})
    monkeypatch.setattr(creator_tariff, "creator_tariff_status", lambda: {
        "enabled": True, "configured": True,
        "image_models": {"banana_3": {"quality_costs": {"4K": 2}}},
    })
    assert creator_tariff.resolve_image_unit_cost("banana_3", "4K") == 5
    assert creator_tariff.resolve_image_unit_cost("banana_3", "4K", tariff="creator") == 2
    assert creator_tariff.resolve_image_unit_cost("banana_3", "2K", tariff="creator") == 4
    with pytest.raises(ValueError):
        creator_tariff.resolve_image_unit_cost("banana_3", "8K")


@pytest.mark.asyncio
async def test_web_status_does_not_fall_through_to_other_provider(monkeypatch):
    from bot import web_generation
    from bot.services.neironych_nano_banana_provider import nano_banana_3_provider

    task_id = nano_banana_3_provider.task_id("web-test")
    status = AsyncMock(return_value={"status": "completed", "result_url": "https://example.test/1"})
    monkeypatch.setattr(nano_banana_3_provider, "get_task_status", status)
    assert await web_generation._provider_check("web-test", task_id, "banana_3") == (
        "completed", "https://example.test/1",
    )
    status.assert_awaited_once_with(task_id)


@pytest.mark.asyncio
async def test_web_recovery_uses_existing_native_id(monkeypatch):
    import time

    from bot import web_generation
    from bot.services.neironych_nano_banana_provider import nano_banana_3_provider

    update = AsyncMock()
    submit = AsyncMock()
    release = AsyncMock()
    monkeypatch.setattr(web_generation, "_task_update", update)
    monkeypatch.setattr(web_generation, "_submit_to_provider", submit)
    monkeypatch.setattr(web_generation, "_release_failed", release)
    row = ["web_test", 123, "image", "banana_3", "pending", "submitting",
           nano_banana_3_provider.task_id("web_test"), "{}", 1, "reservation",
           int(time.time()) + 600]
    await web_generation._process_task(row, claimed_from="submitting")
    assert update.await_args.args == ("web_test", "provider")
    submit.assert_not_awaited()
    release.assert_not_awaited()


def test_model_hidden_in_user_catalog_without_removing_execution_metadata(monkeypatch):
    from bot import miniapp, web_generation
    from bot.keyboards import get_image_model_selection_keyboard

    monkeypatch.setattr(settings, "public_enabled", lambda: True)
    monkeypatch.setattr(settings, "quality_prices", lambda: {"1K": 3, "2K": 4, "4K": 5})
    assert settings.public_enabled()
    assert not settings.image_ui_enabled()
    assert all(row["id"] != "banana_3" for row in miniapp.available_image_models())
    assert all(row["id"] != "banana_3" for row in web_generation._models())
    kind, meta = web_generation._model_meta("banana_3")
    assert kind == "image"
    assert len(meta["ratios"]) == 14
    assert meta["max_references"] == 14
    assert meta["quality_costs"] == {"1K": 3, "2K": 4, "4K": 5}
    keyboard = get_image_model_selection_keyboard()
    assert all(btn.callback_data != "model_banana_3" for row in keyboard.inline_keyboard for btn in row)
    assert any(btn.callback_data == "model_banana_2" for row in keyboard.inline_keyboard for btn in row)


@pytest.mark.asyncio
async def test_hidden_admin_price_controls_and_stale_callbacks_preserve_rates(monkeypatch):
    from types import SimpleNamespace

    from bot.handlers import admin, banana_resolution_pricing_compat, creator_tariff_admin

    monkeypatch.setattr(admin, "is_admin", lambda actor: True)
    monkeypatch.setattr(banana_resolution_pricing_compat, "_admin_module", admin)
    monkeypatch.setattr(admin, "_read_price_config", lambda: pytest.fail("hidden toggle read config"))
    for markup in (
        admin._admin_image_prices_keyboard(),
        banana_resolution_pricing_compat._patched_image_prices_keyboard(),
    ):
        callbacks = {btn.callback_data for row in markup.inline_keyboard for btn in row}
        assert "admin_nb3_toggle" not in callbacks
        assert not any(value.startswith("admin_price_image_banana_3_") for value in callbacks)
    assert creator_tariff_admin._editable_qualities({
        "required_qualities": {},
        "image_qualities": {"banana_3": ["1K"], "banana_2": ["1K"]},
    })["banana_2"] == ["1K"]
    assert "banana_3" not in creator_tariff_admin._editable_qualities({
        "required_qualities": {}, "image_qualities": {"banana_3": ["1K"]},
    })
    response = AsyncMock()
    callback = SimpleNamespace(
        from_user=SimpleNamespace(id=1), data="admin_price_image_banana_3_4k", answer=response,
    )
    state = AsyncMock()
    await admin.admin_price_image(callback, state)
    await admin.admin_nb3_toggle(callback)
    assert response.await_count == 2
    state.set_state.assert_not_awaited()
    state.get_data.return_value = {"price_target": "image", "price_key": "banana_3_4k"}
    await admin.admin_process_price_value(
        SimpleNamespace(from_user=callback.from_user, text="99", answer=response), state,
    )
    state.clear.assert_awaited_once()
    assert response.await_count == 3


@pytest.mark.asyncio
async def test_real_task_persists_native_intent_and_all_references(monkeypatch):
    import json

    from bot import database
    from bot.handlers import generation
    from bot.services.neironych_nano_banana_provider import nano_banana_3_provider

    monkeypatch.setattr(settings, "public_enabled", lambda: True)
    monkeypatch.setattr(settings, "quality_prices", lambda: {"1K": 3, "2K": 4, "4K": 5})
    monkeypatch.setattr(generation, "get_actor_tariff", AsyncMock(return_value="standard"))
    user = await database.get_or_create_user(880023)
    refs = [f"https://cdn.example/ref-{i}.png" for i in range(14)]

    async def submit(prompt, ratio, quality, image_input, *, local_task_id, before_submit):
        assert image_input == refs
        assert ratio == "1:8"
        assert quality == "4K"
        native_id = nano_banana_3_provider.task_id(local_task_id)
        await before_submit(native_id)
        task = await database.get_task_by_id(native_id)
        assert task is not None
        metadata = json.loads(task.request_data)
        assert metadata["provider_model"] == "nano-banana-3"
        assert metadata["provider_task_id"] == native_id
        return {"task_id": native_id, "provider_task_id": native_id,
                "provider": "neironych", "provider_model": "nano-banana-3"}

    monkeypatch.setattr(nano_banana_3_provider, "submit", submit)
    result = await generation._start_image_generation_task(
        user=user, telegram_id=880023, img_service="banana_3",
        prompt="Synthetic cup", img_ratio="1:8", img_quality="4K",
        reference_images=refs, unit_cost=5,
    )
    assert result["status"] == "queued"
    task = await database.get_task_by_id(result["task_id"])
    assert task.model == "banana_3"
    assert task.cost == 5
    metadata = json.loads(task.request_data)
    assert metadata["reference_images"] == refs
    assert metadata["img_quality"] == "4K"


@pytest.mark.asyncio
async def test_stale_telegram_repeat_actions_are_rejected_before_billing(monkeypatch):
    from types import SimpleNamespace

    from bot.handlers import generation

    task = SimpleNamespace(type="image", model="banana_3", request_data="{}")
    monkeypatch.setattr(generation, "_resolve_repeat_image_task", AsyncMock(return_value=("task", task)))
    wallet = AsyncMock()
    submit = AsyncMock()
    monkeypatch.setattr(generation, "get_or_create_user", wallet)
    monkeypatch.setattr(generation, "_start_image_generation_task", submit)

    for prefix, handler in (
        ("repeat_run_", generation.run_repeat_image_generation),
        ("repeat_result_", generation.quick_repeat_image_result),
        ("repeat_run_confirm_", generation.quick_repeat_image_confirm),
    ):
        reply = AsyncMock()
        await handler(SimpleNamespace(data=prefix + "task", answer=reply), AsyncMock())
        reply.assert_awaited_once()
        assert "скрыта" in reply.await_args.args[0]
    wallet.assert_not_awaited()
    submit.assert_not_awaited()
