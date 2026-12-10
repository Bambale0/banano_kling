"""Owner-bound single-use Telegram-native share, without transporting source media URLs."""

import json
import re
from uuid import uuid4

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQueryResultCachedPhoto,
)

from bot.miniapp_links import bot_start_link
from bot.services.redis_service import redis_service

# Only public handlers with a clean image creation screen. Never re-enable a hidden model.
_REPEAT_MODELS = frozenset({"nanobanana", "banana_pro", "banana_2", "banana_2_classic", "nano-banana-2-lite"})
_ALIASES = {"nano_banana": "nanobanana", "nano_banana_pro": "banana_pro", "nano_banana_2": "banana_2", "nano_banana_2_lite": "nano-banana-2-lite"}


def repeat_model(value: str | None) -> str:
    model = str(value or "").strip().lower()
    model = _ALIASES.get(model, model)
    return model if model in _REPEAT_MODELS else ""


def retain_photo_model(message, model: str | None) -> str:
    """A keyboard edit must not add share to a previously unbound result."""
    markup = getattr(message, "reply_markup", None)
    if getattr(message, "photo", None) and not getattr(message, "media_group_id", None) and any(
        str(getattr(button, "callback_data", "") or "").startswith("tps_")
        for row in (getattr(markup, "inline_keyboard", None) or []) for button in row
    ):
        return repeat_model(model)
    return ""


def _key(owner_id: int, token: str) -> str:
    return redis_service.build_key(f"telegram-photo-share:{owner_id}:{token}")


async def create_photo_intent(owner_id: int, file_id: str, model: str, referral_code: str | None) -> str | None:
    if type(owner_id) is not int or owner_id <= 0 or not file_id or not repeat_model(model):
        return None
    token = uuid4().hex
    code = str(referral_code or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9_-]{1,32}", code):
        code = ""
    if await redis_service.set(_key(owner_id, token), json.dumps([file_id, model, code]), ttl_seconds=600):
        return token
    return None


async def consume_photo_intent(owner_id: int, token: str) -> tuple[str, str, str] | None:
    if type(owner_id) is not int or owner_id <= 0 or not re.fullmatch(r"[a-f0-9]{32}", token):
        return None
    client = await redis_service.get_client()
    if client is None:
        return None
    raw = await client.getdel(_key(owner_id, token))
    if not raw:
        return None
    file_id, model, code = json.loads(raw)
    return file_id, model, code


async def prepare_cached_photo(bot, owner_id: int, intent: tuple[str, str, str]):
    file_id, model, code = intent
    me = await bot.get_me()
    if not me.username or not repeat_model(model):
        raise ValueError("Invalid photo share intent")
    start = f"repeatphoto_{model}" + (f"_ref_{code}" if code else "")
    return await bot.save_prepared_inline_message(
        user_id=owner_id,
        result=InlineQueryResultCachedPhoto(
            id=uuid4().hex,
            photo_file_id=file_id,
            caption="Создано в NEUROMIX",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="Повторить", url=bot_start_link(me.username, start))
            ]]),
        ),
        allow_user_chats=True,
        allow_group_chats=True,
        allow_channel_chats=True,
    )
