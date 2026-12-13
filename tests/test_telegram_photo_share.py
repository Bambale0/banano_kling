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
@pytest.mark.parametrize("entry_callback", ["tpf_456", "bfshare:456", "tpfp_456"])
@pytest.mark.parametrize("media_kind", ["photo", "video"])
@pytest.mark.parametrize("layout,outcome", [("rich", "sent"), ("rich", "rejected"), ("rich", "timeout"), ("rich", "without_rich_content"), ("inline", "sent"), ("inline", "rejected"), ("inline", "timeout"), ("caption", "sent"), ("caption", "timeout")])
async def test_photo_is_published_to_chosen_channel_with_repeat_inside_post_only_after_confirmation(
    monkeypatch, layout, outcome, entry_callback, media_kind,
):
    from aiogram import Bot, methods, types
    from aiogram.exceptions import TelegramBadRequest

    from bot.handlers import generation
    from bot.handlers import telegram_photo_channel_share as channel_share

    is_video = media_kind == "video"
    file_id = "original-post-video" if is_video else "original-post-image"
    public = AsyncMock(return_value={"id": 456, "gen_type": "video" if is_video else "image",
                                    "model": "happywan" if is_video else "banana_2"})
    monkeypatch.setattr(channel_share, "get_feed_generation_card", public)
    profile_card = dict(public.return_value, publication_scope="profile", is_mine=True, is_profile_visible=True)
    profile = AsyncMock(return_value=profile_card)
    monkeypatch.setattr(channel_share, "get_profile_generation_card", profile)
    monkeypatch.setattr(channel_share, "get_or_create_user", AsyncMock(return_value=SimpleNamespace(id=42, referral_code="SHARER")))
    monkeypatch.setattr(channel_share, "get_share_caption", AsyncMock(return_value=channel_share.CAPTION))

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
        photo=None if is_video else [
            types.PhotoSize(file_id="small", file_unique_id="s", width=128, height=128),
            types.PhotoSize(file_id=file_id, file_unique_id="p", width=768, height=768),
        ],
        video=types.Video(file_id=file_id, file_unique_id="v", width=720, height=1280, duration=5) if is_video else None,
        reply_markup=types.InlineKeyboardMarkup(inline_keyboard=[[
            types.InlineKeyboardButton(text="Поделиться", callback_data=entry_callback)
        ]]),
    )
    bot = SimpleNamespace(
        id=9, get_me=AsyncMock(return_value=SimpleNamespace(username="FixtureBot", supports_inline_queries=False)),
        get_chat_member=AsyncMock(return_value=SimpleNamespace(status="administrator", can_post_messages=True)),
        get_chat=AsyncMock(return_value=SimpleNamespace(id=channel_id, title="Test channel", type="channel")),
        send_photo=AsyncMock(), send_video=AsyncMock(), send_rich_message=AsyncMock(),
    )
    message.as_(bot)
    native_sender = bot.send_video if is_video else bot.send_photo
    other_sender = bot.send_photo if is_video else bot.send_video
    callback = SimpleNamespace(message=message, from_user=owner, bot=bot, data=entry_callback, answer=AsyncMock())
    await channel_share.offer_feed_photo_share(callback)
    if entry_callback.startswith("tpfp_"):
        public.assert_not_awaited()
        profile.assert_awaited_once_with("456", viewer_user_id=42)
    format_markup = answer.await_args.kwargs["reply_markup"]
    assert [row[0].text for row in format_markup.inline_keyboard] == ["С кнопкой под постом", "Без кнопки под постом"]
    selected_format = format_markup.inline_keyboard[int(layout != "inline")][0]
    choose = SimpleNamespace(
        message=message.model_copy(update={"reply_markup": format_markup}), from_user=owner,
        bot=bot, data=selected_format.callback_data, answer=AsyncMock(),
    )
    await channel_share.select_share_format(choose)
    request = answer.await_args.kwargs["reply_markup"].keyboard[0][0].request_chat
    if layout == "caption":
        # Already selected drafts keep their previously previewed layout.
        key = channel_share._key(owner.id, "pick", request.request_id)
        entries[key] = json.dumps({**json.loads(entries[key]), "layout": "caption"})

    assert request.chat_is_channel and request.bot_is_member
    native_sender.assert_not_awaited()
    bot.send_rich_message.assert_not_awaited()

    other = types.User(id=321, is_bot=False, first_name="Other")
    answer.reset_mock()
    await channel_share.offer_feed_photo_share(SimpleNamespace(
        message=message, from_user=other, bot=bot, data=entry_callback, answer=AsyncMock(),
    ))
    answer.assert_not_awaited()

    selection = SimpleNamespace(
        chat=private_chat, from_user=owner, bot=bot,
        chat_shared=types.ChatShared(request_id=request.request_id, chat_id=channel_id),
        answer=AsyncMock(), answer_photo=AsyncMock(), answer_video=AsyncMock(),
    )
    preview_sender = selection.answer_video if is_video else selection.answer_photo
    await channel_share.channel_selected(selection)
    preview_sender.assert_awaited_once()
    await channel_share.channel_selected(selection)
    preview_sender.assert_awaited_once()
    preview_markup = preview_sender.await_args.kwargs["reply_markup"]
    destinations = [b for row in preview_markup.inline_keyboard for b in row
                    if (b.callback_data or "").startswith(("tplayout_app_", "tplayout_bot_"))]
    assert len(destinations) == (0 if is_video else 2)
    if not is_video:
        assert destinations[0].text == "✅ Повтор в Mini App"
    button = preview_markup.inline_keyboard[1][0]
    if is_video:
        assert (preview_sender.await_args.kwargs["width"], preview_sender.await_args.kwargs["height"]) == (720, 1280)
    assert button.text == "Опубликовать" and button.url is None
    native_sender.assert_not_awaited()
    bot.send_rich_message.assert_not_awaited()

    options = {b.callback_data.split("_")[1]: b for row in preview_markup.inline_keyboard for b in row
               if (b.callback_data or "").startswith("tplayout_")}
    expected_formats = {"rich", "inline"}
    assert set(options) == (expected_formats if is_video else expected_formats | {"app", "bot"})
    if layout == "caption":
        preview_caption = preview_sender.await_args.kwargs
        assert preview_caption["caption_entities"][0].type == "text_link"
        assert preview_caption["caption"].endswith("💫 Повторить ↗")
    if layout == "inline":
        switch = SimpleNamespace(message=message.model_copy(update={"reply_markup": preview_markup}),
                                 from_user=owner, bot=bot, data=options["rich"].callback_data, answer=AsyncMock())
        monkeypatch.setattr(types.Message, "answer_video" if is_video else "answer_photo", preview_sender)
        old_token = button.callback_data.removeprefix("tpchannel_")
        claim.return_value = False
        await channel_share.select_photo_layout(switch)
        assert preview_sender.await_count == 1
        assert channel_share._key(owner.id, "send", old_token) in entries
        claim.return_value = True
        await channel_share.select_photo_layout(switch)
        assert channel_share._key(owner.id, "send", old_token) not in entries
        preview_markup = preview_sender.await_args.kwargs["reply_markup"]
        assert preview_sender.await_args.kwargs["caption"] == channel_share.CAPTION
        assert any(b.text == "✅ Розовая кнопка внутри" for row in preview_markup.inline_keyboard for b in row)
        switch.message = message.model_copy(update={"reply_markup": preview_markup})
        switch.data = next(b.callback_data for row in preview_markup.inline_keyboard for b in row if b.text == "Кнопка под постом")
        await channel_share.select_photo_layout(switch)
        preview_markup = preview_sender.await_args.kwargs["reply_markup"]
        assert preview_sender.await_args.kwargs["caption"] == channel_share.CAPTION
        button = preview_markup.inline_keyboard[1][0]

    # Exercise both layouts with a bot destination for a profile photo.
    use_bot = not is_video and entry_callback.startswith("tpfp_") and outcome == "sent"
    if use_bot:
        choice = next(b for row in preview_markup.inline_keyboard for b in row
                      if (b.callback_data or "").startswith("tplayout_bot_"))
        old_token = button.callback_data.removeprefix("tpchannel_")
        switch = SimpleNamespace(
            message=message.model_copy(update={"reply_markup": preview_markup}), from_user=owner,
            bot=bot, data=choice.callback_data, answer=AsyncMock(),
        )
        monkeypatch.setattr(types.Message, "answer_photo", preview_sender)
        await channel_share.select_photo_layout(switch)
        assert channel_share._key(owner.id, "send", old_token) not in entries
        preview_markup = preview_sender.await_args.kwargs["reply_markup"]
        assert any(b.text == "✅ Повтор в боте" for row in preview_markup.inline_keyboard for b in row)
        button = preview_markup.inline_keyboard[1][0]
    target = ("https://t.me/FixtureBot?start=photoremix_456_ref_SHARER" if use_bot
              else "https://t.me/FixtureBot?startapp=remix_456_ref_SHARER")
    if is_video:
        # Even a stale draft cannot publish a video with a text-bot repeat.
        key = channel_share._key(owner.id, "send", button.callback_data.removeprefix("tpchannel_"))
        entries[key] = json.dumps({**json.loads(entries[key]), "repeat_surface": "bot"})
    preview = message.model_copy(update={"reply_markup": preview_markup})
    confirm = SimpleNamespace(message=preview, from_user=owner, bot=bot, data=button.callback_data, answer=AsyncMock())

    # If publishing rights disappear between preview and confirm, no post is sent.
    bot.get_chat_member.return_value = SimpleNamespace(status="administrator", can_post_messages=False)
    await channel_share.publish_photo_channel_post(confirm)
    native_sender.assert_not_awaited()
    bot.send_rich_message.assert_not_awaited()

    bot.get_chat_member.return_value.can_post_messages = True
    # Publication scope and media kind are revalidated at the actual send.
    source = profile if entry_callback.startswith("tpfp_") else public
    original_card = source.return_value
    source.return_value = None
    await channel_share.publish_photo_channel_post(confirm)
    bot.send_rich_message.assert_not_awaited()
    source.return_value = {**original_card, "gen_type": "image" if is_video else "video"}
    await channel_share.publish_photo_channel_post(confirm)
    native_sender.assert_not_awaited()
    bot.send_rich_message.assert_not_awaited()
    source.return_value = original_card
    sender = native_sender if layout in {"caption", "inline"} else bot.send_rich_message
    if outcome == "rejected":
        sender.side_effect = TelegramBadRequest(methods.GetMe(), "mock rejection")
    elif outcome == "timeout":
        sender.side_effect = TimeoutError()
    else:
        sender.return_value = SimpleNamespace(
            rich_message=object() if outcome == "sent" else None,
        )
    answer.reset_mock()
    await channel_share.publish_photo_channel_post(confirm)
    await channel_share.publish_photo_channel_post(confirm)
    other_sender.assert_not_awaited()
    if layout == "caption":
        bot.send_rich_message.assert_not_awaited()
        native_sender.assert_awaited_once()
        params = native_sender.await_args.kwargs
        method = (methods.SendVideo if is_video else methods.SendPhoto)(**params)
        assert method.chat_id == channel_id and getattr(method, media_kind) == file_id
        if is_video:
            assert (method.width, method.height) == (720, 1280)
        assert method.reply_markup is None and method.allow_paid_broadcast is False
        assert method.caption.startswith(channel_share.CAPTION)
        entity, = method.caption_entities
        assert entity.type == "text_link" and entity.url == target
        raw = method.caption.encode("utf-16-le")
        assert raw[2 * entity.offset:2 * (entity.offset + entity.length)].decode("utf-16-le") == "💫 Повторить ↗"
        assert ("в подписи" if outcome == "sent" else "Сначала проверьте канал") in answer.await_args.args[0]
        return
    if layout == "inline":
        bot.send_rich_message.assert_not_awaited()
        native_sender.assert_awaited_once()
        params = native_sender.await_args.kwargs
        method = (methods.SendVideo if is_video else methods.SendPhoto)(**params)
        assert method.chat_id == channel_id and getattr(method, media_kind) == file_id
        if is_video:
            assert (method.width, method.height) == (720, 1280)
        assert method.caption == channel_share.CAPTION and method.parse_mode is None
        repeat = method.reply_markup.inline_keyboard[0][0]
        assert repeat.style == "danger" and repeat.text == "💫 Повторить ↗"
        assert repeat.url == target
        assert {"sent": "под постом", "rejected": "Telegram отклонил пост",
                "timeout": "Сначала проверьте канал"}[outcome] in answer.await_args.args[0]
        return
    native_sender.assert_not_awaited()
    bot.send_rich_message.assert_awaited_once()
    params = bot.send_rich_message.await_args.kwargs
    assert "reply_markup" not in params
    method = methods.SendRichMessage(**params)
    assert method.__api_method__ == "sendRichMessage"
    assert method.chat_id == channel_id and method.allow_paid_broadcast is False
    offline_bot = Bot("9:fixture")
    wire = offline_bot.session.prepare_value(method.rich_message, bot=offline_bot, files={})
    blocks = json.loads(wire)["blocks"]
    assert [block["type"] for block in blocks] == [media_kind, "paragraph", "paragraph", "paragraph", "buttons"]
    assert blocks[0][media_kind]["media"] == file_id
    if is_video:
        assert (blocks[0]["video"]["width"], blocks[0]["video"]["height"]) == (720, 1280)
    assert blocks[1]["text"]["text"] == "🔖 ПОВТОРИ"
    assert blocks[-1]["align"] == "center"
    assert blocks[-1]["buttons"] == [{
        "text": "💫 Повторить ↗", "style": "danger",
        "url": target,
    }]
    assert "private author" not in repr(blocks) and "hidden" not in repr(blocks)
    status = answer.await_args.args[0]
    if outcome == "rejected":
        assert "Telegram отклонил пост" in status
    else:
        assert {
            "sent": "внутри поста под подписью",
            "timeout": "Сначала проверьте канал",
            "without_rich_content": "не подтвердил формат",
        }[outcome] in status
    assert "inline_query" not in generation.router.resolve_used_update_types()


