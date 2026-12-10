import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlencode, urlparse

import pytest

from bot import miniapp
from bot.services import telegram_photo_share as sharing
from bot.services.referral_service import referral_code_from_start_param

TOKEN = "fixture-fake-bot-token"


def signed_data(owner, launch):
    values = {"auth_date": str(int(time.time())), "user": json.dumps({"id": owner}), "start_param": launch}
    check = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
    key = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    values["hash"] = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(values)


@pytest.fixture
def local_redis(monkeypatch):
    entries = {}
    async def put(key, value, ttl_seconds):
        assert ttl_seconds == 600
        entries[key] = value
        return True
    async def getdel(key):
        return entries.pop(key, None)
    monkeypatch.setattr(sharing.redis_service, "set", put)
    monkeypatch.setattr(sharing.redis_service, "get_client", AsyncMock(return_value=SimpleNamespace(getdel=getdel)))


def request(bot, owner, token, launch=None):
    data = {"token": token, "init_data": signed_data(owner, launch or f"sharephoto_{token}")}
    class Request(dict):
        def __init__(self):
            super().__init__()
            self.app = {"bot": bot}
            self.method = "POST"
            self.can_read_body = True
            self.content_type = "application/json"
            self.headers = {}
            self.query = {}
            self.match_info = {}
            self.json = AsyncMock(return_value=data)

    return Request()


@pytest.mark.asyncio
async def test_cached_photo_can_only_be_prepared_once_by_telegram_launch_owner(monkeypatch, local_redis):
    monkeypatch.setattr(miniapp.config, "BOT_TOKEN", TOKEN)
    bot = SimpleNamespace(
        get_me=AsyncMock(return_value=SimpleNamespace(username="FixtureBot")),
        save_prepared_inline_message=AsyncMock(return_value=SimpleNamespace(id="prepared-fixture")),
        send_photo=AsyncMock(side_effect=AssertionError("no direct sends")),
    )
    token = await sharing.create_photo_intent(123, "cached-fixture-file", "banana_2", "ref42")
    wrong_owner = await miniapp.miniapp_prepare_telegram_photo_share(request(bot, 321, token))
    wrong_launch = await miniapp.miniapp_prepare_telegram_photo_share(request(bot, 123, token, "elsewhere"))
    assert [wrong_owner.status, wrong_launch.status] == [404, 403]
    bot.save_prepared_inline_message.assert_not_awaited()
    result = await miniapp.miniapp_prepare_telegram_photo_share(request(bot, 123, token))
    assert result.status == 200 and result.headers["Cache-Control"] == "private, no-store"
    assert json.loads(result.body) == {"ok": True, "message_id": "prepared-fixture"}
    saved = bot.save_prepared_inline_message.await_args.kwargs
    assert saved["user_id"] == 123 and saved["allow_channel_chats"] is True
    photo = saved["result"]
    assert photo.photo_file_id == "cached-fixture-file" and photo.caption == "Создано в NEUROMIX"
    button = photo.reply_markup.inline_keyboard[0][0]
    assert button.text == "Повторить"
    start = parse_qs(urlparse(button.url).query)["start"][0]
    assert start == "repeatphoto_banana_2_ref_REF42"
    assert referral_code_from_start_param(start) == "REF42"
    replay = await miniapp.miniapp_prepare_telegram_photo_share(request(bot, 123, token))
    assert replay.status == 404
    bot.save_prepared_inline_message.assert_awaited_once()
    bot.send_photo.assert_not_awaited()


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
    bot = SimpleNamespace(id=9, get_me=AsyncMock(return_value=SimpleNamespace(username="FixtureBot")))
    callback = SimpleNamespace(message=message, from_user=SimpleNamespace(id=123), bot=bot, data="tps_456", answer=AsyncMock())
    await generation.offer_native_photo_share(callback)
    url = answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].url
    token = parse_qs(urlparse(url).query)["startapp"][0].removeprefix("sharephoto_")
    assert await sharing.consume_photo_intent(123, token) == ("original-post-image", "banana_2", "CODE")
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
