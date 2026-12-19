from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from bot.handlers import wan3_prime as wan
from bot.services.telegram_draft_prompt_fragments import TelegramDraftPromptFragments
from tests.test_wan3_prime_telegram_fsm import (
    FakeCallback,
    FakeFile,
    FakeMessage,
    FakeRuntime,
    FakeState,
)


@pytest.fixture(autouse=True)
def isolated_database():
    yield


@pytest.fixture
def runtime(monkeypatch):
    fake = FakeRuntime()

    async def get_runtime():
        return fake

    monkeypatch.setattr(wan, "_runtime", get_runtime)
    monkeypatch.setattr(wan, "_happywan_available", lambda *_: True)

    async def offer(*args, **kwargs):
        return {"cap": 42, "label": "Стоимость: 42 🍌"}

    monkeypatch.setattr(wan, "_happywan_price_offer", offer)
    monkeypatch.setattr(wan, "_HAPPY_PROMPT_FRAGMENTS",
                        TelegramDraftPromptFragments(limit=20_000, quiet=0.015, long_quiet=0.035))
    return fake


def message(text, number, *, chat_id=101, thread=None, photo=None, caption=None):
    item = FakeMessage(text=text, photo=photo)
    item.chat = SimpleNamespace(id=chat_id)
    item.message_id = number
    item.message_thread_id = thread
    item.caption = caption
    return item


async def open_draft(model="happywan"):
    state = FakeState()
    await wan.open_happywan_preview(FakeCallback(f"happywan_open:{model}"), state)
    return state


async def callback(state, action):
    draft = (await state.get_data())["happywan_preview"]
    request = FakeCallback(f'hw:{draft["revision"]}:{action}')
    await wan.happywan_preview_action(request, state)
    return request


async def dispatch(state, item):
    await wan.router.message.trigger(item, state=state, raw_state=await state.get_state())


async def snapshot(state):
    return (await state.get_data())["happywan_preview"]


async def wait_for_prompt(state):
    for _ in range(100):
        if not (await snapshot(state)).get("prompt_pending"):
            return await snapshot(state)
        await asyncio.sleep(0.005)
    pytest.fail("prompt was not committed")


@pytest.mark.asyncio
async def test_three_out_of_order_fragments_deduplicate_and_quote_once(runtime):
    state = await open_draft()
    await dispatch(state, message(None, 10, photo=[FakeFile("image-one")]))
    previous = await snapshot(state)
    previous["quote_hash"] = "old-quote"
    await state.update_data(happywan_preview=previous)
    parts = ["x" * 4013, "вторая часть", "конец"]
    await dispatch(state, message(parts[1], 12))
    await dispatch(state, message(parts[0], 11))
    await dispatch(state, message("повторная доставка", 12))
    await dispatch(state, message(parts[2], 13))
    assert (await snapshot(state))["quote_hash"] is None
    blocked = await callback(state, "quote")
    assert "части" in blocked.answers[-1][0]
    assert len(runtime.quotes) == 1 and not runtime.launches  # Empty-description offer predates fragments.
    result = await wait_for_prompt(state)
    full = "\n".join(parts)
    assert result["recipe"]["prompt"] == full
    await dispatch(state, message("поздняя часть", 14))
    await dispatch(state, message(parts[1], 12))
    assert (await snapshot(state))["recipe"]["prompt"] == full

    assert [q["recipe"]["prompt"] for q in runtime.quotes] == ["", full]
    assert [q["recipe"]["prompt"] for q in runtime.launches] == [full]
    await callback(state, "submit")
    await callback(state, "launch")
    assert len(runtime.launches) == 1


@pytest.mark.asyncio
async def test_explicit_new_edit_never_merges_old_or_foreign_input(runtime):
    state = await open_draft()
    await dispatch(state, message("старый " + "x" * 4000, 20, thread=10))
    await callback(state, "prompt")
    await dispatch(state, message("новый " + "y" * 4000, 21, thread=10))
    await dispatch(state, message("из другой темы", 22, thread=20))
    await dispatch(state, message("из другого чата", 23, chat_id=202, thread=10))
    await dispatch(state, message("/start", 24, thread=10))
    await dispatch(state, message("вторая часть", 25, thread=10))
    result = await wait_for_prompt(state)
    assert result["recipe"]["prompt"] == "новый " + "y" * 4000 + "\nвторая часть"
    assert len(runtime.quotes) == 1 and not runtime.launches