def test_result_keyboard_never_offers_feed_share():
    from bot.handlers.publication_scope_compat import get_image_result_keyboard_scoped

    def share_buttons(**options):
        markup = get_image_result_keyboard_scoped("https://example.test/generated.jpg", task_id="456", **options)
        return [button.callback_data for row in markup.inline_keyboard for button in row
                if (button.callback_data or "").startswith("tps_")]

    assert share_buttons() == []  # Document, URL fallback or no specific Photo delivery.
    assert share_buttons(telegram_photo_model="banana_3") == []
    assert share_buttons(telegram_photo_model="nano-banana-2-lite") == []
    assert share_buttons(telegram_photo_model="banana_2") == []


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


@pytest.mark.asyncio
@pytest.mark.parametrize("changes", [
    {"is_mine": False}, {"is_profile_visible": False}, {"publication_scope": "private"},
    {"feed_blurred": True}, {"model": "banana_3"}, {"gen_type": "audio"},
])
async def test_profile_channel_draft_rechecks_owner_and_current_visibility(monkeypatch, changes):
    from bot.handlers import telegram_photo_channel_share as channel_share

    card = {
        "id": 456, "publication_scope": "profile", "is_profile_visible": True,
        "is_mine": True, "gen_type": "image", "model": "banana_2", **changes,
    }
    get_card = AsyncMock(return_value=card)
    monkeypatch.setattr(channel_share, "get_profile_generation_card", get_card)
    assert await channel_share._live_draft_card({
        "generation_id": 456, "media_kind": "photo", "profile_owner_user_id": 42,
    }) is None
    get_card.assert_awaited_once_with(456, viewer_user_id=42)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["image", "video"])
