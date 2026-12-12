import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot.services import telegram_photo_repeat_links as links
from bot.services import telegram_photo_share as sharing
from bot.services.referral_service import referral_code_from_start_param

REPEAT_TOKEN = "4123" * 8


def test_no_hidden_model_or_unmatched_attribution():
    assert not sharing.repeat_model("banana_3")
    assert not referral_code_from_start_param("repeatphoto_banana_3_ref_VALID")
    assert not referral_code_from_start_param("repeatphoto_banana_2_ref_BAD!")


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["sent", "rejected", "timeout", "without_rich_content"])
async def test_photo_is_published_to_chosen_channel_with_repeat_inside_post_only_after_confirmation(
    monkeypatch, outcome,
):
    from aiogram import Bot, methods, types
    from aiogram.exceptions import TelegramBadRequest

    from bot.handlers import generation
    from bot.handlers import telegram_photo_channel_share as channel_share

    task = SimpleNamespace(
        id=456, user_id=12, type="image", status="completed", model="banana_2", preset_id="",
        result_url="https://example.test/output.jpg", request_data='{"prompt":"hidden"}', aspect_ratio="9:16",
    )
    issue = AsyncMock(return_value=REPEAT_TOKEN)
    revoke = AsyncMock()
    monkeypatch.setattr(channel_share, "issue_photo_repeat_link", issue)
    monkeypatch.setattr(channel_share, "revoke_photo_repeat_link", revoke)
    owned = AsyncMock(return_value=(task, None))
    monkeypatch.setattr(generation, "_owned_completed_feed_task", owned)

    entries = {}
    async def put(key, value, ttl_seconds):
        assert ttl_seconds == 600
        entries[key] = value
        return True

    async def get(key):
        return entries.get(key)

    async def drop(key):
        return entries.pop(key, None) is not None

    monkeypatch.setattr(sharing.redis_service, "set", put)
    monkeypatch.setattr(sharing.redis_service, "get", get)
    monkeypatch.setattr(sharing.redis_service, "delete", drop)
    claim = AsyncMock(return_value=True)
    monkeypatch.setattr(sharing, "claim_photo_share_action", claim)

    answer = AsyncMock()
    monkeypatch.setattr(types.Message, "answer", answer)
    private_chat = types.Chat(id=123, type="private")
    bot_user = types.User(id=9, is_bot=True, first_name="Fixture")
    owner = types.User(id=123, is_bot=False, first_name="Author")
    channel_id = -1001234567890
    message = types.Message(
        message_id=1, date=int(time.time()), chat=private_chat,
        from_user=bot_user,
        photo=[types.PhotoSize(file_id="small", file_unique_id="s", width=128, height=128),
               types.PhotoSize(file_id="original-post-image", file_unique_id="p", width=768, height=768)],
        reply_markup=types.InlineKeyboardMarkup(inline_keyboard=[[
            types.InlineKeyboardButton(text="Поделиться", callback_data="tps_456")
        ]]),
    )
    bot = SimpleNamespace(
        id=9, get_me=AsyncMock(return_value=SimpleNamespace(username="FixtureBot", supports_inline_queries=False)),
        get_chat_member=AsyncMock(return_value=SimpleNamespace(status="administrator", can_post_messages=True)),
        get_chat=AsyncMock(return_value=SimpleNamespace(id=channel_id, title="Test channel", type="channel")),
        send_photo=AsyncMock(), send_rich_message=AsyncMock(),
    )
    callback = SimpleNamespace(message=message, from_user=owner, bot=bot, data="tps_456", answer=AsyncMock())
    await generation.offer_native_photo_share(callback)
    request = answer.await_args.kwargs["reply_markup"].keyboard[0][0].request_chat
    assert request.chat_is_channel and request.bot_is_member
    owned.assert_awaited_once_with(callback, "456")
    issue.assert_not_awaited()
    bot.send_photo.assert_not_awaited()
    bot.send_rich_message.assert_not_awaited()

    other = types.User(id=321, is_bot=False, first_name="Other")
    answer.reset_mock()
    await generation.offer_native_photo_share(SimpleNamespace(
        message=message, from_user=other, bot=bot, data="tps_456", answer=AsyncMock(),
    ))
    answer.assert_not_awaited()

    selection = SimpleNamespace(
        chat=private_chat, from_user=owner, bot=bot,
        chat_shared=types.ChatShared(request_id=request.request_id, chat_id=channel_id),
        answer=AsyncMock(), answer_photo=AsyncMock(),
    )
    await channel_share.channel_selected(selection)
    selection.answer_photo.assert_awaited_once()
    preview_markup = selection.answer_photo.await_args.kwargs["reply_markup"]
    button = preview_markup.inline_keyboard[0][0]
    assert button.text == "Опубликовать" and button.url is None
    bot.send_photo.assert_not_awaited()
    bot.send_rich_message.assert_not_awaited()

    preview = message.model_copy(update={"reply_markup": preview_markup})
    confirm = SimpleNamespace(message=preview, from_user=owner, bot=bot, data=button.callback_data, answer=AsyncMock())

    # If publishing rights disappear between preview and confirm, no post is sent.
    bot.get_chat_member.return_value = SimpleNamespace(status="administrator", can_post_messages=False)
    await channel_share.publish_photo_channel_post(confirm)
    bot.send_photo.assert_not_awaited()
    bot.send_rich_message.assert_not_awaited()
    issue.assert_not_awaited()

    bot.get_chat_member.return_value.can_post_messages = True
    if outcome == "rejected":
        bot.send_rich_message.side_effect = TelegramBadRequest(methods.GetMe(), "mock rejection")
    elif outcome == "timeout":
        bot.send_rich_message.side_effect = TimeoutError()
    else:
        bot.send_rich_message.return_value = SimpleNamespace(
            rich_message=object() if outcome == "sent" else None,
        )
    answer.reset_mock()
    await channel_share.publish_photo_channel_post(confirm)
    await channel_share.publish_photo_channel_post(confirm)
    bot.send_photo.assert_not_awaited()
    bot.send_rich_message.assert_awaited_once()
    issue.assert_awaited_once_with(456, 12)
    params = bot.send_rich_message.await_args.kwargs
    assert "reply_markup" not in params
    method = methods.SendRichMessage(**params)
    assert method.__api_method__ == "sendRichMessage"
    assert method.chat_id == channel_id and method.allow_paid_broadcast is False
    offline_bot = Bot("9:fixture")
    wire = offline_bot.session.prepare_value(method.rich_message, bot=offline_bot, files={})
    blocks = json.loads(wire)["blocks"]
    assert [block["type"] for block in blocks] == ["photo", "paragraph", "paragraph", "paragraph", "buttons"]
    assert blocks[0]["photo"]["media"] == "original-post-image"
    assert blocks[1]["text"]["text"] == "🔖 ПОВТОРИ"
    assert blocks[-1]["align"] == "center"
    assert blocks[-1]["buttons"] == [{
        "text": "💫 Повторить ↗", "style": "danger",
        "url": "https://t.me/FixtureBot?start=sharedphoto_" + REPEAT_TOKEN,
    }]
    assert "private author" not in repr(blocks) and "hidden" not in repr(blocks)
    status = answer.await_args.args[0]
    if outcome == "rejected":
        revoke.assert_awaited_once_with(REPEAT_TOKEN, 123)
        assert "Telegram отклонил пост" in status
    else:
        revoke.assert_not_awaited()
        assert {
            "sent": "внутри поста под подписью",
            "timeout": "Сначала проверьте канал",
            "without_rich_content": "не подтвердил формат",
        }[outcome] in status
    assert "inline_query" not in generation.router.resolve_used_update_types()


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


