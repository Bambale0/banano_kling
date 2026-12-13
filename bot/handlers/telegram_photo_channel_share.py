"""Share published photos and videos from the feed or their owner’s profile, with an editable private draft."""

import asyncio
import json
import logging
import secrets
from urllib.parse import urlsplit
from uuid import uuid4

from aiogram import F, Router, types
from aiogram.exceptions import (
    ClientDecodeError,
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNotFound,
    TelegramRetryAfter,
)
from botocore.exceptions import BotoCoreError, ClientError

from bot.database import (
    get_feed_generation_card,
    get_or_create_user,
    get_profile_generation_card,
)
from bot.miniapp_links import profile_photo_repeat_bot_link, remix_link
from bot.services import media_storage
from bot.services.feed_share_caption import (
    DEFAULT_CAPTION,
    get_share_caption,
    validate_share_caption,
)
from bot.services.media_input_utils import reference_source_identity
from bot.services.redis_service import redis_service
from bot.services.telegram_photo_repeat_links import TOKEN_RE
from bot.services.telegram_video_geometry import telegram_video_geometry
from bot.services.wan3_prime_delivery import delivery_timeout, max_inline_video_bytes

router = Router(name="telegram_photo_channel_share")
logger = logging.getLogger(__name__)
TTL_SECONDS = 600
CAPTION = DEFAULT_CAPTION
EXPIRED = "Черновик истёк. Откройте публикацию в ленте или профиле и попробуйте ещё раз."
PREVIEW_FAILED = "Не удалось показать файл. В канал ничего не отправлено. Откройте работу и нажмите «Поделиться» заново."
PREVIEW_TOO_LARGE = "Файл слишком большой для поста в Telegram. В канал ничего не отправлено."
TELEGRAM_PHOTO_MAX_BYTES = 10 * 1024 * 1024
NEED_RIGHTS = "Вы и бот должны иметь право публиковать в этом канале. Добавьте бота администратором с правом «Публикация сообщений» и выберите канал заново."


def _video_dimensions(width: object, height: object) -> dict[str, int]:
    if type(width) is int and type(height) is int and 0 < width <= 16384 and 0 < height <= 16384:
        return {"width": width, "height": height}
    return {}


def _rich_photo_post(
    file_id: str, repeat_url: str, caption: str = CAPTION, *, media_kind: str = "photo",
    geometry: dict[str, int] | None = None,
) -> types.InputRichMessage:
    headline, *paragraphs = validate_share_caption(caption).split("\n\n")
    return types.InputRichMessage(
        blocks=[
            types.InputRichBlockVideo(video=types.InputMediaVideo(
                media=file_id, supports_streaming=True, **(geometry or {}),
            ))
            if media_kind == "video" else types.InputRichBlockPhoto(photo=types.InputMediaPhoto(media=file_id)),
            types.InputRichBlockParagraph(text=types.RichTextBold(text=headline)),
            *(types.InputRichBlockParagraph(text=paragraph) for paragraph in paragraphs if paragraph),
            types.InputRichBlockButtons(
                align="center",
                buttons=[types.RichMessageButton(text="💫 Повторить ↗", style="danger", url=repeat_url)],
            ),
        ],
        skip_entity_detection=True,
    )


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


async def offer_share_format(
    message, owner_id: int, generation_id: int, file_id: str, *, media_kind: str = "photo",
    profile_owner_user_id: int | None = None,
    geometry: dict[str, int] | None = None, video_source: str = "",
) -> bool:
    token = uuid4().hex
    draft = {
        "generation_id": generation_id, "file_id": file_id, "feed": True,
        "caption": await get_share_caption(), "media_kind": media_kind,
        "profile_owner_user_id": profile_owner_user_id,
    }
    if media_kind == "video":
        draft.update(geometry or {})
        if video_source:
            draft["video_source"] = video_source
    if not await redis_service.set(_key(owner_id, "format", token), json.dumps(draft), ttl_seconds=TTL_SECONDS):
        return False
    await message.answer(
        "Оба формата отправляют фото или видео с подписью. "
        "Выберите, где будет «Повторить»: внутри поста розовой кнопкой или отдельной кнопкой снизу.",
        reply_markup=types.InlineKeyboardMarkup(inline_keyboard=[
            [types.InlineKeyboardButton(text="С кнопкой под постом", callback_data=f"tpformat_inline_{token}")],
            [types.InlineKeyboardButton(text="Без кнопки под постом", callback_data=f"tpformat_rich_{token}")],
        ]),
    )
    return True