@pytest.mark.parametrize("is_mine", [True, False])
async def test_profile_card_has_reusable_share_actions_only_for_its_owner(monkeypatch, kind, is_mine):
    from bot.handlers import common

    monkeypatch.setattr(common, "_bot_username", AsyncMock(return_value="FixtureBot"))
    monkeypatch.setattr(common, "get_or_create_user", AsyncMock(return_value=SimpleNamespace(referral_code="OWNER")))
    markup = await common._build_feed_keyboard(
        bot=object(),
        card={"id": 456, "gen_type": kind, "model": "banana_2", "publication_scope": "profile", "is_mine": is_mine},
        index=0, total=1, photo_index=0, photos_count=1,
        source_code="m", profile_code="OWNER", viewer_telegram_id=123,
    )
    buttons = {button.text: button for row in markup.inline_keyboard for button in row}
    if is_mine:
        assert buttons["Поделиться"].callback_data == "tpfp_456"
        assert buttons["Поделиться"].url is None
    else:
        assert "Поделиться" not in buttons
    assert "Отправить ссылку (без кнопки)" not in buttons


@pytest.mark.asyncio
@pytest.mark.parametrize("scope,kind,available", [
    ("profile", "image", True), ("feed", "image", True),
    ("profile", "video", False), ("private", "image", False),
])
async def test_bot_photo_link_opens_setup_without_author_media_or_prompt(monkeypatch, scope, kind, available):
    from bot.handlers import common, generation

    card = {"publication_scope": scope, "gen_type": kind, "model": "banana_2"}
    fetch = AsyncMock(return_value=card)
    task = SimpleNamespace(id=456, type=kind, status="completed", is_public_feed=scope == "feed",
                           is_profile_visible=scope == "profile")
    monkeypatch.setattr(common, "get_profile_generation_card", fetch)
    monkeypatch.setattr(common, "get_task_by_id", AsyncMock(return_value=task))
    restore, show = AsyncMock(return_value=(True, None)), AsyncMock()
    monkeypatch.setattr(generation, "_restore_image_task_to_state", restore)
    monkeypatch.setattr(generation, "_show_repeat_image_screen", show)
    message = SimpleNamespace(chat=SimpleNamespace(type="private"), answer=AsyncMock(), answer_photo=AsyncMock())
    state = object()
    await common._open_shared_profile_photo_repeat(message, state, SimpleNamespace(id=77), "456")
    fetch.assert_awaited_once_with("456", viewer_user_id=77, include_unavailable=True)
    message.answer_photo.assert_not_awaited()
    if available:
        restore.assert_awaited_once_with(task, state, include_references=False, repeat_source_task_id="456", hide_prompt=True)
        show.assert_awaited_once_with(message, state)
        message.answer.assert_not_awaited()
    else:
        restore.assert_not_awaited()
        show.assert_not_awaited()
        assert "недоступен" in message.answer.await_args.args[0]