@pytest.mark.asyncio
async def test_oversized_input_is_never_truncated_or_quoted(runtime):
    state = await open_draft()
    previous = await snapshot(state)
    previous["recipe"]["prompt"] = "прошлый промпт"
    await state.update_data(happywan_preview=previous)
    items = [message("x" * 4096, n) for n in range(30, 36)]
    for item in items:
        await dispatch(state, item)
    result = await wait_for_prompt(state)
    assert result["prompt_invalid"]
    assert result["recipe"]["prompt"] == "прошлый промпт"
    assert "24 581" in items[-1].answers[-1][0]
    await callback(state, "quote")
    await callback(state, "launch")
    assert not runtime.quotes and not runtime.launches
    await callback(state, "prompt")
    await dispatch(state, message("короткая замена", 36))
    result = await wait_for_prompt(state)
    assert not result["prompt_invalid"]
    assert result["recipe"]["prompt"] == "короткая замена"


@pytest.mark.asyncio
async def test_caption_is_separate_and_cannot_overwrite_assembled_long_prompt(runtime):
    state = await open_draft()
    draft = await snapshot(state)
    draft["recipe"]["scenario"] = "reference"
    await state.update_data(happywan_preview=draft)

    async def unavailable(*args, **kwargs):
        raise ValueError("Synthetic missing reference")

    runtime.quote_telegram_wan3_prime = unavailable
    await dispatch(state, message("x" * 4090, 40))
    first = message(None, 41, photo=[FakeFile("image-one")], caption="не часть промпта")
    await dispatch(state, first)
    assert len(runtime.stored) == 1
    assert not runtime.quotes and not runtime.launches
    await dispatch(state, message("завершение", 42))
    await wait_for_prompt(state)
    second = message(None, 43, photo=[FakeFile("image-one")], caption="подпись")
    await dispatch(state, second)
    assert len(runtime.stored) == 2
    assert (await snapshot(state))["recipe"]["prompt"].endswith("\nзавершение")
    assert not runtime.quotes and not runtime.launches


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["happywan", "happywan_prime"])
async def test_late_text_and_old_callback_cannot_restart_an_accepted_job(model, runtime):
    state = await open_draft(model)
    await dispatch(state, message("первая часть", 60))
    await wait_for_prompt(state)
    assert not runtime.launches
    await callback(state, "submit")
    assert len(runtime.quotes) == len(runtime.launches) == 1
    late = message("поздняя часть", 61)
    await dispatch(state, late)
    assert "уже отправлено" in late.answers[-1][0]
    await dispatch(state, message("старая доставка", 60))
    await callback(state, "quote")
    await callback(state, "launch")
    assert len(runtime.quotes) == len(runtime.launches) == 1
    assert runtime.launches[0]["recipe"]["model"] == model


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["happywan", "happywan_prime"])
async def test_price_appears_before_click_and_same_launch_is_recoverable(model, runtime):
    state = await open_draft(model)
    original_quote = runtime.quote_telegram_wan3_prime

    async def expensive(**kwargs):
        return {**await original_quote(**kwargs), "reserve_cost": 50}

    runtime.quote_telegram_wan3_prime = expensive
    await dispatch(state, message("на старой цене", 70))
    await wait_for_prompt(state)
    assert not runtime.launches
    assert (await snapshot(state))["quoted_price"] == "Стоимость: 50 🍌"
    runtime.quote_telegram_wan3_prime = original_quote
    runtime.launch_status = "unknown"
    await callback(state, "prompt")
    await dispatch(state, message("проверить на ясной цене", 71))
    await wait_for_prompt(state)
    assert not runtime.launches
    await callback(state, "submit")
    assert len(runtime.launches) == 1
    frozen = runtime.launches[0]
    runtime.launch_status = "accepted"
    await callback(state, "launch")
    assert runtime.launches == [frozen, frozen]
    assert frozen["recipe"]["model"] == model


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["happywan", "happywan_prime"])
async def test_failed_balance_preserves_draft_without_a_second_automatic_attempt(model, runtime):
    from bot.services.wan3_prime_lifecycle import Wan3PrimeLifecycleError

    state = await open_draft(model)
    attempts = []

    async def insufficient(**kwargs):
        attempts.append(kwargs)
        raise Wan3PrimeLifecycleError("test insufficient funds", status=402, code="insufficient_credits")

    runtime.launch_telegram_wan3_prime = insufficient
    item = message("Промпт без баланса", 97)
    await dispatch(state, item)
    await wait_for_prompt(state)
    assert not attempts
    await callback(state, "submit")
    pending = await snapshot(state)
    assert "Недостаточно бананов" in pending["launch_notice"] and not pending["attempted"]
    assert pending["recipe"]["prompt"] == item.text
    await dispatch(state, item)
    assert len(attempts) == 1
    assert pending["recipe"]["model"] == attempts[0]["recipe"]["model"] == model