def test_channel_sharing_does_not_depend_on_botfather_inline_setting():
    assert sharing.photo_share_available(SimpleNamespace(id=9))
    assert not sharing.photo_share_available(SimpleNamespace())


@pytest.mark.asyncio
async def test_exact_photo_link_and_referral_survive_redis_expiry_and_revoke(monkeypatch, tmp_path, caplog):
    from aiogram.fsm.context import FSMContext
    from aiogram.fsm.storage.base import StorageKey
    from aiogram.fsm.storage.memory import MemoryStorage

    from bot import database
    from bot.handlers import common, generation
    from bot.services import referral_service

    monkeypatch.setattr(database, "DATABASE_PATH", str(tmp_path / "share.sqlite"))
    await database.init_db()
    owner = await database.get_or_create_user(123)
    viewer = await database.get_or_create_user(321)
    async with database.db_backend.connect() as conn:
        for i, status in ((1, "completed"), (2, "completed"), (3, "pending")):
            await conn.execute("""
                INSERT INTO generation_tasks (id,user_id,task_id,type,preset_id,model,status,result_url,request_data)
                VALUES (?, ?, ?, 'image', 'new', 'banana_2', ?, ?, ?)
            """, (i, owner.id, f"img_fixture_{i}", status, f"https://example.test/{i}.jpg",
                  json.dumps({"img_ratio": "9:16", "img_quality": "4K",
                              "prompt": f"private author prompt {i}",
                              "reference_images": ["https://example.test/owner-source.jpg"]})))
        await conn.commit()

    assert await links.issue_photo_repeat_link(2, viewer.id) is None
    assert await links.issue_photo_repeat_link(3, owner.id) is None
    token = await links.issue_photo_repeat_link(2, owner.id)
    assert token and len(links.START_PREFIX + token) <= 64
    storage = MemoryStorage()
    state = FSMContext(storage, StorageKey(bot_id=9, chat_id=321, user_id=321))
    await state.update_data(unrelated_flow=True)
    message = SimpleNamespace(
        text=f"/start {links.START_PREFIX}{token}",
        chat=SimpleNamespace(type="private"),
        from_user=SimpleNamespace(id=321, username="fixture"),
        answer=AsyncMock(),
    )
    referral = AsyncMock(return_value=SimpleNamespace(attached=False))
    monkeypatch.setattr(referral_service, "process_referral_click", referral)
    monkeypatch.setattr(common, "_sync_telegram_profile", AsyncMock())
    monkeypatch.setattr(generation, "_resolve_repeat_image_unit_cost", AsyncMock(return_value=11))
    debit = AsyncMock(return_value=True)
    monkeypatch.setattr(generation, "deduct_credits", debit)
    await generation.cmd_start_interrupt(message, state, private_chat_evidence_recorded_for=321)
    referral.assert_awaited_once_with(321, owner.referral_code, source="start", start_param=owner.referral_code)
    data = await state.get_data()
    assert data["repeat_source_task_id"] == "2"
    assert (data["img_service"], data["img_ratio"], data["img_quality"]) == ("banana_2", "9:16", "4K")
    assert data["reference_images"] == [] and data["repeat_prompt_hidden"] is True
    assert "private author prompt" not in repr(data) and "unrelated_flow" not in data
    text = message.answer.await_args.args[0]
    assert "Скрыт автором" in text and "private author prompt" not in text and "owner-source" not in text
    assert token not in caplog.text
    markup = message.answer.await_args.kwargs["reply_markup"]
    run_button = next(button for row in markup.inline_keyboard for button in row if button.callback_data == "repeat_run_2")
    debit.assert_not_awaited()

    # Explicit repeat keeps the exact source's private recipe, never its media.
    monkeypatch.setattr(sharing, "claim_photo_repeat_launch", AsyncMock(return_value=True))
    monkeypatch.setattr(generation, "check_can_afford", AsyncMock(return_value=True))
    launch = AsyncMock(return_value={"status": "queued", "task_id": "img_new"})
    monkeypatch.setattr(generation, "_start_image_generation_task", launch)
    progress = SimpleNamespace(delete=AsyncMock())
    message.answer.return_value = progress
    callback = SimpleNamespace(
        data=run_button.callback_data, from_user=message.from_user, message=message, answer=AsyncMock(),
    )
    await generation.run_repeat_image_generation(callback, state)
    launch.assert_awaited_once()
    values = launch.await_args.kwargs
    assert values["prompt"] == "private author prompt 2" and values["parent_generation_id"] == 2
    assert values["private_recipe"] and values["reference_images"] == values["private_repeat_reference_images"] == []
    debit.assert_awaited_once_with(321, 11)
    debit.reset_mock()
    await generation.cmd_start_interrupt(message, state, private_chat_evidence_recorded_for=321)

    # Revocation must also stop a viewer who already opened the screen.
    assert not await links.revoke_photo_repeat_link(token, 321)
    assert await links.revoke_photo_repeat_link(token, 123)
    assert await links.resolve_photo_repeat_link(token) is None
    callback = SimpleNamespace(data=run_button.callback_data, from_user=message.from_user, answer=AsyncMock())
    await generation.run_repeat_image_generation(callback, state)
    callback.answer.assert_awaited_once_with(links.UNAVAILABLE, show_alert=True)
    debit.assert_not_awaited()
    referral.reset_mock()
    await generation.cmd_start_interrupt(message, state, private_chat_evidence_recorded_for=321)
    message.answer.assert_awaited_with(links.UNAVAILABLE)
    referral.assert_not_awaited()

