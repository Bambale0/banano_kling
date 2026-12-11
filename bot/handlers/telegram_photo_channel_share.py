"""Publish an owner's result to a Telegram channel only after a private preview."""

import json
import secrets
from uuid import uuid4

from aiogram import F, Router, types
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
)

from bot.miniapp_links import bot_start_link
from bot.services.redis_service import redis_service
from bot.services.telegram_photo_repeat_links import (
    START_PREFIX,
    TOKEN_RE,
    issue_photo_repeat_link,
    revoke_photo_repeat_link,
)

router = Router(name="telegram_photo_channel_share")
TTL_SECONDS = 600
CAPTION = (
    "🔖 ПОВТОРИ\n\n"
    "Понравился образ? Создай свой вариант!\n\n"
    "1. Нажми «Повторить».\n"
    "2. Добавь своё фото или оставь без референса.\n"
    "3. Проверь настройки и запусти генерацию."
)
EXPIRED = "Черновик истёк. Нажмите «Поделиться в Telegram» под готовым фото ещё раз."
NEED_RIGHTS = "Вы и бот должны иметь право публиковать в этом канале. Добавьте бота администратором с правом «Публикация сообщений» и выберите канал заново."


def _key(owner_id: int, step: str, token: int | str) -> str:
    return redis_service.build_key(f"photo-channel-share:{owner_id}:{step}:{token}")


async def _load(owner_id: int, step: str, token: int | str) -> dict | None:
    raw = await redis_service.get(_key(owner_id, step, token))
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _private_user(message) -> int | None:
    if message and message.from_user and message.chat.type == "private" and message.chat.id == message.from_user.id:
        return message.from_user.id
    return None


def _can_post(member) -> bool:
    return member.status == "creator" or (
        member.status == "administrator" and bool(getattr(member, "can_post_messages", False))
    )


async def _publishable_channel(bot, owner_id: int, channel_id: int):
    # Telegram only guarantees membership lookups for other users if the bot is an admin.
    try:
        if not _can_post(await bot.get_chat_member(channel_id, bot.id)):
            return None
        if not _can_post(await bot.get_chat_member(channel_id, owner_id)):
            return None
        channel = await bot.get_chat(channel_id)
        return channel if channel.type == "channel" and channel.id == channel_id else None
    except TelegramAPIError:
        return None


async def offer_channel_picker(message, owner_id: int, generation_id: int, file_id: str) -> bool:
    request_id = 1 + secrets.randbelow(2**31 - 1)
    if not await redis_service.set(
        _key(owner_id, "pick", request_id),
        json.dumps({"generation_id": generation_id, "file_id": file_id}),
        ttl_seconds=TTL_SECONDS,
    ):
        return False
    await message.answer(
        "Выберите свой канал. Бот должен быть его администратором с правом публикации. "
        "Сначала покажу предпросмотр, ничего не опубликую без подтверждения.",
        reply_markup=types.ReplyKeyboardMarkup(
            keyboard=[[types.KeyboardButton(
                text="Выбрать канал",
                request_chat=types.KeyboardButtonRequestChat(
                    request_id=request_id, chat_is_channel=True, bot_is_member=True,
                ),
            )]],
            resize_keyboard=True,
            one_time_keyboard=True,
        ),
    )
    return True


@router.message(F.chat_shared)
async def channel_selected(message: types.Message):
    owner_id = _private_user(message)
    if owner_id is None:
        return
    selected = message.chat_shared
    draft = await _load(owner_id, "pick", selected.request_id)
    if not draft:
        await message.answer(EXPIRED, reply_markup=types.ReplyKeyboardRemove())
        return
    channel = await _publishable_channel(message.bot, owner_id, selected.chat_id)
    if not channel:
        await message.answer(NEED_RIGHTS, reply_markup=types.ReplyKeyboardRemove())
        return
    confirm_token = uuid4().hex
    # The channel ID is bound to this confirmation, not taken from later callback data.
    draft["channel_id"] = channel.id
    if not await redis_service.set(
        _key(owner_id, "send", confirm_token), json.dumps(draft), ttl_seconds=TTL_SECONDS,
    ):
        await message.answer(EXPIRED, reply_markup=types.ReplyKeyboardRemove())
        return
    await message.answer(
        f"Предпросмотр для канала «{channel.title}». Фото и кнопка уйдут одним постом только после подтверждения.",
        parse_mode=None,
        reply_markup=types.ReplyKeyboardRemove(),
    )
    await message.answer_photo(
        photo=draft["file_id"],
        caption=CAPTION,
        parse_mode=None,
        reply_markup=types.InlineKeyboardMarkup(inline_keyboard=[[
            types.InlineKeyboardButton(text="Опубликовать", callback_data=f"tpchannel_{confirm_token}"),
            types.InlineKeyboardButton(text="Отмена", callback_data=f"tpcancel_{confirm_token}"),
        ]]),
    )