@router.callback_query(F.data.startswith("tpformat_"))
async def select_share_format(callback: types.CallbackQuery):
    from bot.services.telegram_photo_share import claim_photo_share_action

    if not _private_bot_callback(callback):
        await callback.answer()
        return
    owner_id = callback.from_user.id
    layout, _, token = str(callback.data).removeprefix("tpformat_").partition("_")
    draft = await _load(owner_id, "format", token) if (
        layout in {"inline", "rich", "caption"} and TOKEN_RE.fullmatch(token)
    ) else None
    if not draft or not await _live_draft_card(draft) or not await claim_photo_share_action("channel-format", token):
        await callback.answer(EXPIRED, show_alert=True)
        return
    request_id = 1 + secrets.randbelow(2**31 - 1)
    # Pending chooser keyboards from the old version can still be clicked.
    draft["layout"] = "rich" if layout == "caption" else layout
    draft["selection_token"] = token
    if not await redis_service.set(
        _key(owner_id, "pick", request_id), json.dumps(draft), ttl_seconds=TTL_SECONDS,
    ):
        await callback.answer(EXPIRED, show_alert=True)
        return
    await redis_service.delete(_key(owner_id, "format", token))
    await callback.answer()
    message = callback.message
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


@router.message(F.chat_shared)
async def channel_selected(message: types.Message):
    owner_id = _private_user(message)
    if owner_id is None:
        return
    selected = message.chat_shared
    draft = await _load(owner_id, "pick", selected.request_id)
    if not draft or not draft.get("feed") or not await _live_draft_card(draft):
        await message.answer(EXPIRED, reply_markup=types.ReplyKeyboardRemove())
        return
    channel = await _publishable_channel(message.bot, owner_id, selected.chat_id)
    if not channel:
        await message.answer(NEED_RIGHTS, reply_markup=types.ReplyKeyboardRemove())
        return
    selection_token = draft.get("selection_token")
    if selection_token:
        from bot.services.telegram_photo_share import claim_photo_share_action

        if not await claim_photo_share_action("channel-selection", selection_token):
            await message.answer(EXPIRED, reply_markup=types.ReplyKeyboardRemove())
            return
    confirm_token = uuid4().hex
    # The channel ID is bound to this confirmation, not taken from later callback data.
    draft["channel_id"] = channel.id
    draft.setdefault("layout", "rich")
    if not await redis_service.set(
        _key(owner_id, "send", confirm_token), json.dumps(draft), ttl_seconds=TTL_SECONDS,
    ):
        await message.answer(EXPIRED, reply_markup=types.ReplyKeyboardRemove())
        return
    await redis_service.delete(_key(owner_id, "pick", selected.request_id))
    await message.answer(
        f"Предпросмотр для канала «{channel.title}». Проверьте текст и формат повтора. Комментарии зависят от настроек канала.",
        parse_mode=None,
        reply_markup=types.ReplyKeyboardRemove(),
    )
    await _preview(message, draft, confirm_token)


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
    from bot.services.telegram_photo_share import claim_photo_share_action

    if not _private_bot_callback(callback):
        await callback.answer()
        return
    owner_id = callback.from_user.id
    token = str(callback.data).removeprefix("tpchannel_")
    draft = await _load(owner_id, "send", token) if TOKEN_RE.fullmatch(token) else None
    if not draft or not draft.get("feed"):
        await callback.answer(EXPIRED, show_alert=True)
        return
    if _preview_source_kind(draft["file_id"]):
        await callback.answer("Подготовьте предпросмотр заново. В канал ничего не отправлено.", show_alert=True)
        return
    channel = await _publishable_channel(callback.bot, owner_id, draft["channel_id"])
    if not channel:
        await callback.answer(NEED_RIGHTS, show_alert=True)
        return
    card = await _live_draft_card(draft)
    if not card:
        await callback.answer("Работа больше не доступна для публикации.", show_alert=True)
        return
    repeat_url = await _repeat_url(callback.bot, owner_id, card["id"], draft)
    if not repeat_url or not await claim_photo_share_action("channel-post", token):
        await callback.answer("Этот черновик уже обработан или временно недоступен.", show_alert=True)
        return
    await redis_service.delete(_key(owner_id, "send", token))
    media_kind = draft.get("media_kind", "photo")
    geometry = _video_dimensions(draft.get("width"), draft.get("height"))
    media_title = "Видео" if media_kind == "video" else "Фото"
    layout = draft.get("layout", "rich")
    await callback.answer("Публикую пост")
    try:
        if layout in {"inline", "caption"}:
            if media_kind == "video":
                sender = callback.bot.send_video
                media = {"video": draft["file_id"], "supports_streaming": True, **geometry}
            else:
                sender = callback.bot.send_photo
                media = {"photo": draft["file_id"]}
            if layout == "caption":
                formatting = _caption_repeat_link(draft["caption"], repeat_url)
            else:
                formatting = {
                    "caption": draft["caption"],
                    "reply_markup": types.InlineKeyboardMarkup(inline_keyboard=[[
                        types.InlineKeyboardButton(text="💫 Повторить ↗", url=repeat_url, style="danger"),
                    ]]),
                }
            sent = await sender(
                chat_id=channel.id, **media, **formatting, parse_mode=None, allow_paid_broadcast=False,
            )
        else:
            sent = await callback.bot.send_rich_message(
                chat_id=channel.id,
                allow_paid_broadcast=False,
                rich_message=_rich_photo_post(
                    draft["file_id"], repeat_url, draft["caption"], media_kind=media_kind, geometry=geometry,
                ),
            )
    except (TelegramBadRequest, TelegramForbiddenError, TelegramNotFound, TelegramRetryAfter) as exc:
        logger.info("Feed media publication rejected: layout=%s error=%s", layout, type(exc).__name__)
        if isinstance(exc, TelegramForbiddenError):
            status = NEED_RIGHTS
        elif isinstance(exc, TelegramRetryAfter):
            status = "Telegram ограничил частоту публикаций. Подождите и начните заново."
        else:
            status = "Telegram отклонил пост. Другой формат автоматически не отправляю."
        await callback.message.answer(status)
        return
    except (TelegramAPIError, OSError, TimeoutError, ClientDecodeError) as exc:
        # A transport error may occur after Telegram accepted the post. Never retry.
        logger.warning("Feed media publication outcome unknown: layout=%s error=%s", layout, type(exc).__name__)
        status = "Telegram не подтвердил отправку. Сначала проверьте канал: пост мог появиться."
    else:
        if layout == "inline":
            status = f"{media_title} опубликовано. «Повторить» находится под постом."
        elif layout == "caption":
            status = f"{media_title} опубликовано. Ссылка «Повторить» находится в подписи."
        elif sent.rich_message is None:
            logger.warning("Telegram returned a feed channel post without rich content")
            status = "Telegram принял пост, но не подтвердил формат кнопки. Проверьте канал."
        else:
            status = f"{media_title} опубликовано. «Повторить» находится внутри поста под подписью."
    await callback.message.answer(status)