@pytest.mark.asyncio
async def test_photo_repeat_launch_claim_is_single_use(monkeypatch):
    client = SimpleNamespace(set=AsyncMock(side_effect=[True, None]))
    monkeypatch.setattr(sharing.redis_service, "get_client", AsyncMock(return_value=client))
    assert await sharing.claim_photo_repeat_launch(REPEAT_TOKEN)
    assert not await sharing.claim_photo_repeat_launch(REPEAT_TOKEN)
    assert client.set.await_args.kwargs == {"nx": True, "ex": 3600}


@pytest.mark.asyncio
async def test_quick_confirmation_has_a_distinct_route_from_the_repeat_form():
    from bot.handlers import generation

    handlers = generation.router.callback_query.handlers
    form = next(h for h in handlers if h.callback is generation.run_repeat_image_generation)
    quick = next(h for h in handlers if h.callback is generation.quick_repeat_image_confirm)
    regular = SimpleNamespace(data="repeat_run_42")
    confirmation = SimpleNamespace(data="repeat_run_confirm_42")
    assert (await form.check(regular))[0]
    assert not (await form.check(confirmation))[0]
    assert (await quick.check(confirmation))[0]


@pytest.mark.asyncio
async def test_unpublished_foreign_result_is_not_billable_from_the_legacy_confirmation(monkeypatch):
    from bot.handlers import generation

    task = SimpleNamespace(
        id=42, type="image", user_id=8, model="banana_pro", request_data="{}", is_public_feed=False,
    )
    monkeypatch.setattr(generation, "_resolve_repeat_image_task", AsyncMock(return_value=("fixture", task)))
    monkeypatch.setattr(generation, "get_or_create_user", AsyncMock(return_value=SimpleNamespace(id=7)))
    debit = AsyncMock()
    submit = AsyncMock()
    monkeypatch.setattr(generation, "deduct_credits", debit)
    monkeypatch.setattr(generation, "_start_image_generation_task", submit)
    callback = SimpleNamespace(
        data="repeat_run_confirm_fixture", from_user=SimpleNamespace(id=101), answer=AsyncMock(),
    )
    await generation.quick_repeat_image_confirm(callback, SimpleNamespace())
    callback.answer.assert_awaited_once_with("Не удалось открыть повтор.", show_alert=True)
    debit.assert_not_awaited()
    submit.assert_not_awaited()
