from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramEntityTooLarge
from aiogram.methods import SendVideo

from bot import database
from bot.handlers import wan3_prime as wan
from bot.services.happywan_settings import MODEL_KEYS
from bot.services.wan3_prime_delivery import deliver_wan_result
from bot.services.wan3_prime_lifecycle import (
    Wan3PrimeLifecycle,
    Wan3PrimeLifecycleError,
)
from tests.test_wan3_prime_delivery_links import _bot, _record
from tests.test_wan3_prime_lifecycle import user_actor
from tests.test_wan3_prime_telegram_fsm import (
    FakeCallback,
    FakeMessage,
    FakeRuntime,
    FakeState,
)

TASK = "wan3_" + "f" * 32
SENT = "happywan_recipe:" + TASK


def saved_recipe(model):
    return {
        "model": model, "scenario": "reference", "prompt": "Начало " + "x" * 5000 + " конец",
        "duration": -1, "aspect_ratio": "adaptive", "resolution": "720P", "audio": False,
        "first_frame_url": None, "last_frame_url": None,
        "reference_image_urls": ["https://owned.test/b.png", "https://owned.test/a.png"],
        "reference_video_urls": ["https://owned.test/ref.mp4"],
        "reference_audio_urls": ["https://owned.test/ref.mp3"],
        "output_format": "mp4", "return_last_frame": False, "nsfw_checker": True,
    }


def buttons(markup):
    return {button.callback_data: button for row in markup.inline_keyboard for button in row}


def private_callback(data=SENT, *, user_id=101, chat_type="private"):
    message = FakeMessage(user_id=user_id)
    message.chat = SimpleNamespace(type=chat_type, id=user_id)
    return FakeCallback(data, user_id=user_id, message=message)


@pytest.mark.asyncio
@pytest.mark.parametrize("model", MODEL_KEYS)
@pytest.mark.parametrize("transport", ["video", "link", "document", "local"])
async def test_delivery_enters_editable_owner_draft(monkeypatch, tmp_path, model, transport):
    monkeypatch.chdir(tmp_path)
    error = None
    local = tmp_path / "static/uploads/wan3_prime/results" / (TASK + ".mp4")
    if transport in {"document", "local"}:
        local.parent.mkdir(parents=True)
        local.write_bytes(b"fixture video")
        error = TelegramBadRequest(method=SendVideo(chat_id=101, video="invalid"), message="wrong file identifier")
        if transport == "local":
            error = [error, SimpleNamespace(message_id=88)]
    elif transport == "link":
        error = TelegramEntityTooLarge(method=SendVideo(chat_id=101, video="oversized"), message="too large")
    bot = _bot(video_error=error)
    record = _record(internal_task_id=TASK, telegram_id=101, provider_model=MODEL_KEYS[model],
                     result_path=str(local))
    result = await deliver_wan_result(bot, record)
    send = {"video": bot.send_video, "local": bot.send_video,
            "link": bot.send_message, "document": bot.send_document}[transport]
    markup = send.await_args.kwargs["reply_markup"]
    delivered = buttons(markup)
    assert result.status == ("link_sent" if transport == "link" else "delivered")
    assert delivered[SENT].text == "🔁 Повторить / изменить"
    assert len(SENT.encode()) <= 64
    assert "back_main" in delivered and None in delivered
    assert not any((value or "").startswith("feedpub_") for value in delivered)

    runtime = FakeRuntime()
    saved = saved_recipe(model)
    runtime.owner_telegram_completed_happywan_recipe = AsyncMock(return_value=saved)
    monkeypatch.setattr(wan, "_runtime", AsyncMock(return_value=runtime))
    monkeypatch.setattr(wan, "_happywan_available", lambda key, actor: key == model and actor == 101)
    callback, state = private_callback(delivered[SENT].callback_data), FakeState()
    await wan.router.callback_query.trigger(callback, state=state, raw_state=None)
    runtime.owner_telegram_completed_happywan_recipe.assert_awaited_once_with(telegram_id=101, task_id=TASK)
    assert not callback.message.edits
    reply = callback.message.answers[-1][1]["reply_markup"]
    draft = (await state.get_data())["happywan_preview"]
    assert draft["recipe"] == saved and draft["recipe"]["reference_image_urls"] is not saved["reference_image_urls"]
    assert draft["id"] != TASK and draft["quote_hash"] == "quote-1" and not draft["attempted"]
    assert draft["prompt_locked"] and len(runtime.quotes) == 1 and not runtime.launches
    actions = buttons(reply)
    assert all(not action.endswith(":launch") for action in actions)
    assert all(not action.endswith(":quote") for action in actions)
    # A previous confirmation or quote never launches the restored draft.
    await wan.happywan_preview_action(private_callback(f'hw:{draft["revision"]}:launch'), state)
    await wan.happywan_preview_action(private_callback(f'hw:{draft["revision"]}:quote'), state)
    assert len(runtime.quotes) == 1 and not runtime.launches