def test_photo_bot_deep_link_attributes_to_publisher():
    from bot.miniapp_links import profile_photo_repeat_bot_link

    url = profile_photo_repeat_bot_link("FixtureBot", 456, "sharer")
    assert url == "https://t.me/FixtureBot?start=photoremix_456_ref_SHARER"
    assert referral_code_from_start_param(url.split("?start=")[1]) == "SHARER"


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["image", "video"])
async def test_owned_post_entry_resolves_only_published_result(monkeypatch, kind):
    from bot.handlers import telegram_photo_channel_share as channel_share

    card = {
        "id": 456, "gen_type": kind, "is_mine": True, "is_profile_visible": True,
        "publication_scope": "profile", "result_url": "https://example.test/actual-media",
        "preview_url": "https://example.test/cover.jpg",
        "reference_images": ["https://example.test/private.jpg"],
    }
    source = AsyncMock(return_value=card)
    monkeypatch.setattr(channel_share, "get_profile_generation_card", source)
    monkeypatch.setattr(channel_share, "get_or_create_user", AsyncMock(return_value=SimpleNamespace(id=42)))
    offer = AsyncMock(return_value=True)
    monkeypatch.setattr(channel_share, "offer_share_format", offer)
    private = SimpleNamespace(chat=SimpleNamespace(type="private", id=123))
    assert await channel_share.offer_owned_publication_share(private, 123, "456")
    offer.assert_awaited_once_with(
        private, 123, 456, card["result_url"],
        media_kind="photo" if kind == "image" else "video", profile_owner_user_id=42,
    )
    offer.reset_mock()
    for change in ({"feed_blurred": True}, {"is_mine": False}, {"result_url": ""}):
        source.return_value = {**card, **change}
        assert not await channel_share.offer_owned_publication_share(private, 123, "456")
    assert not await channel_share.offer_owned_publication_share(private, 321, "456")
    offer.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["photo", "video"])