async def _public_shareable_media(generation_id):
    card = await get_feed_generation_card(generation_id)
    if (card and card.get("gen_type") in {"image", "video"} and not card.get("feed_blurred")
            and card.get("publication_scope", "feed") == "feed"):
        from bot.services.nano_banana_3_settings import model_hidden_in_ui
        if not model_hidden_in_ui(card.get("model")):
            return card
    return None


async def _own_profile_shareable_media(generation_id, owner_user_id):
    card = await get_profile_generation_card(generation_id, viewer_user_id=owner_user_id)
    if (
        card and card.get("is_mine") and card.get("is_profile_visible")
        and card.get("publication_scope") in {"profile", "feed"}
        and card.get("gen_type") in {"image", "video"} and not card.get("feed_blurred")
    ):
        from bot.services.nano_banana_3_settings import model_hidden_in_ui

        if not model_hidden_in_ui(card.get("model")):
            return card
    return None


async def _live_draft_card(draft):
    owner_id = draft.get("profile_owner_user_id")
    card = (
        await _own_profile_shareable_media(draft["generation_id"], owner_id)
        if owner_id else await _public_shareable_media(draft["generation_id"])
    )
    if not card:
        return None
    expected = "video" if draft.get("media_kind") == "video" else "image"
    return card if card.get("gen_type") == expected else None


async def _repeat_url(bot, owner_id: int, generation_id: int, draft: dict) -> str | None:
    me = await bot.get_me()
    if not me.username:
        return None
    sharer = await get_or_create_user(owner_id)
    repeat_in_bot = draft.get("media_kind", "photo") == "photo" and draft.get("repeat_surface") == "bot"
    link_builder = profile_photo_repeat_bot_link if repeat_in_bot else remix_link
    return link_builder(me.username, generation_id, sharer.referral_code)