def _private_bot_callback(callback: types.CallbackQuery) -> bool:
    message = callback.message
    return bool(
        isinstance(message, types.Message) and message.chat.type == "private"
        and message.chat.id == callback.from_user.id and message.from_user
        and message.from_user.id == callback.bot.id
        and any(button.callback_data == callback.data
                for row in (message.reply_markup.inline_keyboard if message.reply_markup else [])
                for button in row)
    )


@router.callback_query(F.data.startswith("tpcancel_"))
async def cancel_photo_channel_post(callback: types.CallbackQuery):
    if not _private_bot_callback(callback):
        await callback.answer()
        return
    token = str(callback.data).removeprefix("tpcancel_")
    if TOKEN_RE.fullmatch(token):
        from bot.services.telegram_photo_share import claim_photo_share_action

        if await claim_photo_share_action("channel-post", token):
            await redis_service.delete(_key(callback.from_user.id, "send", token))
            await callback.message.edit_reply_markup(reply_markup=None)
            await callback.answer("Публикация отменена")
            return
    await callback.answer("Черновик уже обработан", show_alert=True)


@router.callback_query(F.data.startswith("tpchannel_"))
async def publish_photo_channel_post(callback: types.CallbackQuery):
    from bot.handlers.generation import (
        _classify_repeat_image_task,
        _owned_completed_feed_task,
        _shareable_photo_recipe,
    )
    from bot.services.telegram_photo_share import claim_photo_share_action

    if not _private_bot_callback(callback):
        await callback.answer()
        return
    owner_id = callback.from_user.id
    token = str(callback.data).removeprefix("tpchannel_")
    draft = await _load(owner_id, "send", token) if TOKEN_RE.fullmatch(token) else None
    if not draft:
        await callback.answer(EXPIRED, show_alert=True)
        return
    channel = await _publishable_channel(callback.bot, owner_id, draft["channel_id"])
    if not channel:
        await callback.answer(NEED_RIGHTS, show_alert=True)
        return
    task, _ = await _owned_completed_feed_task(callback, str(draft["generation_id"]))
    task = await _classify_repeat_image_task(task)
    if _shareable_photo_recipe(task) is None:
        await callback.answer("Эту работу больше нельзя публиковать с повтором.", show_alert=True)
        return
    me = await callback.bot.get_me()
    if not me.username or not await claim_photo_share_action("channel-post", token):
        await callback.answer("Этот черновик уже обработан или временно недоступен.", show_alert=True)
        return
    await redis_service.delete(_key(owner_id, "send", token))
    repeat_token = await issue_photo_repeat_link(task.id, task.user_id)
    if not repeat_token:
        await callback.answer("Ссылку создать не удалось. Начните заново.", show_alert=True)
        return
    await callback.answer("Публикую фото")
    try:
        await callback.bot.send_photo(
            chat_id=channel.id,
            photo=draft["file_id"],
            caption=CAPTION,
            parse_mode=None,
            reply_markup=types.InlineKeyboardMarkup(inline_keyboard=[[
                types.InlineKeyboardButton(
                    text="💫 Повторить ↗",
                    style="danger",
                    url=bot_start_link(me.username, START_PREFIX + repeat_token),
                ),
            ]]),
        )
    except (TelegramBadRequest, TelegramForbiddenError):
        await revoke_photo_repeat_link(repeat_token, owner_id)
        await callback.message.answer("Telegram отклонил публикацию. Проверьте права бота и начните заново.")
        return
    except (TelegramAPIError, OSError, TimeoutError):
        # A transport error may occur after Telegram accepted the post. Never retry.
        status = "Telegram не подтвердил отправку. Сначала проверьте канал: пост мог появиться."
    else:
        status = "Фото опубликовано. «Повторить» находится под подписью."
    await callback.message.answer(
        status,
        reply_markup=types.InlineKeyboardMarkup(inline_keyboard=[[
            types.InlineKeyboardButton(text="Отключить ссылку", callback_data=f"tpsrevoke_{repeat_token}"),
        ]]),
    )