@pytest.mark.asyncio
async def test_displayed_cost_uses_existing_creator_policy_and_video_bound(monkeypatch):
    from unittest.mock import AsyncMock

    from bot import creator_tariff
    from bot.services.preset_manager import preset_manager

    rates = {quality: {"output": rate} for quality, rate in [("480P", 2), ("720P", 5), ("1080P", 9)]}
    config = {
        "costs_reference": {"video_models": {"happywan": {"public_enabled": True, "billing_rates": rates}}},
        "creator_tariff": {"enabled": True, "happywan_rates": {"happywan": {"720P": {"output": 2}}}},
    }
    monkeypatch.setattr(preset_manager, "get_price_config", lambda: config)
    monkeypatch.setattr(creator_tariff, "get_actor_tariff", AsyncMock(return_value="creator"))
    monkeypatch.setattr(wan, "_happywan_admin", lambda actor: False)
    recipe = {"model": "happywan", "resolution": "720P", "duration": 5, "scenario": "reference"}
    assert await wan._happywan_price_offer(recipe, 101) == {"cap": 10, "label": "Стоимость: 10 🍌"}
    assert await wan._happywan_price_offer(recipe, 101, repeat_slots=[{"kind": "video"}]) == {
        "cap": 100, "label": "До 100 🍌",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["happywan", "happywan_prime"])
async def test_saved_photo_caption_has_explicit_start_and_only_one_launch(runtime, model):
    state = await open_draft(model)
    await dispatch(state, message(None, 110, photo=[FakeFile("image-one")], caption="Оживи фото"))
    draft = await snapshot(state)
    assert draft["recipe"]["prompt"] == "Оживи фото"
    assert len(runtime.quotes) == 1 and not runtime.launches
    assert draft["quoted_price"] == "Стоимость: 42 🍌"
    keyboard = wan._happywan_actions(draft)
    start = next(button for row in keyboard.inline_keyboard for button in row
                 if button.text == "▶️ Создать видео")
    first = FakeCallback(start.callback_data)
    second = FakeCallback(start.callback_data)
    await asyncio.gather(wan.happywan_preview_action(first, state),
                         wan.happywan_preview_action(second, state))
    assert len(runtime.quotes) == len(runtime.launches) == 1
    assert runtime.launches[0]["recipe"]["prompt"] == "Оживи фото"
    assert runtime.quotes[0]["recipe"]["model"] == model
    assert runtime.launches[0]["recipe"]["model"] == model


@pytest.mark.asyncio
async def test_manual_start_not_available_while_new_prompt_is_pending(runtime):
    state = await open_draft()
    await dispatch(state, message(None, 120, photo=[FakeFile("image-one")], caption="Старый текст"))
    await callback(state, "prompt")
    draft = await snapshot(state)
    assert not any(b.callback_data.endswith(":submit") for row in wan._happywan_actions(draft).inline_keyboard for b in row)
    await callback(state, "submit")
    assert len(runtime.quotes) == 1 and not runtime.launches


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["happywan", "happywan_prime"])
async def test_material_after_prompt_requires_latest_price_screen_before_launch(model, runtime):
    state = await open_draft(model)
    await dispatch(state, message("Исходное описание", 150))
    before = await wait_for_prompt(state)
    stale = FakeCallback(f'hw:{before["revision"]}:submit')
    await dispatch(state, message(None, 151, photo=[FakeFile("new-image")]))
    fresh = await snapshot(state)
    assert fresh["recipe"]["prompt"] == "Исходное описание"
    assert fresh["recipe"]["reference_image_urls"] == ["https://owned.test/image/new-image"]
    assert before["quote_hash"] != fresh["quote_hash"]
    await wan.happywan_preview_action(stale, state)
    assert not runtime.launches
    await callback(state, "submit")
    assert len(runtime.launches) == 1
    assert runtime.launches[0]["quote_hash"] == fresh["quote_hash"]
    assert runtime.launches[0]["recipe"]["model"] == model


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["happywan", "happywan_prime"])
async def test_stale_price_refreshes_without_automatic_second_attempt(model, runtime, monkeypatch):
    from bot.services.wan3_prime_lifecycle import Wan3PrimeLifecycleError

    state = await open_draft(model)
    await dispatch(state, message("Описание", 160))
    first = await wait_for_prompt(state)
    original_quote, original_launch = runtime.quote_telegram_wan3_prime, runtime.launch_telegram_wan3_prime
    attempts = []

    async def higher(**kwargs):
        return {**await original_quote(**kwargs), "reserve_cost": 50}

    async def stale_once(**kwargs):
        attempts.append(kwargs)
        if len(attempts) == 1:
            raise Wan3PrimeLifecycleError("test stale price", status=409, code="stale_quote")
        return await original_launch(**kwargs)

    monkeypatch.setattr(runtime, "quote_telegram_wan3_prime", higher)
    monkeypatch.setattr(runtime, "launch_telegram_wan3_prime", stale_once)
    await callback(state, "submit")
    new = await snapshot(state)
    assert new["quoted_price"] == "Стоимость: 50 🍌" and not new["attempted"]
    assert new["quote_hash"] != first["quote_hash"]
    assert not runtime.launches and len(attempts) == 1
    await callback(state, "submit")
    assert len(runtime.launches) == 1 and len(attempts) == 2
    assert runtime.launches[0]["recipe"]["model"] == model