def _caption_repeat_link(caption: str, url: str) -> dict:
    prefix = f"{caption}\n\n"
    label = "💫 Повторить ↗"
    return {
        "caption": prefix + label,
        "caption_entities": [types.MessageEntity(
            type="text_link", offset=len(prefix.encode("utf-16-le")) // 2,
            length=len(label.encode("utf-16-le")) // 2, url=url,
        )],
    }


def _preview_source_kind(source: str) -> str | None:
    scheme = urlsplit(source).scheme.lower()
    if scheme in {"http", "https"} or source.startswith(("/uploads/", "static/uploads/")):
        return reference_source_identity(source)[0]
    return None


class _PreviewTooLarge(ValueError):
    pass


def _stage_managed_preview(source: str, media_kind: str) -> types.FSInputFile:
    # Source is the exact current published result; only the project's managed
    # storage is read here. External URLs are never fetched by this backend.
    kind, identity = reference_source_identity(source)
    if kind != "local":
        raise ValueError("Unmanaged publication media")
    relative = identity.removeprefix("static/uploads/")
    limit = min(50_000_000, max_inline_video_bytes()) if media_kind == "video" else TELEGRAM_PHOTO_MAX_BYTES
    destination = media_storage.local_upload_path(relative)
    size = (
        destination.stat().st_size if destination.is_file() and not destination.is_symlink()
        else media_storage.remote_upload_size(relative)
    )
    if size is None or size <= 0:
        raise FileNotFoundError("Publication media unavailable")
    if size > limit:
        raise _PreviewTooLarge
    path = media_storage.materialize_upload(relative)
    if not path or not destination.is_file() or destination.is_symlink():
        raise FileNotFoundError("Publication media unavailable")
    if not 0 < destination.stat().st_size <= limit:
        raise _PreviewTooLarge
    return types.FSInputFile(path)


async def _preview(message, draft, token):
    layout = draft.get("layout", "rich")
    media_kind = draft.get("media_kind", "photo")
    sender = message.answer_video if media_kind == "video" else message.answer_photo
    source = draft["file_id"]
    source_kind = _preview_source_kind(source)
    surface = draft.get("repeat_surface", "app")
    destinations = [[
        types.InlineKeyboardButton(text=("✅ " if surface == option else "") + label,
                                   callback_data=f"tplayout_{option}_{token}")
        for option, label in (("app", "Повтор в Mini App"), ("bot", "Повтор в боте"))
    ]] if draft.get("media_kind", "photo") == "photo" else []
    formatting = {"caption": draft["caption"]}
    if layout == "caption":
        repeat_url = await _repeat_url(message.bot, message.chat.id, draft["generation_id"], draft)
        if not repeat_url:
            await message.answer(EXPIRED)
            return
        formatting = _caption_repeat_link(draft["caption"], repeat_url)
    layouts = (("rich", "Розовая кнопка внутри"), ("inline", "Кнопка под постом"))
    markup = types.InlineKeyboardMarkup(inline_keyboard=[
        [types.InlineKeyboardButton(text="✏️ Изменить текст", callback_data=f"tpedit_{token}")],
        [types.InlineKeyboardButton(text="Опубликовать", callback_data=f"tpchannel_{token}"),
         types.InlineKeyboardButton(text="Отмена", callback_data=f"tpcancel_{token}")],
        [types.InlineKeyboardButton(text=("✅ " if layout == option else "") + label,
                                    callback_data=f"tplayout_{option}_{token}")
         for option, label in layouts],
        *destinations,
    ])
    owner = message.chat.id
    try:
        geometry = _video_dimensions(draft.get("width"), draft.get("height")) if media_kind == "video" else {}
        if source_kind == "local":
            source = await asyncio.wait_for(asyncio.to_thread(_stage_managed_preview, source, media_kind), timeout=30)
            if media_kind == "video":
                geometry = await telegram_video_geometry(source) or geometry
        elif (media_kind == "video" and not source_kind and draft.get("video_source")
              and _preview_source_kind(draft["video_source"]) == "local"
              and (not geometry or geometry["width"] == geometry["height"])):
            # An old Telegram file ID can carry a square preview. Trust the
            # published original over that metadata, but never invent 9:16.
            try:
                original = await asyncio.wait_for(
                    asyncio.to_thread(_stage_managed_preview, draft["video_source"], media_kind), timeout=30,
                )
                actual = await telegram_video_geometry(original)
                if actual and actual != geometry:
                    source, source_kind, geometry = original, "local", actual
            except (OSError, TimeoutError, ValueError, BotoCoreError, ClientError):
                logger.info("Original video geometry unavailable for published result")
        media = {"video": source, "supports_streaming": True, **geometry} if media_kind == "video" else {"photo": source}
        prepare_file_id = bool(source_kind) or (media_kind == "video" and not geometry)
        sent = await asyncio.wait_for(
            sender(**media, **formatting, parse_mode=None, reply_markup=None if prepare_file_id else markup),
            timeout=delivery_timeout(),
        )
        if prepare_file_id:
            # Do not expose a publish button until Telegram's file ID is stored.
            result = sent.video if media_kind == "video" else (sent.photo or [None])[-1]
            if not result or not result.file_id:
                raise ValueError("Preview response did not contain the expected media")
            draft["file_id"] = result.file_id
            if media_kind == "video":
                draft.update(geometry or _video_dimensions(getattr(result, "width", None), getattr(result, "height", None)))
                draft.pop("video_source", None)
            if not await redis_service.set(_key(owner, "send", token), json.dumps(draft), ttl_seconds=TTL_SECONDS):
                raise OSError("Preview draft could not be saved")
            await sent.edit_reply_markup(reply_markup=markup)
    except _PreviewTooLarge:
        await redis_service.delete(_key(owner, "send", token))
        await message.answer(PREVIEW_TOO_LARGE)
    except (TelegramAPIError, OSError, TimeoutError, ClientDecodeError, BotoCoreError, ClientError, ValueError) as exc:
        logger.warning(
            "Feed post preview failed: generation_id=%s media=%s source=%s error=%s",
            draft["generation_id"], media_kind, source_kind or "telegram", type(exc).__name__,
        )
        await redis_service.delete(_key(owner, "send", token))
        await message.answer(PREVIEW_FAILED)


