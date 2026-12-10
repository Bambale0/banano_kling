import time
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlparse

import pytest

from bot.services import telegram_photo_share as sharing
from bot.services.referral_service import referral_code_from_start_param


@pytest.fixture
def local_redis(monkeypatch):
    entries = {}
    async def put(key, value, ttl_seconds):
        assert ttl_seconds == 600
        entries[key] = value
        return True
    async def get(key):
        return entries.get(key)
    monkeypatch.setattr(sharing.redis_service, "set", put)
    monkeypatch.setattr(sharing.redis_service, "get", get)
    monkeypatch.setattr(sharing, "_ready", {})


def test_no_hidden_model_or_unmatched_attribution():
    assert not sharing.repeat_model("banana_3")
    assert not referral_code_from_start_param("repeatphoto_banana_3_ref_VALID")
    assert not referral_code_from_start_param("repeatphoto_banana_2_ref_BAD!")


@pytest.mark.asyncio
async def test_bot_uses_existing_private_result_photo_only(monkeypatch, local_redis):
    from aiogram import types

    from bot.handlers import generation

    task = SimpleNamespace(type="image", model="banana_2", preset_id="")
    owned = AsyncMock(return_value=(task, None))
    monkeypatch.setattr(generation, "_owned_completed_feed_task", owned)
    monkeypatch.setattr(generation, "get_or_create_user", AsyncMock(return_value=SimpleNamespace(referral_code="CODE")))
    answer = AsyncMock()
    monkeypatch.setattr(types.Message, "answer", answer)
    message = types.Message(
        message_id=1, date=int(time.time()), chat=types.Chat(id=123, type="private"),
        from_user=types.User(id=9, is_bot=True, first_name="Fixture"),
        photo=[types.PhotoSize(file_id="small", file_unique_id="s", width=128, height=128),
               types.PhotoSize(file_id="original-post-image", file_unique_id="p", width=768, height=768)],
        reply_markup=types.InlineKeyboardMarkup(inline_keyboard=[[
            types.InlineKeyboardButton(text="Поделиться", callback_data="tps_456")
        ]]),
    )
    bot = SimpleNamespace(
        id=9, get_me=AsyncMock(return_value=SimpleNamespace(username="FixtureBot", supports_inline_queries=False)),
        get_webhook_info=AsyncMock(return_value=SimpleNamespace(url="https://example.test/tg", allowed_updates=["message"])),
    )
    callback = SimpleNamespace(message=message, from_user=SimpleNamespace(id=123), bot=bot, data="tps_456", answer=AsyncMock())
    await generation.offer_native_photo_share(callback)
    answer.assert_not_awaited()  # Telegram inline setting has not been enabled.
    bot.get_me.return_value.supports_inline_queries = True
    await generation.offer_native_photo_share(callback)
    answer.assert_not_awaited()  # Wait for the deployed webhook to actually accept inline_query.
    bot.get_webhook_info.return_value.allowed_updates.append("inline_query")
    owned.reset_mock()
    await generation.offer_native_photo_share(callback)
    button = answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
    assert button.url is None and button.web_app is None
    assert button.switch_inline_query_chosen_chat.allow_channel_chats
    token = button.switch_inline_query_chosen_chat.query.removeprefix("sharephoto ")
    assert await sharing.peek_photo_intent(123, token) == ("original-post-image", "banana_2", "CODE")
    assert await sharing.peek_photo_intent(321, token) is None
    owned.assert_awaited_once_with(callback, "456")
    answer.reset_mock()
    await generation.offer_native_photo_share(SimpleNamespace(
        message=message, from_user=SimpleNamespace(id=321), bot=bot, data="tps_456", answer=AsyncMock(),
    ))
    answer.assert_not_awaited()