@pytest.mark.asyncio
async def test_new_happywan_autostarts_only_once_with_full_prompt_and_owned_media(runtime):
    state = await open_draft()
    assert not any(b.callback_data.endswith(":prompt")
                   for row in wan._happywan_actions(await snapshot(state)).inline_keyboard for b in row)
    await dispatch(state, message(None, 200, photo=[FakeFile("image-one")]))
    assert not runtime.launches
    first, last = "x" * 4090, "продолжение"
    await dispatch(state, message(first, 201))
    await dispatch(state, message(last, 202))
    await dispatch(state, message(last, 202))
    saved = await wait_for_prompt(state)
    assert saved["status"] == "accepted"
    assert len(runtime.launches) == 1
    assert runtime.launches[0]["recipe"]["prompt"] == first + "\n" + last
    assert runtime.launches[0]["recipe"]["reference_image_urls"] == ["https://owned.test/image/image-one"]
    assert runtime.launches[0]["quote_hash"] == saved["quote_hash"]
    await dispatch(state, message("опоздавший фрагмент", 203))
    assert len(runtime.launches) == 1


@pytest.mark.asyncio
async def test_reference_uploaded_after_prompt_does_not_autostart(runtime):
    state = await open_draft()
    await dispatch(state, message("описание без фото", 220))
    await wait_for_prompt(state)
    assert not runtime.launches
    await dispatch(state, message(None, 221, photo=[FakeFile("image-one")]))
    assert not runtime.launches
    await callback(state, "submit")
    assert len(runtime.launches) == 1


@pytest.mark.asyncio
async def test_missing_price_blocks_autostart(runtime):
    state = await open_draft()
    await dispatch(state, message(None, 230, photo=[FakeFile("image-one")]))

    async def unavailable(**kwargs):
        raise ValueError("Synthetic quote failure")

    runtime.quote_telegram_wan3_prime = unavailable
    await dispatch(state, message("цена недоступна", 231))
    saved = await wait_for_prompt(state)
    assert saved["quote_hash"] is None
    assert "Стоимость пока недоступна" in saved["quote_notice"]
    assert not runtime.launches


@pytest.mark.asyncio
async def test_potentially_truncated_prompt_requires_confirmation(runtime):
    state = await open_draft()
    await dispatch(state, message(None, 240, photo=[FakeFile("image-one")]))
    await dispatch(state, message("x" * 4096, 241))
    saved = await wait_for_prompt(state)
    assert not runtime.launches
    assert saved["quote_hash"]


