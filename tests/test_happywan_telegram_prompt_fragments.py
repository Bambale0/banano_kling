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


async def open_draft():
    state = FakeState()
    await wan.open_happywan_preview(FakeCallback("happywan_open:happywan"), state)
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
    assert not runtime.quotes and not runtime.launches
    result = await wait_for_prompt(state)
    full = "\n".join(parts)
    assert result["recipe"]["prompt"] == full
    await dispatch(state, message("поздняя часть", 14))
    await dispatch(state, message(parts[1], 12))
    assert (await snapshot(state))["recipe"]["prompt"] == full

    await callback(state, "quote")
    assert [q["recipe"]["prompt"] for q in runtime.quotes] == [full]
    assert not runtime.launches
    await callback(state, "launch")
    assert [q["recipe"]["prompt"] for q in runtime.launches] == [full]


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
    assert not runtime.quotes and not runtime.launches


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
    await dispatch(state, message("x" * 4090, 40))
    first = message(None, 41, photo=[FakeFile("image-one")], caption="не часть промпта")
    await dispatch(state, first)
    assert not runtime.stored
    assert "Дождитесь" in first.answers[-1][0]
    await dispatch(state, message("завершение", 42))
    await wait_for_prompt(state)
    second = message(None, 43, photo=[FakeFile("image-one")], caption="подпись")
    await dispatch(state, second)
    assert len(runtime.stored) == 1
    assert (await snapshot(state))["recipe"]["prompt"].endswith("\nзавершение")
    assert not runtime.quotes and not runtime.launches


@pytest.mark.asyncio
async def test_late_text_after_short_prompt_requires_explicit_replace(runtime):
    state = await open_draft()
    await dispatch(state, message("первая часть", 60))
    await wait_for_prompt(state)
    late = message("поздняя часть", 61)
    await dispatch(state, late)
    assert "заменить" in late.answers[-1][0]
    assert (await snapshot(state))["recipe"]["prompt"] == "первая часть"

    await callback(state, "prompt")
    waiting = await callback(state, "quote")
    assert "отправьте" in waiting.answers[-1][0]
    await dispatch(state, message("новый промпт", 62))
    await dispatch(state, message("старая доставка", 61))
    result = await wait_for_prompt(state)
    assert result["recipe"]["prompt"] == "новый промпт"
    assert not runtime.quotes and not runtime.launches