@pytest.mark.parametrize("outcome", ["sent", "too_large", "rejected"])
async def test_managed_result_preview_uploads_file_before_arming_publish(monkeypatch, tmp_path, kind, outcome):
    from aiogram import methods, types
    from aiogram.exceptions import TelegramBadRequest

    from bot.handlers import telegram_photo_channel_share as channel_share

    result_path = tmp_path / ("image.jpg" if kind == "photo" else "video.mp4")
    result_path.write_bytes(b"fixture")
    result_url = "/uploads/feed/" + result_path.name
    monkeypatch.setattr(channel_share.media_storage, "local_upload_path", lambda _rel: result_path)
    monkeypatch.setattr(channel_share.media_storage, "materialize_upload", lambda _rel: str(result_path))
    if outcome == "too_large":
        monkeypatch.setattr(channel_share, "max_inline_video_bytes", lambda: 1)
        monkeypatch.setattr(channel_share, "TELEGRAM_PHOTO_MAX_BYTES", 1)
    stored = {}
    async def put(key, value, ttl_seconds):
        stored[key] = json.loads(value)
        return True

    put_draft = AsyncMock(side_effect=put)
    delete_draft = AsyncMock()
    monkeypatch.setattr(channel_share.redis_service, "set", put_draft)
    monkeypatch.setattr(channel_share.redis_service, "delete", delete_draft)
    monkeypatch.setattr(channel_share, "_repeat_url", AsyncMock(return_value="https://t.me/FixtureBot?startapp=remix_456"))
    key = channel_share._key(123, "send", REPEAT_TOKEN)

    async def show_publish_keyboard(reply_markup):
        assert stored[key]["file_id"] == "telegram-media-id"
        assert any(b.text == "Опубликовать" for row in reply_markup.inline_keyboard for b in row)

    media = SimpleNamespace(file_id="telegram-media-id")
    sent = SimpleNamespace(
        video=media if kind == "video" else None, photo=[media] if kind == "photo" else [],
        edit_reply_markup=AsyncMock(side_effect=show_publish_keyboard),
    )
    sender = AsyncMock(return_value=sent)
    if outcome == "rejected":
        sender.side_effect = TelegramBadRequest(methods.GetMe(), "failed to get HTTP URL content")
    message = SimpleNamespace(chat=SimpleNamespace(id=123), bot=object(),
                              answer=AsyncMock(), answer_photo=AsyncMock(), answer_video=AsyncMock())
    setattr(message, f"answer_{kind}", sender)
    await channel_share._preview(message, {
        "generation_id": 456, "file_id": result_url, "media_kind": kind,
        "layout": "caption", "caption": channel_share.CAPTION,
    }, REPEAT_TOKEN)

    if outcome == "too_large":
        sender.assert_not_awaited()
        message.answer.assert_awaited_once_with(channel_share.PREVIEW_TOO_LARGE)
    else:
        sender.assert_awaited_once()
        kwargs = sender.await_args.kwargs
        assert isinstance(kwargs[kind], types.FSInputFile)
        assert kwargs[kind].path == str(result_path)
        assert kwargs["reply_markup"] is None
        assert kwargs["caption_entities"][0].type == "text_link"
    if outcome == "sent":
        sent.edit_reply_markup.assert_awaited_once()
        message.answer.assert_not_awaited()
        delete_draft.assert_not_awaited()
    else:
        put_draft.assert_not_awaited()
        sent.edit_reply_markup.assert_not_awaited()
        delete_draft.assert_awaited_once_with(key)
        if outcome == "rejected":
            message.answer.assert_awaited_once_with(channel_share.PREVIEW_FAILED)