@pytest.mark.asyncio
async def test_auto_stale_quote_stops_and_requires_explicit_retry(runtime):
    from bot.services.wan3_prime_lifecycle import Wan3PrimeLifecycleError

    state = await open_draft()
    await dispatch(state, message(None, 250, photo=[FakeFile("image-one")]))
    original_launch = runtime.launch_telegram_wan3_prime
    attempts = []

    async def stale_once(**kwargs):
        attempts.append(kwargs)
        if len(attempts) == 1:
            raise Wan3PrimeLifecycleError("test stale price", status=409, code="stale_quote")
        return await original_launch(**kwargs)

    runtime.launch_telegram_wan3_prime = stale_once
    prompt = message("Описание", 251)
    await dispatch(state, prompt)
    saved = await wait_for_prompt(state)
    assert len(attempts) == 1 and not runtime.launches
    assert not saved["attempted"] and "Расчёт обновился" in saved["launch_notice"]
    await dispatch(state, prompt)
    await dispatch(state, message(None, 252, photo=[FakeFile("image-two")]))
    assert len(attempts) == 1
    await callback(state, "submit")
    assert len(runtime.launches) == 1
    assert attempts[0]["idempotency_key"] == attempts[1]["idempotency_key"]


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["happywan", "happywan_prime"])
async def test_duration_buttons_refresh_quote_and_launch_selected_seconds(runtime, model):
    state = await open_draft(model)
    await dispatch(state, message(None, 301, photo=[FakeFile("portrait")], caption="Снег"))
    draft = await snapshot(state)
    initial = draft["quote_hash"]
    picker = await callback(state, "duration")
    text, kwargs = picker.message.edits[-1]
    assert "от 2 до 45" in text
    buttons = {b.text: b.callback_data for row in kwargs["reply_markup"].inline_keyboard for b in row}
    assert "15 с" in buttons and "45 с" in buttons
    assert not any(key.startswith("▶") for key in buttons)
    for _ in range(2):
        await wan.router.callback_query.trigger(FakeCallback(buttons["15 с"]), state=state,
                                                raw_state=await state.get_state())
    draft = await snapshot(state)
    assert draft["recipe"]["duration"] == 15 and draft["input_kind"] is None
    assert draft["quote_hash"] != initial and len(runtime.quotes) == 2 and not runtime.launches
    assert runtime.quotes[-1]["recipe"]["duration"] == 15
    await callback(state, "submit")
    assert [item["recipe"]["duration"] for item in runtime.launches] == [15]
    assert runtime.launches[0]["quote_hash"] == draft["quote_hash"]


@pytest.mark.asyncio
async def test_duration_manual_auto_cancel_and_edit_guard(runtime):
    state = await open_draft()
    await callback(state, "duration")
    await dispatch(state, message("46", 310))
    assert (await snapshot(state))["input_kind"] == "duration"
    await dispatch(state, message("37", 311))
    assert (await snapshot(state))["recipe"]["duration"] == 37
    await callback(state, "duration")
    await callback(state, "duration_back")
    assert (await snapshot(state))["input_kind"] is None
    assert (await snapshot(state))["recipe"]["duration"] == 37
    await callback(state, "auto")
    assert (await snapshot(state))["recipe"]["duration"] == -1
    await callback(state, "seconds:2")
    assert (await snapshot(state))["recipe"]["duration"] == 2
    await callback(state, "seconds:46")
    assert (await snapshot(state))["recipe"]["duration"] == 2
    await callback(state, "pro")
    await callback(state, "mode:edit")
    await callback(state, "seconds:10")
    assert (await snapshot(state))["recipe"]["duration"] == -1
    assert not runtime.launches


@pytest.mark.asyncio
async def test_repeat_duration_uses_happywan_limits_and_presets(runtime):
    draft = wan.Wan3PrimeDraft(model="happywan", happywan_result_repeat=True, duration=7)
    cb = FakeCallback("wan3_duration")
    await wan._show_duration(cb, FakeState(), draft)
    text, kwargs = cb.message.edits[-1]
    assert "от 2 до 45" in text and "не более 30" not in text
    assert any(b.callback_data == "wan3_quick_duration:45"
               for row in kwargs["reply_markup"].inline_keyboard for b in row)


@pytest.mark.asyncio
async def test_duration_before_prompt_survives_upload_and_autostart(runtime):
    state = await open_draft()
    await callback(state, "duration")
    await callback(state, "seconds:10")
    await dispatch(state, message(None, 320, photo=[FakeFile("portrait")]))
    await dispatch(state, message("Пусть идёт снег", 321))
    await wait_for_prompt(state)
    assert [item["recipe"]["duration"] for item in runtime.launches] == [10]
    assert runtime.quotes[-1]["recipe"]["duration"] == 10


@pytest.mark.asyncio
async def test_trend_duration_button_requotes_with_original_slots(runtime):
    draft = wan._draft_from_repeat_plan({
        "recipe": {"model": "happywan_prime", "scenario": "reference", "duration": 8},
        "trend_id": 45, "repeat_plan_hash": "plan",
        "slots": [{"kind": "image", "key": "image:0", "role": "reference", "binding": "upload", "index": 0}],
    }, {"repeat_replacements": {"image:0": "https://owned.test/image/first"}})
    state = FakeState()
    await wan._show_dashboard(FakeMessage(), state, draft, actor_id=101)
    for action in ("wan3_duration", "wan3_quick_duration:45"):
        await wan.router.callback_query.trigger(FakeCallback(action), state=state, raw_state=await state.get_state())
    assert [item["recipe"]["duration"] for item in runtime.quotes] == [8, 45]
    assert runtime.quotes[-1]["recipe"]["repeat_replacements"] == draft.repeat_replacements
    assert not runtime.launches