@router.callback_query(F.data.startswith("tplayout_"))
async def select_photo_layout(callback: types.CallbackQuery):
    from bot.services.telegram_photo_share import claim_photo_share_action

    if not _private_bot_callback(callback):
        await callback.answer()
        return
    layout, _, token = str(callback.data).removeprefix("tplayout_").partition("_")
    if layout not in {"rich", "inline", "caption", "app", "bot"} or not TOKEN_RE.fullmatch(token):
        await callback.answer(EXPIRED, show_alert=True)
        return
    owner = callback.from_user.id
    draft = await _load(owner, "send", token)
    if not draft or not draft.get("feed") or not await _live_draft_card(draft):
        await callback.answer(EXPIRED, show_alert=True)
        return
    if layout == "caption":
        layout = "rich"  # Earlier preview keyboards chose this label for the same intent.
    is_destination = layout in {"app", "bot"}
    if is_destination and draft.get("media_kind", "photo") != "photo":
        await callback.answer("Для видео повтор открывается в Mini App.", show_alert=True)
        return
    setting, default = ("repeat_surface", "app") if is_destination else ("layout", "rich")
    if draft.get(setting, default) == layout:
        await callback.answer("Этот вариант уже выбран")
        return
    # The same atomic claim used by publish/edit/cancel prevents a stale
    # confirmation from being sent while the user is switching layouts.
    if not await claim_photo_share_action("channel-post", token):
        await callback.answer(EXPIRED, show_alert=True)
        return
    new_token = uuid4().hex
    draft[setting] = layout
    if not await redis_service.set(_key(owner, "send", new_token), json.dumps(draft), ttl_seconds=TTL_SECONDS):
        await callback.answer(EXPIRED, show_alert=True)
        return
    await redis_service.delete(_key(owner, "send", token))
    await callback.answer("Вариант выбран")
    await _preview(callback.message, draft, new_token)


