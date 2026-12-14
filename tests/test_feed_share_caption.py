from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot import database
from bot.handlers import generation
from bot.handlers import telegram_photo_channel_share as channel
from bot.keyboards import get_image_result_keyboard


def test_private_result_has_no_share_action_even_if_published():
    for published in (False, True):
        markup = get_image_result_keyboard("https://example.test/image.jpg", "123", published, telegram_photo_model="banana_2")
        assert not any((button.callback_data or "").startswith("tps_") for row in markup.inline_keyboard for button in row)


@pytest.mark.asyncio
async def test_legacy_share_callback_is_retired(monkeypatch):
    owned = AsyncMock()
    monkeypatch.setattr(generation, "_owned_completed_feed_task", owned)
    callback = SimpleNamespace(answer=AsyncMock(), data="tps_123")
    await generation.offer_native_photo_share(callback)
    owned.assert_not_awaited()
    assert "лент" in callback.answer.await_args.args[0].lower()


@pytest.mark.asyncio
async def test_template_uses_runtime_setting(monkeypatch):
    from bot.services import feed_share_caption as captions
    monkeypatch.setattr(database, "get_bot_setting", AsyncMock(return_value="Свой текст"))
    assert await captions.get_share_caption() == "Свой текст"
    assert captions.validate_share_caption("  текст\nещё  ") == "текст\nещё"
    with pytest.raises(ValueError):
        captions.validate_share_caption(" ")


def test_rich_post_arbitrary_text():
    post = channel._rich_photo_post("file", "https://t.me/fixture?start=remix_1", "Мой <текст>\n\nЕщё")
    assert post.blocks[1].text.text == "Мой <текст>"
    assert post.blocks[2].text == "Ещё"
    assert post.blocks[-1].buttons[0].url.endswith("remix_1")


@pytest.mark.asyncio
async def test_public_share_referral_and_private_rejection(monkeypatch):
    from urllib.parse import parse_qs, urlparse

    from bot.handlers import common
    from bot.services import feed_share_caption as captions
    monkeypatch.setattr(common, "get_feed_generation_card", AsyncMock(return_value={"id": 42, "gen_type": "video"}))
    monkeypatch.setattr(common, "increment_feed_share", AsyncMock(return_value={"id": 42, "gen_type": "video"}))
    monkeypatch.setattr(common, "get_or_create_user", AsyncMock(return_value=SimpleNamespace(referral_code="SHARER")))
    monkeypatch.setattr(common, "_bot_username", AsyncMock(return_value="TestBot"))
    monkeypatch.setattr(captions, "get_share_caption", AsyncMock(return_value="Привет & <мир>"))
    cb = SimpleNamespace(data="bfshare:42", from_user=SimpleNamespace(id=123),
        message=SimpleNamespace(chat=SimpleNamespace(type="private", id=123), answer=AsyncMock()),
        bot=SimpleNamespace(), answer=AsyncMock())
    await common.share_feed_with_caption(cb)
    url = cb.message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].url
    assert parse_qs(urlparse(url).query) == {
        "url": ["https://t.me/TestBot?startapp=remix_42_ref_SHARER"], "text": ["Привет & <мир>"],
    }
    cb.message.answer.reset_mock()
    common.increment_feed_share.return_value = None
    await common.share_feed_with_caption(cb)
    cb.message.answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_admin_only_can_change_caption(monkeypatch):
    from bot.handlers import admin
    from bot.services import feed_share_caption as captions
    save = AsyncMock()
    monkeypatch.setattr(captions, "save_share_caption", save)
    monkeypatch.setattr(captions, "get_share_caption", AsyncMock(return_value="Новый текст"))
    monkeypatch.setattr(admin, "is_admin", lambda uid: uid == 1)
    msg = SimpleNamespace(from_user=SimpleNamespace(id=2), chat=SimpleNamespace(type="private", id=1),
                          text="/share_caption set Новый текст", answer=AsyncMock())
    await admin.cmd_share_caption(msg)
    save.assert_not_awaited()
    msg.from_user.id = 1
    await admin.cmd_share_caption(msg)
    save.assert_awaited_once_with("Новый текст", 1)

@pytest.mark.asyncio
async def test_edit_caption_is_private_and_consumes_previous_confirmation(monkeypatch):
    from bot.services import telegram_photo_share as sharing

    old_token = "a" * 32
    draft = {"generation_id": 42, "file_id": "photo", "feed": True,
             "channel_id": -100123, "caption": "Стандартный текст", "layout": "inline"}
    import json
    entries = {
        channel._key(123, "edit", 9): old_token,
        channel._key(123, "send", old_token): json.dumps(draft),
    }

    async def put(key, value, ttl_seconds):
        entries[key] = value
        return True

    async def delete(key):
        entries.pop(key, None)

    monkeypatch.setattr(channel.redis_service, "get", AsyncMock(side_effect=entries.get))
    monkeypatch.setattr(channel.redis_service, "set", put)
    monkeypatch.setattr(channel.redis_service, "delete", delete)
    monkeypatch.setattr(channel, "_public_shareable_media", AsyncMock(return_value={"id": 42, "gen_type": "image"}))
    claim = AsyncMock(return_value=True)
    monkeypatch.setattr(sharing, "claim_photo_share_action", claim)
    reply = SimpleNamespace(message_id=9, from_user=SimpleNamespace(id=1))
    message = SimpleNamespace(from_user=SimpleNamespace(id=123),
        chat=SimpleNamespace(type="private", id=123), bot=SimpleNamespace(id=1),
        reply_to_message=reply, text="Мой текст <3", answer=AsyncMock(), answer_photo=AsyncMock())
    await channel.receive_photo_caption(message)
    assert channel._key(123, "send", old_token) not in entries
    claim.assert_awaited_once_with("channel-post", old_token)
    assert message.answer_photo.await_args.kwargs["caption"] == "Мой текст <3"
    new_token = message.answer_photo.await_args.kwargs["reply_markup"].inline_keyboard[1][0].callback_data.removeprefix("tpchannel_")
    updated = json.loads(entries[channel._key(123, "send", new_token)])
    assert updated == {**draft, "caption": "Мой текст <3"}
    assert channel._key(124, "send", new_token) not in entries