@pytest.mark.asyncio
@pytest.mark.parametrize("actual,expected_media", [((720, 1280), "upload"), ((720, 720), "existing")])
async def test_old_square_video_id_is_replaced_only_if_original_dimensions_differ(monkeypatch, tmp_path, actual, expected_media):
    from aiogram import types

    from bot.handlers import telegram_photo_channel_share as channel_share

    original = types.FSInputFile(tmp_path / "source.mp4")
    monkeypatch.setattr(channel_share, "_stage_managed_preview", lambda *_: original)
    monkeypatch.setattr(channel_share, "telegram_video_geometry", AsyncMock(return_value={
        "width": actual[0], "height": actual[1],
    }))
    cache = AsyncMock(return_value=True)
    monkeypatch.setattr(channel_share.redis_service, "set", cache)
    sent = SimpleNamespace(
        video=SimpleNamespace(file_id="fixed-video-id", width=720, height=720),
        edit_reply_markup=AsyncMock(),
    )
    message = SimpleNamespace(chat=SimpleNamespace(id=123), answer_video=AsyncMock(return_value=sent))
    await channel_share._preview(message, {
        "generation_id": 456, "file_id": "square-video-id", "media_kind": "video",
        "layout": "inline", "caption": channel_share.CAPTION, "width": 720, "height": 720,
        "video_source": "/uploads/feed/source.mp4",
    }, REPEAT_TOKEN)
    call = message.answer_video.await_args.kwargs
    assert (call["width"], call["height"]) == actual
    if expected_media == "upload":
        assert call["video"] is original
        assert call["reply_markup"] is None
        new_draft = json.loads(cache.await_args.args[1])
        assert (new_draft["width"], new_draft["height"]) == actual
        assert new_draft["file_id"] == "fixed-video-id"
        sent.edit_reply_markup.assert_awaited_once()
    else:
        assert call["video"] == "square-video-id"
        assert call["reply_markup"] is not None
        cache.assert_not_awaited()