@pytest.mark.asyncio
async def test_failed_happywan_has_no_result_action_and_legacy_wan_is_unchanged():
    bot = _bot()
    await deliver_wan_result(bot, _record(internal_task_id=TASK, provider_model=MODEL_KEYS["happywan"], status="failed"))
    assert set(buttons(bot.send_message.await_args.kwargs["reply_markup"])) == {"back_main"}
    await deliver_wan_result(bot, _record(internal_task_id=TASK))
    assert f"wan3_recipe:{TASK}" in buttons(bot.send_video.await_args.kwargs["reply_markup"])


@pytest.mark.asyncio
@pytest.mark.parametrize("status,model", [("completed", "happywan"), ("failed", "happywan"),
                                           ("submitted", "happywan"), ("completed", "wan_3_prime")])
async def test_restore_queries_owner_and_successful_happywan_only(status, model):
    owner = await user_actor(telegram_id=99981)
    outsider = await user_actor(telegram_id=99982)
    lifecycle = Wan3PrimeLifecycle()
    await lifecycle.init_schema()
    provider = MODEL_KEYS.get(model, "wan/3-0-video-prime")
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        await db.execute(
            """INSERT INTO wan3_prime_intents
               (internal_task_id, user_id, telegram_id, idempotency_key, recipe_fingerprint, quote_hash,
                quote_json, request_summary, raw_recipe, callback_nonce, provider_model, status)
               VALUES (?, ?, ?, 'fixture', 'fixture', 'fixture', '{}', '{}', ?, 'fixture', ?, ?)""",
            (TASK, owner.user_id, owner.telegram_id, json.dumps(saved_recipe(model)), provider, status),
        )
        await db.commit()
    with pytest.raises(Wan3PrimeLifecycleError, match="Task not found"):
        await lifecycle.owner_completed_happywan_recipe(outsider, TASK)
    if status == "completed" and model == "happywan":
        assert await lifecycle.owner_completed_happywan_recipe(owner, TASK) == saved_recipe(model)
    else:
        with pytest.raises(Wan3PrimeLifecycleError, match="Task not found"):
            await lifecycle.owner_completed_happywan_recipe(owner, TASK)


@pytest.mark.asyncio
async def test_group_callback_cannot_show_private_recipe(monkeypatch):
    resolver = AsyncMock()
    monkeypatch.setattr(wan, "_runtime", resolver)
    callback, state = private_callback(chat_type="group"), FakeState()
    await wan.restore_happywan_owner_recipe(callback, state)
    assert callback.answers[-1][1]["show_alert"]
    assert not callback.message.answers and not state.data
    resolver.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("plan_changed", [False, True])