def test_result_keyboard_only_offers_share_to_explicit_supported_photo_delivery():
    from bot.handlers.publication_scope_compat import get_image_result_keyboard_scoped

    def share_buttons(**options):
        markup = get_image_result_keyboard_scoped("https://example.test/generated.jpg", task_id="456", **options)
        return [button.callback_data for row in markup.inline_keyboard for button in row
                if (button.callback_data or "").startswith("tps_")]

    assert share_buttons() == []  # Document, URL fallback or no specific Photo delivery.
    assert share_buttons(telegram_photo_model="banana_3") == []
    assert share_buttons(telegram_photo_model="nano-banana-2-lite") == ["tps_456"]
    assert share_buttons(telegram_photo_model="banana_2") == ["tps_456"]


@pytest.mark.asyncio
async def test_clean_repeat_uses_real_lite_model_route_and_no_inherited_inputs(monkeypatch):
    from bot.handlers import generation

    screen = AsyncMock()
    monkeypatch.setattr(generation, "_show_image_creation_screen", screen)
    callback = SimpleNamespace(data="tpr_nano_banana_2_lite", answer=AsyncMock())
    state = SimpleNamespace(clear=AsyncMock(), update_data=AsyncMock())
    await generation.open_clean_shared_photo_repeat(callback, state)
    state.clear.assert_awaited_once()
    values = state.update_data.await_args.kwargs
    assert values["img_service"] == "nano-banana-2-lite"
    assert values["img_ratio"] == "auto" and values["reference_images"] == []
    assert values["generation_type"] == "image"
    screen.assert_awaited_once_with(callback, state)


@pytest.mark.asyncio
async def test_direct_inline_returns_native_photo_and_repeat_button_only_to_owner(local_redis):
    from bot.handlers import generation
    from bot.handlers import telegram_direct_photo_share as direct

    assert "inline_query" in generation.router.resolve_used_update_types()
    token = await sharing.create_photo_intent(123, "cached-file", "banana_2", "CODE")
    bot = SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(username="FixtureBot")))
    query = SimpleNamespace(query=f"sharephoto {token}", from_user=SimpleNamespace(id=321), bot=bot, answer=AsyncMock())
    await direct.answer_direct_photo_share(query)
    query.answer.assert_awaited_once_with(results=[], is_personal=True, cache_time=0)
    query.from_user.id = 123
    await direct.answer_direct_photo_share(query)
    result = query.answer.await_args.kwargs
    assert result["is_personal"] is True and result["cache_time"] == 0
    photo = result["results"][0]
    assert photo.photo_file_id == "cached-file" and photo.caption == "Создано в NEUROMIX"
    button = photo.reply_markup.inline_keyboard[0][0]
    assert button.text == "Повторить"
    assert referral_code_from_start_param(parse_qs(urlparse(button.url).query)["start"][0]) == "CODE"
    query.query = f"sharephoto {token} trailing"
    await direct.answer_direct_photo_share(query)
    assert query.answer.await_args.kwargs["results"] == []


def test_webhook_subscription_preserves_explicit_and_default_events():
    wanted = ["message", "callback_query", "inline_query"]
    current = SimpleNamespace(url="https://example.test/tg", allowed_updates=["message", "chat_join_request"])
    assert sharing.photo_inline_webhook_updates(current, wanted) == [
        "callback_query", "chat_join_request", "inline_query", "message"
    ]
    for default in (None, []):
        current.allowed_updates = default
        assert sharing.photo_inline_webhook_updates(current, wanted) == []
    current.url = ""
    assert sharing.photo_inline_webhook_updates(current, wanted) == sorted(wanted)


@pytest.mark.asyncio
async def test_existing_default_webhook_subscription_includes_inline(local_redis):
    bot = SimpleNamespace(
        id=9,
        get_me=AsyncMock(return_value=SimpleNamespace(username="FixtureBot", supports_inline_queries=True)),
        get_webhook_info=AsyncMock(return_value=SimpleNamespace(url="https://example.test/tg", allowed_updates=[])),
    )
    assert await sharing.direct_share_available(bot)
    bot.get_webhook_info.side_effect = TimeoutError
    assert not await sharing.direct_share_available(bot, fresh=True)
    assert not await sharing.direct_share_available(SimpleNamespace(), fresh=True)