@pytest.mark.asyncio
async def test_old_photo_share_callback_opens_post_workflow_not_plain_link(monkeypatch):
    from bot.handlers import common

    monkeypatch.setattr(common, "get_feed_generation_card", AsyncMock(return_value={"id": 42, "gen_type": "image"}))
    picker = AsyncMock()
    monkeypatch.setattr(channel, "offer_feed_photo_share", picker)
    counter = AsyncMock()
    monkeypatch.setattr(common, "increment_feed_share", counter)
    cb = SimpleNamespace(data="bfshare:42", from_user=SimpleNamespace(id=123),
        message=SimpleNamespace(chat=SimpleNamespace(type="private", id=123), answer=AsyncMock()),
        bot=SimpleNamespace(), answer=AsyncMock())
    await common.share_feed_with_caption(cb)
    picker.assert_awaited_once_with(cb)
    counter.assert_not_awaited()
    cb.message.answer.assert_not_awaited()


@pytest.mark.parametrize("kind,expected", [("image", "start=remix_42"), ("video", "startapp=remix_42")])
def test_native_telegram_caption_percent_decodes_without_form_url_rules(kind, expected):
    from urllib.parse import unquote, urlsplit

    from bot.handlers.common import _feed_telegram_share_url

    caption = "Понравился образ? +\nСоздай свой вариант! & <да>"
    link = _feed_telegram_share_url("FixtureBot", 42, kind, "SHARER", caption)
    parts = dict(part.split("=", 1) for part in urlsplit(link).query.split("&"))
    # Clients that only percent-decode (not unquote_plus) must see real spaces.
    assert unquote(parts["text"]) == caption
    assert "+" not in parts["text"]
    assert unquote(parts["url"]) == f"https://t.me/FixtureBot?{expected}_ref_SHARER"

@pytest.mark.asyncio
async def test_admin_caption_menu_accepts_only_the_current_private_reply(monkeypatch):
    from aiogram import types

    from bot.handlers import admin
    from bot.services import feed_share_caption as captions
    from bot.states import AdminStates

    save = AsyncMock(return_value=True)
    monkeypatch.setattr(captions, "save_share_caption", save)
    monkeypatch.setattr(captions, "get_share_caption", AsyncMock(return_value="Новый\nтекст"))
    monkeypatch.setattr(admin, "is_admin", lambda uid: uid == 1)
    actor = types.User(id=1, is_bot=False, first_name="Admin")
    chat = types.Chat(id=1, type="private")
    bot_actor = types.User(id=9, is_bot=True, first_name="Bot")
    bot = SimpleNamespace(id=9)
    origin = types.Message(message_id=7, chat=chat, date=1, from_user=bot_actor)
    answer = AsyncMock(return_value=SimpleNamespace(message_id=8))
    monkeypatch.setattr(types.Message, "answer", answer)
    callback = SimpleNamespace(message=origin, from_user=actor, answer=AsyncMock())
    state = SimpleNamespace(
        set_state=AsyncMock(), update_data=AsyncMock(), get_data=AsyncMock(return_value={"share_caption_prompt_id": 8}),
        get_state=AsyncMock(return_value=AdminStates.waiting_share_caption.state), clear=AsyncMock(),
    )
    await admin.admin_share_caption(callback)
    assert answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data == "admin_share_caption_edit"
    await admin.edit_admin_share_caption(callback, state)
    state.set_state.assert_awaited_once_with(AdminStates.waiting_share_caption)
    state.update_data.assert_awaited_once_with(share_caption_prompt_id=8)
    assert isinstance(answer.await_args.kwargs["reply_markup"], types.ForceReply)
    reply = SimpleNamespace(
        from_user=actor, chat=chat, bot=bot, answer=AsyncMock(), reply_to_message=origin, text="Новый\nтекст",
    )
    await admin.receive_admin_share_caption(reply, state)
    save.assert_not_awaited()
    reply.reply_to_message = origin.model_copy(update={"message_id": 8})
    await admin.receive_admin_share_caption(reply, state)
    save.assert_awaited_once_with("Новый\nтекст", 1)
    state.clear.assert_awaited_once()
    assert "сохранён" in reply.answer.await_args.args[0]