async def test_trend_result_reuses_only_current_consented_slots(monkeypatch, plan_changed):
    runtime = FakeRuntime()
    owned_replacement = "https://owned.test/new.png"
    saved = {
        "model": "happywan", "scenario": "reference", "prompt": "Больше света",
        "duration": 35, "resolution": "720P", "aspect_ratio": "adaptive", "audio": True,
        "trend_id": 45, "repeat_plan_hash": "original", "repeat_replacements": {"image:1": owned_replacement},
    }
    runtime.owner_telegram_completed_happywan_recipe = AsyncMock(return_value=saved)
    runtime.trend_plan_telegram_wan3_prime = AsyncMock(return_value={
        "trend_id": 45, "repeat_plan_hash": "changed" if plan_changed else "original",
        "recipe": {"model": "happywan", "scenario": "reference", "resolution": "480P", "duration": 5},
        "slots": [
            {"key": "image:0", "kind": "image", "role": "reference", "index": 0, "binding": "fixed"},
            {"key": "image:1", "kind": "image", "role": "reference", "index": 1, "binding": "upload"},
        ],
    })
    monkeypatch.setattr(wan, "_runtime", AsyncMock(return_value=runtime))
    monkeypatch.setattr(wan, "_happywan_available", lambda *_: True)
    callback, state = private_callback(), FakeState()
    await wan.restore_happywan_owner_recipe(callback, state)
    assert len(runtime.quotes) == (0 if plan_changed else 1) and not runtime.launches
    runtime.trend_plan_telegram_wan3_prime.assert_awaited_once_with(telegram_id=101, trend_id=45)
    if plan_changed:
        assert not state.data and callback.answers[-1][1]["show_alert"]
        return
    assert "HappyWan" in callback.message.answers[-1][0]
    draft = wan.draft_from_state(await state.get_data())
    assert draft.prompt == saved["prompt"] and draft.duration == 35
    assert draft.repeat_replacements == saved["repeat_replacements"] and not draft.reference_image_urls
    settings = private_callback("wan3_settings")
    await wan.router.callback_query.trigger(settings, state=state, raw_state=await state.get_state())
    settings_text, settings_kwargs = settings.message.edits[-1]
    enabled = buttons(settings_kwargs["reply_markup"])
    assert "Seed" not in settings_text and "NSFW" not in settings_text
    assert "wan3_set:ratio:21:9" in enabled
    for stale in ("wan3_seed", "wan3_set:seed:auto", "wan3_toggle:nsfw"):
        assert stale not in enabled
        rejected = private_callback(stale)
        await wan.router.callback_query.trigger(rejected, state=state, raw_state=await state.get_state())
        assert rejected.answers[-1][1]["show_alert"]
    ratio = private_callback("wan3_set:ratio:21:9")
    await wan.router.callback_query.trigger(ratio, state=state, raw_state=await state.get_state())
    slot = private_callback("wan3_repeat_slot:image:1")
    await wan.router.callback_query.trigger(slot, state=state, raw_state=await state.get_state())
    await wan.router.message.trigger(FakeMessage(text="https://owned.test/edit.png"),
                                     state=state, raw_state=await state.get_state())
    assert len(runtime.imported) == 1
    assert not runtime.launches
    from bot.services.telegram_draft_prompt_fragments import (
        TelegramDraftPromptFragments,
    )
    from tests.test_happywan_telegram_prompt_fragments import message

    async def offer(*args, **kwargs):
        return {"cap": 42, "label": "Стоимость: 42 🍌"}

    monkeypatch.setattr(wan, "_happywan_price_offer", offer)
    monkeypatch.setattr(wan, "_HAPPY_PROMPT_FRAGMENTS", TelegramDraftPromptFragments(limit=20000, quiet=0.005))
    prompt = private_callback("wan3_prompt")
    await wan.router.callback_query.trigger(prompt, state=state, raw_state=await state.get_state())
    item = message("Новая правка", 200)
    await wan.router.message.trigger(item, state=state, raw_state=await state.get_state())
    for _ in range(100):
        current = wan.draft_from_state(await state.get_data())
        if current.prompt == "Новая правка" and current.quote_hash:
            break
        await asyncio.sleep(0.005)
    assert not runtime.launches
    submitted = runtime.quotes[-1]["recipe"]
    await wan.router.callback_query.trigger(
        private_callback(f"hw_repeat_send:{current.happywan_repeat_revision}"),
        state=state, raw_state=await state.get_state(),
    )
    assert submitted["repeat_plan_hash"] == "original" and submitted["prompt"] == "Новая правка"
    assert submitted["repeat_replacements"] == {"image:1": "https://owned.test/imported/image/1"}
    assert submitted["aspect_ratio"] == "21:9"
    assert "seed" not in submitted and "nsfw_checker" not in submitted
    from bot.services.happywan_contract import build_request

    # Exercise the actual model contract independently of the mocked billing
    # facade. Source-derived fixed slots enter only via the authorized plan.
    request = build_request(model=MODEL_KEYS["happywan"], scenario=submitted["scenario"],
                            prompt=submitted["prompt"], duration=submitted["duration"],
                            aspect_ratio=submitted["aspect_ratio"], resolution=submitted["resolution"],
                            images=list(submitted["repeat_replacements"].values()))
    assert request["input"]["aspect_ratio"] == "21:9" and request["input"]["duration"] == 35
    assert len(runtime.launches) == 1
    for stale in ("wan3_confirm", "hw_result_confirm:old"):
        await wan.confirm_wan3_prime(private_callback(stale), state)
    assert len(runtime.launches) == 1


@pytest.mark.asyncio
async def test_old_wan_owner_recipe_callback_routes_happywan_through_new_completion_gate(monkeypatch):
    runtime = FakeRuntime()
    runtime.owner_telegram_wan3_prime_recipe = AsyncMock(return_value=saved_recipe("happywan"))
    runtime.owner_telegram_completed_happywan_recipe = AsyncMock(
        side_effect=Wan3PrimeLifecycleError("Task not found", status=404, code="not_found"),
    )
    monkeypatch.setattr(wan, "_runtime", AsyncMock(return_value=runtime))
    callback, state = private_callback(f"wan3_recipe:{TASK}"), FakeState()
    await wan.restore_wan3_owner_recipe(callback, state)
    runtime.owner_telegram_completed_happywan_recipe.assert_awaited_once_with(telegram_id=101, task_id=TASK)
    assert not state.data and callback.answers[-1][1]["show_alert"]
    assert not runtime.quotes and not runtime.launches


@pytest.mark.asyncio
async def test_prime_result_respects_availability_without_changing_activation(monkeypatch):
    runtime = FakeRuntime()
    runtime.owner_telegram_completed_happywan_recipe = AsyncMock(return_value=saved_recipe("happywan_prime"))
    monkeypatch.setattr(wan, "_runtime", AsyncMock(return_value=runtime))
    monkeypatch.setattr(wan, "_happywan_available", lambda model, actor: model != "happywan_prime")
    callback, state = private_callback(), FakeState()
    await wan.restore_happywan_owner_recipe(callback, state)
    assert callback.answers[-1][0] == "Модель недоступна."
    assert not state.data and not runtime.quotes and not runtime.launches