@router.callback_query(F.data.startswith("tpf_") | F.data.startswith("tpfp_"))
async def offer_feed_photo_share(callback: types.CallbackQuery):
    if not _private_bot_callback(callback):
        await callback.answer()
        return
    message = callback.message
    data = str(callback.data)
    generation_id = data.removeprefix("tpfp_").removeprefix("tpf_").removeprefix("bfshare:")
    card, profile_owner_user_id = None, None
    if generation_id.isascii() and generation_id.isdecimal():
        if data.startswith("tpfp_"):
            owner = await get_or_create_user(callback.from_user.id)
            profile_owner_user_id = owner.id
            card = await _own_profile_shareable_media(generation_id, profile_owner_user_id)
        else:
            card = await _public_shareable_media(generation_id)
    if not card or message.media_group_id:
        await callback.answer("Откройте доступное фото или видео в ленте или своём профиле.", show_alert=True)
        return
    media_kind = "video" if card["gen_type"] == "video" else "photo"
    media = message.video if media_kind == "video" else (message.photo or [None])[-1]
    if media is None:
        await callback.answer("Откройте сам файл. Предпросмотр без видео нельзя опубликовать как видео.", show_alert=True)
        return
    video_options = {}
    if media_kind == "video":
        video_options = {
            "geometry": _video_dimensions(media.width, media.height),
            "video_source": str(card.get("result_url") or "").strip(),
        }
    if not await offer_share_format(
        message, callback.from_user.id, card["id"], media.file_id, media_kind=media_kind,
        profile_owner_user_id=profile_owner_user_id, **video_options,
    ):
        await callback.answer("Не удалось подготовить публикацию.", show_alert=True)
        return
    await callback.answer()


async def offer_owned_publication_share(message, owner_id: int, generation_id: str) -> bool:
    if (message.chat.type != "private" or message.chat.id != owner_id
            or not generation_id.isascii() or not generation_id.isdecimal() or len(generation_id) > 18):
        return False
    owner = await get_or_create_user(owner_id)
    card = await _own_profile_shareable_media(generation_id, owner.id)
    if not card:
        return False
    # Use only the published result. A cover or author reference is not a video.
    media = str(card.get("result_url") or "").strip()
    if not media:
        return False
    return await offer_share_format(
        message, owner_id, card["id"], media,
        media_kind="video" if card["gen_type"] == "video" else "photo",
        profile_owner_user_id=owner.id,
    )


@router.callback_query(F.data.startswith("tppublished_"))
async def share_published_result(callback: types.CallbackQuery):
    if not _private_bot_callback(callback):
        await callback.answer()
        return
    if not await offer_owned_publication_share(
        callback.message, callback.from_user.id, str(callback.data).removeprefix("tppublished_"),
    ):
        await callback.answer("Пост недоступен. Проверьте публикацию в своём профиле.", show_alert=True)
        return
    await callback.answer()


@router.callback_query(F.data.startswith("tpedit_"))
async def edit_photo_caption(callback: types.CallbackQuery):
    if not _private_bot_callback(callback):
        await callback.answer()
        return
    owner = callback.from_user.id
    token = str(callback.data).removeprefix("tpedit_")
    draft = await _load(owner, "send", token) if TOKEN_RE.fullmatch(token) else None
    if not draft or not draft.get("feed"):
        await callback.answer(EXPIRED, show_alert=True)
        return
    prompt = await callback.message.answer(
        "Введите текст публикации (до 500 символов). Ответьте на это сообщение.",
        reply_markup=types.ForceReply(selective=False), parse_mode=None,
    )
    if not await redis_service.set(_key(owner, "edit", prompt.message_id), token, ttl_seconds=TTL_SECONDS):
        await callback.answer(EXPIRED, show_alert=True)
        return
    await callback.answer()


@router.message(F.reply_to_message.text.startswith("Введите текст публикации"))
async def receive_photo_caption(message: types.Message):
    from bot.services.telegram_photo_share import claim_photo_share_action
    owner = _private_user(message)
    reply = message.reply_to_message
    if owner is None or not reply.from_user or reply.from_user.id != message.bot.id:
        return
    key = _key(owner, "edit", reply.message_id)
    token = await redis_service.get(key)
    draft = await _load(owner, "send", token) if token and TOKEN_RE.fullmatch(token) else None
    if not draft or not draft.get("feed") or not await _live_draft_card(draft):
        await message.answer(EXPIRED)
        return
    try:
        caption = validate_share_caption(message.text or "")
    except ValueError as exc:
        await message.answer(str(exc))
        return
    if not await claim_photo_share_action("channel-post", token):
        await message.answer(EXPIRED)
        return
    new_token = uuid4().hex
    draft["caption"] = caption
    if not await redis_service.set(_key(owner, "send", new_token), json.dumps(draft), ttl_seconds=TTL_SECONDS):
        await message.answer(EXPIRED)
        return
    await redis_service.delete(_key(owner, "send", token))
    await redis_service.delete(key)
    await _preview(message, draft, new_token)
