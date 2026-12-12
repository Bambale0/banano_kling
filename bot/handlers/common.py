import asyncio
import html
import json
import logging
import mimetypes
import re
import time
import uuid
from datetime import datetime
from math import floor
from urllib.parse import urlparse

import aiohttp
from aiogram import Bot, F, Router, types
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from bot import db as db_backend
from bot.config import config
from bot.database import (
    DATABASE_PATH,
    PARTNER_INVITER_BONUS,
    PARTNER_NEW_USER_BONUS,
    REFERRAL_ANTIFRAUD_BLOCK_CODES,
    REFERRAL_ANTIFRAUD_BLOCK_REFERRER_IDS,
    _merge_task_id_aliases,
    approve_partner_withdrawal,
    cancel_partner_withdrawal,
    create_partner_withdrawal,
    exchange_partner_balance_to_credits,
    get_approved_prompts,
    get_feed_generation_card,
    get_feed_generations,
    get_or_create_user,
    get_partner_available_withdrawal,
    get_partner_overview,
    get_partner_withdrawal_request,
    get_popular_prompts,
    get_profile_generation_card,
    get_prompt_by_id,
    get_task_by_id,
    get_top_prompts,
    get_user_by_referral_code,
    get_user_feed_generations,
    get_user_settings,
    get_user_stats,
    increment_feed_share,
    is_channel_subscription_required,
    like_feed_generation,
    like_prompt,
    mark_telegram_chat_available,
    remove_from_feed,
    save_user_settings,
    set_feed_blurred,
    update_user_profile,
    use_prompt,
)
from bot.keyboards import (
    _mini_app_url_with_start_param,
    get_admin_keyboard,
    get_ai_assistant_keyboard,
    get_animate_hub_keyboard,
    get_back_keyboard,
    get_balance_keyboard,
    get_create_hub_keyboard,
    get_edit_hub_keyboard,
    get_legal_document_view_keyboard,
    get_legal_documents_keyboard,
    get_main_menu_keyboard,
    get_more_menu_keyboard,
    get_partner_program_keyboard,
    get_required_subscription_keyboard,
)
from bot.legal_documents import document_text, send_legal_parts, telegram_text_parts
from bot.miniapp_links import (
    feed_bot_link as build_feed_bot_link,
)
from bot.miniapp_links import (
    feed_link as build_feed_link,
)
from bot.miniapp_links import (
    feed_start_param as build_feed_start_param,
)
from bot.miniapp_links import (
    referral_bot_link as build_referral_bot_link,
)
from bot.miniapp_links import (
    referral_link as build_referral_link,
)
from bot.miniapp_links import (
    remix_link as build_remix_link,
)
from bot.miniapp_links import (
    remix_start_param as build_remix_start_param,
)
from bot.services.preset_manager import preset_manager
from bot.services.subscription_service import (
    REQUIRED_CHANNEL_USERNAME,
    SUBSCRIPTION_CHECK_CALLBACK,
    check_required_channel_subscription,
    should_block_for_subscription,
)
from bot.states import AdminStates, GenerationStates, PaymentStates

logger = logging.getLogger(__name__)
router = Router()

FEED_CACHE_TTL_SECONDS = 1800.0
FEED_CACHE_WARMUP_DELAY_SECONDS = 120.0
_feed_cards_cache: dict[tuple[str, int | None], tuple[float, list[dict]]] = {}
_profile_feed_cards_cache: dict[tuple[str, int | None], tuple[float, object | None, list[dict]]] = {}
_bot_username_cache: dict[int, str] = {}
_feed_cards_cache_locks: dict[tuple[str, int | None], asyncio.Lock] = {}
_feed_cache_warmup_task: asyncio.Task | None = None


def _feed_cache_get(cache: dict, key):
    item = cache.get(key)
    if not item:
        return None
    expires_at = item[0]
    if expires_at < time.monotonic():
        cache.pop(key, None)
        return None
    return item[1:]


def _feed_cache_put(cache: dict, key, *payload):
    cache[key] = (time.monotonic() + FEED_CACHE_TTL_SECONDS, *payload)


def _feed_cache_lock(key) -> asyncio.Lock:
    lock = _feed_cards_cache_locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _feed_cards_cache_locks[key] = lock
    return lock


def _feed_cache_patch_card(cache: dict, key, updated_card: dict) -> None:
    cached = _feed_cache_get(cache, key)
    if not cached:
        return
    cards = cached[-1]
    updated_id = updated_card.get("id")
    patched_cards = [
        updated_card if item.get("id") == updated_id else item
        for item in cards
    ]
    _feed_cache_put(cache, key, *cached[:-1], patched_cards)


def _feed_cache_remove_card(cache: dict, key, gen_id: int) -> None:
    cached = _feed_cache_get(cache, key)
    if not cached:
        return
    cards = cached[-1]
    filtered_cards = [item for item in cards if int(item.get("id") or 0) != gen_id]
    _feed_cache_put(cache, key, *cached[:-1], filtered_cards)


def _feed_cache_remove_all_sources(viewer_user_id: int | None, gen_id: int) -> None:
    viewer_ids = {None, viewer_user_id}
    for source_code in FEED_SOURCE_CODES:
        for cached_viewer_id in viewer_ids:
            _feed_cache_remove_card(_feed_cards_cache, (source_code, cached_viewer_id), gen_id)


def _clear_feed_caches() -> None:
    _feed_cards_cache.clear()
    _profile_feed_cards_cache.clear()
    _feed_cards_cache_locks.clear()


def _profile_cache_patch_card(referral_code: str, viewer_user_id: int | None, updated_card: dict) -> None:
    code = str(referral_code or "").strip().upper()
    if not code:
        return
    _feed_cache_patch_card(_profile_feed_cards_cache, (code, viewer_user_id), updated_card)


def _feed_cache_patch_all_sources(viewer_user_id: int | None, updated_card: dict) -> None:
    viewer_ids = {None, viewer_user_id}
    for source_code in FEED_SOURCE_CODES:
        for cached_viewer_id in viewer_ids:
            _feed_cache_patch_card(_feed_cards_cache, (source_code, cached_viewer_id), updated_card)


def _feed_cache_invalidate_source(source_code: str, viewer_user_id: int | None) -> None:
    _feed_cards_cache.pop((source_code, viewer_user_id), None)


def _profile_cache_invalidate(referral_code: str, viewer_user_id: int | None) -> None:
    code = str(referral_code or "").strip().upper()
    if code:
        _profile_feed_cards_cache.pop((code, viewer_user_id), None)


def _should_preserve_photo_index(previous_card: dict | None, current_card: dict | None) -> bool:
    if not previous_card or not current_card:
        return False
    return previous_card.get("id") == current_card.get("id")


def _current_feed_card(cards: list[dict], index: int) -> dict | None:
    if not cards:
        return None
    safe_index = max(0, min(index, len(cards) - 1))
    return cards[safe_index]


def _reset_photo_index_if_needed(cards: list[dict], index: int, photo_index: int, previous_card: dict | None = None) -> int:
    current_card = _current_feed_card(cards, index)
    return photo_index if _should_preserve_photo_index(previous_card, current_card) else 0


def _message_has_media(message: types.Message) -> bool:
    return bool(getattr(message, "photo", None) or getattr(message, "video", None))


def _feed_replace_mode(message: types.Message, replace_message: bool) -> bool:
    return bool(replace_message)


def _can_edit_feed_message(message: types.Message, replace_message: bool) -> bool:
    return (not _feed_replace_mode(message, replace_message)) and _message_has_media(message)


def _log_feed_timing(label: str, started_at: float, **extra) -> None:
    duration_ms = round((time.monotonic() - started_at) * 1000)
    payload = " ".join(f"{key}={value}" for key, value in extra.items())
    logger.info("Feed timing: %s %sms%s", label, duration_ms, f" {payload}" if payload else "")


def _reply_target_message_id(message: types.Message) -> int | None:
    return None


def _message_id_or_none(message: types.Message) -> int | None:
    return getattr(message, "message_id", None)


def _viewer_cache_key_id(viewer_user_id: int | None) -> int | None:
    return int(viewer_user_id) if viewer_user_id is not None else None


def _feed_source_cache_key(source_code: str, viewer_user_id: int | None) -> tuple[str, int | None]:
    normalized_source = source_code if source_code in FEED_SOURCE_CODES else "r"
    return normalized_source, None


def _feed_cards_for_viewer(cards: list[dict], viewer_user_id: int | None) -> list[dict]:
    if viewer_user_id is None:
        return [dict(item, is_mine=False) for item in cards]
    viewer_id = int(viewer_user_id)
    return [
        dict(item, is_mine=(int(item.get("user_id") or 0) == viewer_id))
        for item in cards
    ]


async def _load_feed_cards(source: str) -> list[dict]:
    # PostgreSQL uses one async connection pool bound to the bot event loop.
    # Running this coroutine via asyncio.run() in a worker thread reuses that
    # pool from a second loop and eventually breaks every DB call with
    # "Lock ... is bound to a different event loop". The query is already
    # asynchronous, so keep it on the application loop.
    return await get_feed_generations(
        limit=FEED_PAGE_LIMIT,
        source=source,
        viewer_user_id=None,
    )


def _profile_feed_cache_key(referral_code: str, viewer_user_id: int | None) -> tuple[str, int | None]:
    return str(referral_code or "").strip().upper(), _viewer_cache_key_id(viewer_user_id)


def _answer_feed_loading_text() -> str:
    return "🖼 Открываю ленту…"


def _feed_nav_label(source_code: str, index: int, photo_index: int) -> str:
    return f"source={source_code} index={index} photo={photo_index}"


def _profile_feed_nav_label(referral_code: str, index: int, photo_index: int) -> str:
    return f"profile={referral_code} index={index} photo={photo_index}"


def _like_refresh_photo_index(cards: list[dict], index: int, photo_index: int, previous_card: dict | None = None) -> int:
    return _reset_photo_index_if_needed(cards, index, photo_index, previous_card)


def _feed_cards_for_source_cached(source_code: str, viewer_user_id: int | None):
    return _feed_cache_get(_feed_cards_cache, _feed_source_cache_key(source_code, viewer_user_id))


def _profile_feed_cards_cached(referral_code: str, viewer_user_id: int | None):
    return _feed_cache_get(_profile_feed_cards_cache, _profile_feed_cache_key(referral_code, viewer_user_id))


def _store_feed_cards_cache(source_code: str, viewer_user_id: int | None, cards: list[dict]) -> None:
    _feed_cache_put(_feed_cards_cache, _feed_source_cache_key(source_code, viewer_user_id), cards)


def _store_profile_feed_cards_cache(referral_code: str, viewer_user_id: int | None, author, cards: list[dict]) -> None:
    _feed_cache_put(_profile_feed_cards_cache, _profile_feed_cache_key(referral_code, viewer_user_id), author, cards)


def _patch_like_caches(updated_card: dict, viewer_user_id: int | None, profile_code: str | None = None) -> None:
    _feed_cache_patch_all_sources(viewer_user_id, updated_card)
    if profile_code:
        _profile_cache_patch_card(profile_code, viewer_user_id, updated_card)


def _remove_feed_card_caches(gen_id: int, viewer_user_id: int | None, profile_code: str | None = None) -> None:
    _feed_cache_remove_all_sources(viewer_user_id, gen_id)
    if profile_code:
        _feed_cache_remove_card(
            _profile_feed_cards_cache,
            _profile_feed_cache_key(profile_code, viewer_user_id),
            gen_id,
        )


def _feed_open_log_data(callback: types.CallbackQuery) -> dict[str, object | None]:
    return {
        "telegram_id": callback.from_user.id if callback.from_user else None,
        "message_id": _message_id_or_none(callback.message) if callback.message else None,
    }


def _safe_photo_index(cards: list[dict], index: int, photo_index: int) -> int:
    card = _current_feed_card(cards, index)
    if not card:
        return 0
    photos_count = max(1, len(_feed_card_photos(card)))
    return photo_index % photos_count


def _feed_viewer_id_from_user(user) -> int | None:
    return getattr(user, "id", None)


def _fresh_feed_cards(cards: list[dict]) -> list[dict]:
    return [dict(item) for item in cards]


def _fresh_profile_cards(cards: list[dict]) -> list[dict]:
    return [dict(item) for item in cards]


def _replace_loading_message_text() -> str:
    return _answer_feed_loading_text()


def _render_feed_replace_message_default() -> bool:
    return True


def _feed_cache_log_hit(kind: str, key) -> None:
    logger.debug("Feed cache hit: %s key=%s", kind, key)


def _feed_cache_log_miss(kind: str, key) -> None:
    logger.debug("Feed cache miss: %s key=%s", kind, key)


def _feed_card_id(card: dict | None) -> int | None:
    return int(card.get("id")) if card and card.get("id") else None


def _use_cached_cards_for_navigation(previous_card: dict | None, cards: list[dict], index: int, photo_index: int) -> int:
    return _reset_photo_index_if_needed(cards, index, photo_index, previous_card)


def _like_success_text() -> str:
    return "❤️ Готово"


def _feed_share_not_found_text() -> str:
    return "Пост не найден"


def _reply_without_threading() -> dict[str, object | None]:
    return {"reply_to_message_id": None}


def _feed_log_duration(label: str, started_at: float, **extra) -> None:
    _log_feed_timing(label, started_at, **extra)


def _bot_username_cache_key(bot: Bot) -> int:
    return int(getattr(bot, "id", 0) or 0)


def _cached_bot_username(bot: Bot) -> str | None:
    return _bot_username_cache.get(_bot_username_cache_key(bot))


def _store_bot_username(bot: Bot, username: str) -> None:
    _bot_username_cache[_bot_username_cache_key(bot)] = username


def _normalize_profile_code(referral_code: str | None) -> str:
    return str(referral_code or "").strip().upper()


def _profile_code_or_none(referral_code: str | None) -> str | None:
    code = _normalize_profile_code(referral_code)
    return code or None


def _feed_cards_cache_view(cards: list[dict]) -> list[dict]:
    return cards


def _profile_cards_cache_view(cards: list[dict]) -> list[dict]:
    return cards


def _feed_cards_copy(cards: list[dict]) -> list[dict]:
    return cards


def _profile_cards_copy(cards: list[dict]) -> list[dict]:
    return cards


def _profile_author_cache_view(author):
    return author


def _should_try_remote_photo_send() -> bool:
    return True


def _should_try_remote_media_edit() -> bool:
    return True


def _feed_fetch_started() -> float:
    return time.monotonic()


def _feed_fetch_finished(label: str, started_at: float, **extra) -> None:
    _feed_log_duration(label, started_at, **extra)


def _profile_feed_fetch_finished(label: str, started_at: float, **extra) -> None:
    _feed_log_duration(label, started_at, **extra)


def _feed_cache_cards_count(cards: list[dict]) -> int:
    return len(cards)


def _feed_log_open(callback: types.CallbackQuery) -> None:
    logger.info("Opening feed from main menu: telegram_id=%s message_id=%s", _feed_open_log_data(callback)["telegram_id"], _feed_open_log_data(callback)["message_id"])


def _feed_answer_loading(callback: types.CallbackQuery):
    return callback.message.answer(_replace_loading_message_text(), **_reply_without_threading())


def _coerce_profile_code(referral_code: str | None) -> str:
    return _normalize_profile_code(referral_code)


def _profile_cache_key(referral_code: str, viewer_user_id: int | None):
    return _profile_feed_cache_key(referral_code, viewer_user_id)


def _feed_cache_key(source_code: str, viewer_user_id: int | None):
    return _feed_source_cache_key(source_code, viewer_user_id)


def _profile_cards_from_cache_item(item):
    return item


def _feed_cards_from_cache_item(item):
    return item


def _message_can_answer(message: types.Message) -> bool:
    return hasattr(message, "answer")


def _maybe_log_feed_cards(source_code: str, viewer_user_id: int | None, cards: list[dict]) -> None:
    logger.debug("Feed cards loaded: source=%s viewer_user_id=%s count=%s", source_code, viewer_user_id, len(cards))


def _maybe_log_profile_cards(referral_code: str, viewer_user_id: int | None, cards: list[dict]) -> None:
    logger.debug("Profile feed cards loaded: referral=%s viewer_user_id=%s count=%s", referral_code, viewer_user_id, len(cards))


def _feed_perf_enabled() -> bool:
    return True


def _profile_feed_perf_enabled() -> bool:
    return True


def _viewer_user_id(value: int | None) -> int | None:
    return _viewer_cache_key_id(value)


def _cacheable_profile_code(referral_code: str | None) -> str:
    return _normalize_profile_code(referral_code)


def _cacheable_source_code(source_code: str) -> str:
    return source_code if source_code in FEED_SOURCE_CODES else "r"


def _like_reuse_index(cards: list[dict], liked: dict, fallback_index: int) -> int:
    return next((i for i, item in enumerate(cards) if item.get("id") == liked.get("id")), fallback_index)


def _profile_like_reuse_index(cards: list[dict], liked: dict, fallback_index: int) -> int:
    return next((i for i, item in enumerate(cards) if item.get("id") == liked.get("id")), fallback_index)


def _noop_if_empty_cache_item(item):
    return item


def _feed_cache_item_cards(item):
    return item[-1]


def _profile_cache_item_author(item):
    return item[0]


def _profile_cache_item_cards(item):
    return item[1]


def _feed_cache_set_cards(source_code: str, viewer_user_id: int | None, cards: list[dict]) -> None:
    _store_feed_cards_cache(source_code, viewer_user_id, cards)


def _profile_cache_set_cards(referral_code: str, viewer_user_id: int | None, author, cards: list[dict]) -> None:
    _store_profile_feed_cards_cache(referral_code, viewer_user_id, author, cards)


def _feed_cache_cards(source_code: str, viewer_user_id: int | None):
    item = _feed_cards_for_source_cached(source_code, viewer_user_id)
    return item[0] if item else None


def _profile_cache_cards(referral_code: str, viewer_user_id: int | None):
    item = _profile_feed_cards_cached(referral_code, viewer_user_id)
    return item if item else None


def _render_cards_started() -> float:
    return time.monotonic()


def _render_cards_finished(label: str, started_at: float, **extra) -> None:
    _feed_log_duration(label, started_at, **extra)


def _refresh_like_caches(updated_card: dict, viewer_user_id: int | None, profile_code: str | None = None) -> None:
    _patch_like_caches(updated_card, viewer_user_id, profile_code=profile_code)


def _loading_message_label() -> str:
    return _replace_loading_message_text()


def _feed_render_uses_existing_media(message: types.Message, replace_message: bool) -> bool:
    return _can_edit_feed_message(message, replace_message)


def _current_cards_card(cards: list[dict], index: int) -> dict | None:
    return _current_feed_card(cards, index)


def _profile_code_value(profile_code: str | None) -> str | None:
    return _profile_code_or_none(profile_code)


def _message_delete_safe(message: types.Message):
    return message.delete()


def _message_answer_loading(message: types.Message):
    return message.answer(_loading_message_label(), **_reply_without_threading())


def _message_answer_photo_remote(message: types.Message, photo_url: str, caption: str, markup):
    return message.answer_photo(photo=photo_url, caption=caption, reply_markup=markup, parse_mode="HTML")


def _message_answer_photo_local(message: types.Message, photo, caption: str, markup):
    return message.answer_photo(photo=photo, caption=caption, reply_markup=markup, parse_mode="HTML")


def _message_edit_media_photo(message: types.Message, photo_url: str, caption: str, markup):
    return message.edit_media(media=types.InputMediaPhoto(media=photo_url, caption=caption, parse_mode="HTML"), reply_markup=markup)


def _message_edit_media_video(message: types.Message, photo_url: str, caption: str, markup):
    return message.edit_media(media=types.InputMediaVideo(media=photo_url, caption=caption, parse_mode="HTML", supports_streaming=True), reply_markup=markup)


def _message_edit_media_photo_local(message: types.Message, photo, caption: str, markup):
    return message.edit_media(media=types.InputMediaPhoto(media=photo, caption=caption, parse_mode="HTML"), reply_markup=markup)


def _message_edit_text_feed(message: types.Message, text: str, markup):
    return message.edit_text(text, reply_markup=markup, parse_mode="HTML")


def _message_answer_text_feed(message: types.Message, text: str, markup):
    return message.answer(text, reply_markup=markup, parse_mode="HTML")


def _feed_profile_label(profile_code: str | None) -> str:
    return profile_code or ""


def _feed_cards_prev_card(cards: list[dict], index: int) -> dict | None:
    return _current_feed_card(cards, index)


def _feed_cards_next_photo_index(cards: list[dict], index: int, photo_index: int, previous_card: dict | None = None) -> int:
    return _reset_photo_index_if_needed(cards, index, photo_index, previous_card)


def _feed_message_id(message: types.Message) -> int | None:
    return _message_id_or_none(message)


def _feed_username_cache_size() -> int:
    return len(_bot_username_cache)


def _feed_cards_cache_size() -> int:
    return len(_feed_cards_cache)


def _profile_cards_cache_size() -> int:
    return len(_profile_feed_cards_cache)


def _feed_navigation_keep_photo_index(cards: list[dict], index: int, photo_index: int, previous_card: dict | None = None) -> int:
    return _reset_photo_index_if_needed(cards, index, photo_index, previous_card)


def _render_profile_keep_photo_index(cards: list[dict], index: int, photo_index: int, previous_card: dict | None = None) -> int:
    return _reset_photo_index_if_needed(cards, index, photo_index, previous_card)


def _feed_cache_update_after_like(updated_card: dict, viewer_user_id: int | None, profile_code: str | None = None) -> None:
    _patch_like_caches(updated_card, viewer_user_id, profile_code=profile_code)


def _cached_cards_or_none(source_code: str, viewer_user_id: int | None):
    return _feed_cards_for_source_cached(source_code, viewer_user_id)


def _cached_profile_or_none(referral_code: str, viewer_user_id: int | None):
    return _profile_feed_cards_cached(referral_code, viewer_user_id)


def _set_cached_cards(source_code: str, viewer_user_id: int | None, cards: list[dict]) -> None:
    _store_feed_cards_cache(source_code, viewer_user_id, cards)


def _set_cached_profile(referral_code: str, viewer_user_id: int | None, author, cards: list[dict]) -> None:
    _store_profile_feed_cards_cache(referral_code, viewer_user_id, author, cards)


def _like_message_not_found() -> str:
    return _feed_share_not_found_text()


def _feed_loading_kwargs() -> dict[str, object | None]:
    return _reply_without_threading()


def _feed_loading_enabled() -> bool:
    return True


def _bot_username_cached(bot: Bot) -> str | None:
    return _cached_bot_username(bot)


def _bot_username_store(bot: Bot, username: str) -> None:
    _store_bot_username(bot, username)


def _profile_cache_view(referral_code: str, viewer_user_id: int | None):
    return _profile_feed_cards_cached(referral_code, viewer_user_id)


def _feed_cache_view(source_code: str, viewer_user_id: int | None):
    return _feed_cards_for_source_cached(source_code, viewer_user_id)


def _cache_like_sources(updated_card: dict, viewer_user_id: int | None, profile_code: str | None = None) -> None:
    _patch_like_caches(updated_card, viewer_user_id, profile_code=profile_code)


def _feed_start_timer() -> float:
    return time.monotonic()


def _feed_stop_timer(label: str, started_at: float, **extra) -> None:
    _feed_log_duration(label, started_at, **extra)


def _profile_stop_timer(label: str, started_at: float, **extra) -> None:
    _feed_log_duration(label, started_at, **extra)


def _feed_key(source_code: str, viewer_user_id: int | None):
    return _feed_source_cache_key(source_code, viewer_user_id)


def _profile_key(referral_code: str, viewer_user_id: int | None):
    return _profile_feed_cache_key(referral_code, viewer_user_id)


def _normalize_source_code(source_code: str) -> str:
    return source_code if source_code in FEED_SOURCE_CODES else "r"


def _cache_hit_cards(kind: str, key, cards: list[dict]) -> None:
    _feed_cache_log_hit(kind, key)


def _cache_miss(kind: str, key) -> None:
    _feed_cache_log_miss(kind, key)


def _feed_query_label(source_code: str, viewer_user_id: int | None) -> str:
    return f"source={source_code} viewer={viewer_user_id}"


def _profile_query_label(referral_code: str, viewer_user_id: int | None) -> str:
    return f"referral={referral_code} viewer={viewer_user_id}"


def _previous_card_for_navigation(cards: list[dict], index: int) -> dict | None:
    return _current_feed_card(cards, index)


def _render_profile_previous_card(cards: list[dict], index: int) -> dict | None:
    return _current_feed_card(cards, index)


def _invalidate_feed_and_profile_caches() -> None:
    _clear_feed_caches()


def _store_cards_from_source(source_code: str, viewer_user_id: int | None, cards: list[dict]) -> None:
    _store_feed_cards_cache(source_code, viewer_user_id, cards)


def _store_cards_from_profile(referral_code: str, viewer_user_id: int | None, author, cards: list[dict]) -> None:
    _store_profile_feed_cards_cache(referral_code, viewer_user_id, author, cards)


def _update_card_in_caches(updated_card: dict, viewer_user_id: int | None, profile_code: str | None = None) -> None:
    _patch_like_caches(updated_card, viewer_user_id, profile_code=profile_code)


def _is_same_card_navigation(previous_card: dict | None, current_card: dict | None) -> bool:
    return _should_preserve_photo_index(previous_card, current_card)


def _feed_cards_current(cards: list[dict], index: int) -> dict | None:
    return _current_feed_card(cards, index)


def _profile_cards_current(cards: list[dict], index: int) -> dict | None:
    return _current_feed_card(cards, index)


def _feed_view_cards(cards: list[dict]) -> list[dict]:
    return cards


def _profile_view_cards(cards: list[dict]) -> list[dict]:
    return cards


def _profile_keep_photo_index(cards: list[dict], index: int, photo_index: int, previous_card: dict | None = None) -> int:
    return _reset_photo_index_if_needed(cards, index, photo_index, previous_card)


def _feed_keep_photo_index(cards: list[dict], index: int, photo_index: int, previous_card: dict | None = None) -> int:
    return _reset_photo_index_if_needed(cards, index, photo_index, previous_card)


def _maybe_use_remote_edit() -> bool:
    return True


def _maybe_use_remote_send() -> bool:
    return True


def _feed_cache_entry_cards(entry):
    return entry[0] if entry else None


def _profile_cache_entry(entry):
    return entry if entry else None


def _cache_viewer(viewer_user_id: int | None) -> int | None:
    return _viewer_cache_key_id(viewer_user_id)


def _feed_cache_profile_code(profile_code: str | None) -> str | None:
    return _profile_code_or_none(profile_code)


def _like_refreshed_index(cards: list[dict], liked: dict, index: int) -> int:
    return next((i for i, item in enumerate(cards) if item.get("id") == liked.get("id")), index)


def _profile_like_refreshed_index(cards: list[dict], liked: dict, index: int) -> int:
    return next((i for i, item in enumerate(cards) if item.get("id") == liked.get("id")), index)


def _feed_message_has_media(message: types.Message) -> bool:
    return _message_has_media(message)


def _feed_message_replace_mode(message: types.Message, replace_message: bool) -> bool:
    return _feed_replace_mode(message, replace_message)


def _feed_message_editable(message: types.Message, replace_message: bool) -> bool:
    return _can_edit_feed_message(message, replace_message)


def _feed_loading_message_text() -> str:
    return _answer_feed_loading_text()


def _log_cache_sizes() -> None:
    logger.debug("Feed cache sizes: source=%s profile=%s username=%s", len(_feed_cards_cache), len(_profile_feed_cards_cache), len(_bot_username_cache))


def _noop_cache_log() -> None:
    return None


def _should_reset_photo_index(previous_card: dict | None, current_card: dict | None) -> bool:
    return not _should_preserve_photo_index(previous_card, current_card)


def _cache_cards_after_fetch(source_code: str, viewer_user_id: int | None, cards: list[dict]) -> None:
    _store_feed_cards_cache(source_code, viewer_user_id, cards)


def _cache_profile_after_fetch(referral_code: str, viewer_user_id: int | None, author, cards: list[dict]) -> None:
    _store_profile_feed_cards_cache(referral_code, viewer_user_id, author, cards)


def _cache_like_update(updated_card: dict, viewer_user_id: int | None, profile_code: str | None = None) -> None:
    _patch_like_caches(updated_card, viewer_user_id, profile_code=profile_code)


def _message_answer_no_reply(message: types.Message, text: str):
    return message.answer(text, reply_to_message_id=None)


def _feed_log_opening(callback: types.CallbackQuery) -> None:
    data = _feed_open_log_data(callback)
    logger.info("Opening feed from main menu: telegram_id=%s message_id=%s", data["telegram_id"], data["message_id"])


def _feed_render_key(source_code: str, viewer_user_id: int | None) -> tuple[str, int | None]:
    return _feed_source_cache_key(source_code, viewer_user_id)


def _profile_render_key(referral_code: str, viewer_user_id: int | None) -> tuple[str, int | None]:
    return _profile_feed_cache_key(referral_code, viewer_user_id)


def _profile_referral_code(referral_code: str | None) -> str:
    return _normalize_profile_code(referral_code)


def _feed_source_value(source_code: str) -> str:
    return _normalize_source_code(source_code)


def _cached_feed_cards(source_code: str, viewer_user_id: int | None):
    item = _feed_cards_for_source_cached(source_code, viewer_user_id)
    return item[0] if item else None


def _cached_profile_feed(referral_code: str, viewer_user_id: int | None):
    return _profile_feed_cards_cached(referral_code, viewer_user_id)


def _update_like_cache(updated_card: dict, viewer_user_id: int | None, profile_code: str | None = None) -> None:
    _patch_like_caches(updated_card, viewer_user_id, profile_code=profile_code)


def _timing(label: str, started_at: float, **extra):
    _feed_log_duration(label, started_at, **extra)


def _reply_kwargs_no_thread() -> dict[str, object | None]:
    return {"reply_to_message_id": None}


def _menu_feed_loading_message() -> str:
    return _answer_feed_loading_text()


def _profile_loading_label() -> str:
    return _answer_feed_loading_text()


def _cards_match(previous_card: dict | None, current_card: dict | None) -> bool:
    return _should_preserve_photo_index(previous_card, current_card)


def _cards_reset_photo_index(cards: list[dict], index: int, photo_index: int, previous_card: dict | None = None) -> int:
    return _reset_photo_index_if_needed(cards, index, photo_index, previous_card)


def _like_cards_index(cards: list[dict], liked: dict, fallback: int) -> int:
    return next((i for i, item in enumerate(cards) if item.get("id") == liked.get("id")), fallback)


def _profile_cards_index(cards: list[dict], liked: dict, fallback: int) -> int:
    return next((i for i, item in enumerate(cards) if item.get("id") == liked.get("id")), fallback)


def _feed_open_started() -> float:
    return time.monotonic()


def _feed_open_finished(label: str, started_at: float, **extra) -> None:
    _feed_log_duration(label, started_at, **extra)


def _profile_open_finished(label: str, started_at: float, **extra) -> None:
    _feed_log_duration(label, started_at, **extra)


def _should_send_loading_message() -> bool:
    return True


def _message_has_answer(message: types.Message) -> bool:
    return hasattr(message, "answer")


def _cacheable_viewer(viewer_user_id: int | None) -> int | None:
    return _viewer_cache_key_id(viewer_user_id)


def _like_cache_patch(updated_card: dict, viewer_user_id: int | None, profile_code: str | None = None) -> None:
    _patch_like_caches(updated_card, viewer_user_id, profile_code=profile_code)


def _message_loading_send(message: types.Message):
    return message.answer(_answer_feed_loading_text(), reply_to_message_id=None)


def _feed_log_cache_event(kind: str, key) -> None:
    logger.debug("Feed cache event: %s key=%s", kind, key)


def _feed_cards_cached_copy(source_code: str, viewer_user_id: int | None):
    item = _feed_cards_for_source_cached(source_code, viewer_user_id)
    return item[0] if item else None


def _profile_cards_cached_copy(referral_code: str, viewer_user_id: int | None):
    return _profile_feed_cards_cached(referral_code, viewer_user_id)


def _source_cards_key(source_code: str, viewer_user_id: int | None):
    return _feed_source_cache_key(source_code, viewer_user_id)


def _referral_cards_key(referral_code: str, viewer_user_id: int | None):
    return _profile_feed_cache_key(referral_code, viewer_user_id)


def _profile_referral(referral_code: str | None) -> str:
    return _normalize_profile_code(referral_code)


def _source_code_value(source_code: str) -> str:
    return _normalize_source_code(source_code)


def _is_feed_cache_fresh(entry) -> bool:
    return bool(entry)


def _is_profile_cache_fresh(entry) -> bool:
    return bool(entry)


def _feed_fetch_log(source_code: str, viewer_user_id: int | None, count: int) -> None:
    logger.debug("Fetched feed cards: source=%s viewer=%s count=%s", source_code, viewer_user_id, count)


def _profile_fetch_log(referral_code: str, viewer_user_id: int | None, count: int) -> None:
    logger.debug("Fetched profile cards: referral=%s viewer=%s count=%s", referral_code, viewer_user_id, count)


def _feed_keyboard_copy_text(username: str, gen_id: int, referral_code: str) -> str:
    return _feed_share_link(username, gen_id, referral_code)


def _feed_message_is_bot(message: types.Message) -> bool:
    return bool(getattr(getattr(message, "from_user", None), "is_bot", False))


def _feed_answer_kwargs() -> dict[str, object | None]:
    return {"reply_to_message_id": None}


def _feed_loading_msg() -> str:
    return _answer_feed_loading_text()


def _cached_username(bot: Bot) -> str | None:
    return _cached_bot_username(bot)


def _store_username(bot: Bot, username: str) -> None:
    _store_bot_username(bot, username)



def _should_log_edit_warning(error: Exception) -> bool:
    if isinstance(error, TelegramBadRequest):
        message = str(error).lower()
        if "there is no text in the message to edit" in message:
            return False
    return True


async def _safe_callback_answer(callback: types.CallbackQuery, text: str | None = None, *, show_alert: bool = False) -> None:
    try:
        await callback.answer(text=text, show_alert=show_alert)
    except TelegramBadRequest as e:
        error_msg = str(e).lower()
        if "query is too old" in error_msg or "query id is invalid" in error_msg:
            logger.info("Ignoring stale callback answer for user_id=%s data=%s: %s", callback.from_user.id if callback.from_user else None, callback.data, e)
            return
        raise


def _partner_withdraw_admin_keyboard(withdrawal_id: int) -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup(
        inline_keyboard=[
            [
                types.InlineKeyboardButton(
                    text="✅ Подтвердить",
                    callback_data=f"partner_withdraw_approve_{withdrawal_id}",
                ),
                types.InlineKeyboardButton(
                    text="❌ Отменить",
                    callback_data=f"partner_withdraw_cancel_{withdrawal_id}",
                ),
            ]
        ]
    )


async def _notify_admins_about_partner_withdrawal(
    bot: Bot, withdrawal_data: dict
) -> None:
    if not config.admin_ids:
        logger.warning("Partner withdrawal request created, but ADMIN_IDS is empty")
        return

    text = (
        "💸 <b>Новая заявка на вывод партнёра</b>\n\n"
        f"ID заявки: <code>{withdrawal_data['id']}</code>\n"
        f"Telegram ID: <code>{withdrawal_data['telegram_id']}</code>\n"
        f"Сумма: <code>{withdrawal_data['amount_rub']:.2f}</code> ₽\n"
        f"Фактический баланс: <code>{withdrawal_data['current_balance_rub']:.2f}</code> ₽\n"
        f"Останется доступно после этой заявки: <code>{withdrawal_data['remaining_available_rub']:.2f}</code> ₽\n"
        f"Реквизиты:\n<code>{withdrawal_data['requisites']}</code>"
    )

    for admin_id in config.admin_ids:
        try:
            await bot.send_message(
                admin_id,
                text,
                reply_markup=_partner_withdraw_admin_keyboard(withdrawal_data["id"]),
                parse_mode="HTML",
            )
        except Exception:
            logger.exception(
                "Failed to notify admin %s about partner withdrawal %s",
                admin_id,
                withdrawal_data["id"],
            )


def _clean_telegram_username(username) -> str:
    return str(username or "").strip().lstrip("@")


def _profile_display_name(profile) -> str:
    if not profile:
        return ""

    full_name = str(getattr(profile, "full_name", "") or "").strip()
    if full_name:
        return full_name

    parts = [
        str(value).strip()
        for value in (
            getattr(profile, "first_name", None),
            getattr(profile, "last_name", None),
        )
        if value and str(value).strip()
    ]
    return " ".join(parts)


async def _notify_partner_about_new_referral(
    bot: Bot,
    *,
    referrer_telegram_id: int,
    referred: types.User | None,
) -> bool:
    """Отправляет уведомление о новом реферале. Возвращает True если отправлено, False если пропущено."""
    referred_id = getattr(referred, "id", None)

    # Уведомление отправляется всегда при успешной привязке реферала.
    # Раньше был фильтр age > 300 секунд (для предотвращения спама существующим),
    # но он блокировал уведомления для реальных сценариев.
    if referred_id:
        try:
            db_user = await get_or_create_user(referred_id)
        except Exception:
            logger.debug(
                "Failed to check user for referral notify: user_id=%s",
                referred_id,
                exc_info=True,
            )
    referred_username = _clean_telegram_username(getattr(referred, "username", None))
    referred_name = _profile_display_name(referred)

    if referred_id and not referred_username:
        try:
            stored_referred = await get_or_create_user(int(referred_id))
        except Exception:
            logger.debug(
                "Unable to load stored referral profile for %s",
                referred_id,
                exc_info=True,
            )
        else:
            referred_username = _clean_telegram_username(stored_referred.username)
            referred_name = referred_name or _profile_display_name(stored_referred)

    referred_name = html.escape(referred_name or "Новый пользователь")
    referred_username_line = (
        f"\n@{html.escape(referred_username)}" if referred_username else ""
    )
    text = (
        "🎉 <b>Новый реферал</b>\n\n"
        f"К вам присоединился: <b>{referred_name}</b>{referred_username_line}\n\n"
        f"Бонус <code>{PARTNER_INVITER_BONUS}</code>🍌 будет начислен после первой "
        "генерации реферала, принятой сервисом в работу. "
        "Партнёрские начисления с оплат появятся в вашей статистике."
    )

    try:
        await bot.send_message(referrer_telegram_id, text, parse_mode="HTML")
        return True
    except TelegramBadRequest as e:
        logger.info(
            "Failed to notify partner %s about new referral %s: %s",
            referrer_telegram_id,
            referred_id,
            e,
        )
    except Exception:
        logger.exception(
            "Failed to notify partner %s about new referral %s",
            referrer_telegram_id,
            referred_id,
        )
    return False


# Состояния для ИИ-ассистента
class AIAssistantStates(StatesGroup):
    """Состояния для ИИ-ассистента"""

    main_menu = State()  # Пользователь в главном меню
    settings = State()  # Пользователь в настройках
    waiting_for_message = State()  # Ожидание сообщения от пользователя


# ⭐ ВАЖНО: Все обработчики сообщений в common.py должны иметь StateFilter(None)
# чтобы работать только когда пользователь НЕ в FSM-состоянии
# Иначе они перехватят сообщения ДО FSM-хэндлеров в generation_router


# Хранилище для быстрого доступа к последнему меню пользователя
# user_id -> "main_menu" | "settings" | None
_user_last_menu = {}

AI_ASSISTANT_AUDIO_MIME_TYPES = (
    "audio/mpeg",
    "audio/mp3",
    "audio/wav",
    "audio/x-wav",
    "audio/wave",
    "audio/aac",
    "audio/aiff",
    "audio/x-aiff",
    "audio/ogg",
    "audio/oga",
    "audio/flac",
    "audio/x-flac",
    "audio/webm",
    "audio/mp4",
    "audio/x-m4a",
)

AI_ASSISTANT_AUDIO_FORMATS = {
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/aac": "aac",
    "audio/aiff": "aiff",
    "audio/x-aiff": "aiff",
    "audio/ogg": "ogg",
    "audio/oga": "ogg",
    "audio/flac": "flac",
    "audio/x-flac": "flac",
    "audio/webm": "webm",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
}


def _set_user_menu(user_id: int, menu: str):
    """Устанавливает последнее посещённое меню пользователя"""
    _user_last_menu[user_id] = menu


def _get_user_menu(user_id: int) -> str:
    """Получает последнее посещённое меню пользователя"""
    return _user_last_menu.get(user_id)


def _build_main_menu_text(user_credits: int, referral_bonus_text: str = "") -> str:
    bonus_block = f"\n{referral_bonus_text.strip()}\n" if referral_bonus_text else "\n"
    return (
        "🏠 <b>NEUROMIX</b>\n"
        "Привет! Я — твой AI-помощник для создания контента.\n"
        "Могу сгенерировать фото, видео и анимацию по тексту или референсам.\n"
        "Просто выбери, что хочешь сделать 👇\n\n"
        "<b>Что умею</b>\n"
        "🖼 Создать фото — опиши, что хочешь увидеть\n"
        "🎬 Создать видео — текст, фото или видео в ролик\n"
        "🎭 Оживить фото — перенести движение на персонажа\n"
        "🔁 Изменить фото — заменить фон, одежду, детали\n"
        "📸 Промпт по фото — нейросеть опишет твой снимок\n"
        "📱 Лента — смотри работы других пользователей\n"
        "📚 Библиотека промптов — готовые запросы на все случаи\n"
        "🤖 Помощник — подберёт модель и поможет с запросом\n\n"
        f"🍌 <b>Баланс:</b> <code>{user_credits}</code> бананов"
        f"{bonus_block}"
        f"🎁 <b>Новым пользователям — {PARTNER_NEW_USER_BONUS} бананов в подарок!</b>\n"
        "<i>Просто выбери, что сделать, и нажми кнопку ниже 👇</i>"
    )


def _build_balance_text(stats: dict) -> str:
    return (
        "💎 <b>Баланс и статистика</b>\n\n"
        f"• Сейчас на балансе: <code>{stats['credits']}</code> бананов\n"
        f"• Всего запусков: <code>{stats['generations']}</code>\n"
        f"• Всего потрачено: <code>{stats['total_spent']}</code> бананов\n"
        f"• Вы с нами с: <code>{stats['member_since']}</code>\n"
        f"• Приглашено друзей: <code>{stats.get('referrals_count', 0)}</code>\n"
        f"• Заработано по приглашениям: <code>{stats.get('referral_earned', 0)}</code>"
    )


def _build_settings_text() -> str:
    return (
        "⚙️ <b>Настройки</b>\n"
        "Здесь можно выбрать модели по умолчанию и уведомления.\n\n"
        "<b>Что можно настроить</b>\n"
        "• фото\n"
        "• видео из текста\n"
        "• видео из фото\n"
        "• основной сервис для картинок\n"
        "• уведомления о покупках рефералов\n\n"
        "<i>Текущий выбор отмечен в кнопках ниже.</i>"
    )


def _build_motion_control_menu_text(user_credits: int) -> str:
    return (
        "🎬 <b>Motion Control</b>\n"
        "Этот режим переносит движение из видео на фото.\n\n"
        "<b>Как это работает</b>\n"
        "1. Загрузите фото\n"
        "2. Добавьте видео с движением\n"
        "3. Получите анимированный результат\n\n"
        f"🍌 <b>Баланс:</b> <code>{user_credits}</code> бананов\n\n"
        "<i>Ниже выберите подходящий вариант.</i>"
    )


def _build_motion_control_step_text(title: str, cost: int) -> str:
    return (
        f"{title}\n"
        f"🍌 <b>Стоимость:</b> <code>{cost}</code>\n\n"
        "<b>Шаг 1. Фото персонажа</b>\n"
        "Загрузите фото или картинку, которую нужно оживить.\n\n"
        "Подойдёт:\n"
        "• фото человека\n"
        "• персонаж или иллюстрация\n"
        "• любой объект, которому нужно передать движение"
    )


FEED_PAGE_LIMIT = 200
PROMPT_PAGE_LIMIT = 24
FEED_PREVIEW_MAX_BYTES = 9 * 1024 * 1024
FEED_PREVIEW_MAX_SIDE = 1800

FEED_SOURCE_CODES = {
    "r": "recent",
    "d": "top_day",
    "t": "top",
}
PROMPT_MODE_CODES = {
    "u": "top",
    "p": "popular",
    "n": "new",
}


def _parse_int(value, default: int = 0) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return default


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(value, high))


def _short_text(value: str, limit: int) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return f"{text[: max(0, limit - 1)].rstrip()}…"


def _feed_source_label(source_code: str) -> str:
    return {
        "r": "Новые",
        "d": "Топ дня",
        "t": "Топ",
        "m": "Профиль",
    }.get(source_code, "Новые")


def _prompt_mode_label(mode_code: str) -> str:
    return {
        "u": "Лучшие",
        "p": "Популярные",
        "n": "Новые",
    }.get(mode_code, "Лучшие")


def _message_has_media(message: types.Message) -> bool:
    return bool(
        getattr(message, "photo", None)
        or getattr(message, "video", None)
        or getattr(message, "animation", None)
        or getattr(message, "voice", None)
        or getattr(message, "audio", None)
        or getattr(message, "document", None)
    )


def _ai_assistant_message_text(message: types.Message) -> str:
    return str(
        getattr(message, "text", None)
        or getattr(message, "caption", None)
        or ""
    ).strip()


def _ai_assistant_audio_media(message: types.Message):
    if getattr(message, "voice", None):
        return message.voice
    if getattr(message, "audio", None):
        return message.audio
    document = getattr(message, "document", None)
    if document and getattr(document, "mime_type", None) in AI_ASSISTANT_AUDIO_MIME_TYPES:
        return document
    return None


def _ai_assistant_audio_mime_type(message: types.Message) -> str:
    if getattr(message, "voice", None):
        return "audio/ogg"
    if getattr(message, "audio", None):
        return message.audio.mime_type or "audio/mpeg"
    document = getattr(message, "document", None)
    if document:
        mime_type = document.mime_type or ""
        if not mime_type:
            mime_type = mimetypes.guess_type(getattr(document, "file_name", "") or "")[0] or ""
        return mime_type or "audio/mpeg"
    return "audio/ogg"


def _ai_assistant_audio_format(mime_type: str) -> str:
    value = (mime_type or "").split(";", 1)[0].strip().lower()
    return AI_ASSISTANT_AUDIO_FORMATS.get(value, "")


async def _download_ai_assistant_audio(message: types.Message) -> tuple[bytes, str, str]:
    media = _ai_assistant_audio_media(message)
    if not media:
        raise ValueError("assistant audio media is required")

    file_size = getattr(media, "file_size", 0) or 0
    if file_size and file_size > config.PHOTO_PROMPT_MAX_AUDIO_BYTES:
        raise ValueError("assistant audio is too large")

    file = await message.bot.get_file(media.file_id)
    audio_io = await message.bot.download_file(file.file_path)
    audio_bytes = audio_io.read()
    if len(audio_bytes) > config.PHOTO_PROMPT_MAX_AUDIO_BYTES:
        raise ValueError("assistant audio is too large")

    mime_type = _ai_assistant_audio_mime_type(message)
    audio_format = _ai_assistant_audio_format(mime_type)
    if not audio_format:
        raise ValueError("assistant audio mime type is not supported")

    return audio_bytes, mime_type, audio_format


def _ai_assistant_audio_error_text(error: Exception) -> str:
    message = str(error).lower()
    if "too large" in message:
        max_mb = max(1, config.PHOTO_PROMPT_MAX_AUDIO_BYTES // (1024 * 1024))
        return f"⚠️ Аудио слишком большое. Отправьте файл до {max_mb}MB."
    if "not supported" in message:
        return "⚠️ Этот аудиоформат не поддерживается. Лучше отправьте голосовое Telegram или mp3/ogg/wav."
    return "⚠️ Не удалось прочитать аудио. Попробуйте отправить голосовое ещё раз."


ADMIN_ASSISTANT_FINANCE_SECTIONS = {
    "topups": ("пополн", "оплат", "платеж", "topup"),
    "deductions": ("списан", "списания", "потрат", "deduct"),
    "referrals_l1": ("1 линия", "первая линия", "l1"),
    "referrals_l2": ("2 линия", "вторая линия", "l2"),
    "partner_commissions": ("начислен", "комисс", "commission"),
    "withdrawals": ("вывод", "withdraw"),
}

ADMIN_ASSISTANT_PROMPT_STATUSES = {
    "pending": ("на провер", "ожида", "pending"),
    "approved": ("опублик", "одобрен", "approved"),
    "rejected": ("отклон", "rejected"),
    "deactivated": ("скрыт", "деактив", "deactivated"),
    "all": ("все", "all"),
}


def _ai_admin_keyboard() -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup(
        inline_keyboard=[
            [
                types.InlineKeyboardButton(
                    text="📊 Статистика", callback_data="admin_stats"
                ),
                types.InlineKeyboardButton(
                    text="📒 Финансы", callback_data="admin_finance"
                ),
            ],
            [
                types.InlineKeyboardButton(
                    text="👥 Пользователи", callback_data="admin_users"
                ),
                types.InlineKeyboardButton(
                    text="🎟 Промокоды", callback_data="admin_promocodes"
                ),
            ],
            [
                types.InlineKeyboardButton(
                    text="📚 Промпты", callback_data="admin_prompts"
                ),
                types.InlineKeyboardButton(
                    text="💸 Цены", callback_data="admin_prices"
                ),
            ],
            [
                types.InlineKeyboardButton(
                    text="🔧 Админ-панель", callback_data="admin_back"
                ),
                types.InlineKeyboardButton(
                    text="🏠 Главное меню", callback_data="back_main"
                ),
            ],
        ]
    )


def _ai_admin_single_action_keyboard(
    text: str,
    callback_data: str,
) -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup(
        inline_keyboard=[
            [types.InlineKeyboardButton(text=text, callback_data=callback_data)],
            [
                types.InlineKeyboardButton(
                    text="🛠 Админ-функции", callback_data="ai_admin_help"
                ),
                types.InlineKeyboardButton(
                    text="🏠 Главное меню", callback_data="back_main"
                ),
            ],
        ]
    )


def _normalize_ai_admin_text(value: str) -> str:
    return str(value or "").strip().lower().replace("ё", "е")


def _ai_admin_contains_any(text: str, needles: tuple[str, ...]) -> bool:
    return any(needle in text for needle in needles)


def _ai_admin_extract_telegram_id(text: str) -> int | None:
    # Telegram IDs are usually long; keep this broad enough for old accounts.
    for match in re.finditer(r"(?<!\d)(\d{4,15})(?!\d)", text):
        try:
            return int(match.group(1))
        except ValueError:
            continue
    return None


def _ai_admin_extract_prompt_id(text: str) -> int | None:
    patterns = (
        r"(?:промпт|prompt)\s*#?\s*(\d{1,10})",
        r"#\s*(\d{1,10})",
        r"(?:id|айди)\s*[:#]?\s*(\d{1,10})",
    )
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return int(match.group(1))
    return None


def _ai_admin_extract_promo_code(raw_text: str) -> str | None:
    if not re.search(r"\b(?:промокод|promo|код)\b", raw_text, flags=re.IGNORECASE):
        return None
    match = re.search(
        r"(?:промокод|promo|код)\s*[:#-]?\s*([0-9A-Za-zА-Яа-яЁё_-]{2,32})",
        raw_text,
        flags=re.IGNORECASE,
    )
    if match:
        code = match.group(1)
        if code.lower().replace("ё", "е") not in {"промокод", "код", "статистика"}:
            return code
    return None


async def _ai_admin_user_exists(telegram_id: int) -> bool:
    async with db_backend.connect(DATABASE_PATH) as db:
        cursor = await db.execute(
            "SELECT 1 FROM users WHERE telegram_id = ? LIMIT 1",
            (telegram_id,),
        )
        return await cursor.fetchone() is not None


def _format_ai_admin_help() -> str:
    return (
        "🛠 <b>Админ-функции BotAI</b>\n\n"
        "Можно писать обычным текстом:\n"
        "• <code>статистика</code> — общая сводка\n"
        "• <code>финансы</code>, <code>пополнения</code>, "
        "<code>списания</code>, <code>выводы</code>\n"
        "• <code>пользователь 123456789</code> — карточка и кнопки баланса\n"
        "• <code>партнер 123456789</code> — партнёрская карточка\n"
        "• <code>промокод SALE10</code> — статистика по коду\n"
        "• <code>промпт #12</code> или <code>промпты на проверке</code>\n\n"
        "Операции, которые меняют данные, открываются через защищённые кнопки админ-панели."
    )


def _format_ai_admin_stats(stats: dict) -> str:
    return (
        "🔧 <b>Админ-сводка</b>\n\n"
        f"• Пользователей: <code>{stats['total_users']}</code>\n"
        f"• Генераций: <code>{stats['total_generations']}</code>\n"
        f"• Транзакций: <code>{stats['total_transactions']}</code>\n"
        f"• Выручка: <code>{stats['total_revenue']:.0f}</code> ₽\n"
        f"• Пакетных задач: <code>{stats.get('total_batch_jobs', 0)}</code>\n"
        f"• Рефералов: <code>{stats.get('total_referrals', 0)}</code>"
    )


def _format_ai_admin_user_stats(telegram_id: int, stats: dict) -> str:
    return f"""
👤 <b>Пользователь</b>

🆔 Telegram ID: <code>{telegram_id}</code>
💰 Баланс: <code>{stats['credits']}</code> бананов
📊 Генераций: <code>{stats['generations']}</code>
💸 Потрачено: <code>{stats['total_spent']}</code>
📅 Регистрация: <code>{stats['member_since']}</code>
🤝 Рефералов: <code>{stats['referrals_count']}</code>
🎁 Заработано по рефке: <code>{stats['referral_earned']}</code> 🍌
🔗 Рефкод: <code>{stats['referral_code'] or '—'}</code>

Для изменения баланса используйте кнопки ниже.
""".strip()


def _ai_admin_user_keyboard(telegram_id: int) -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup(
        inline_keyboard=[
            [
                types.InlineKeyboardButton(
                    text="➕ Добавить бананы",
                    callback_data=f"admin_add_credits_{telegram_id}",
                )
            ],
            [
                types.InlineKeyboardButton(
                    text="➖ Списать бананы",
                    callback_data=f"admin_deduct_credits_{telegram_id}",
                )
            ],
            [
                types.InlineKeyboardButton(
                    text="🤝 Реферальная статистика",
                    callback_data=f"admin_partner_view_{telegram_id}",
                )
            ],
            [
                types.InlineKeyboardButton(
                    text="🛠 Админ-функции", callback_data="ai_admin_help"
                ),
                types.InlineKeyboardButton(
                    text="🔧 Админ-панель", callback_data="admin_back"
                ),
            ],
        ]
    )


def _ai_admin_finance_section(text: str) -> str | None:
    for section, aliases in ADMIN_ASSISTANT_FINANCE_SECTIONS.items():
        if _ai_admin_contains_any(text, aliases):
            return section
    return None


def _ai_admin_prompt_status(text: str) -> str:
    for status, aliases in ADMIN_ASSISTANT_PROMPT_STATUSES.items():
        if _ai_admin_contains_any(text, aliases):
            return status
    return "pending"


async def _answer_admin_ai_assistant_message(
    message: types.Message,
    user_message: str,
) -> bool:
    if not config.is_admin(message.from_user.id):
        return False

    raw_text = str(user_message or "").strip()
    text = _normalize_ai_admin_text(raw_text)
    if not text:
        return False

    admin_word = "админ" in text or "admin" in text

    from bot.database import (
        get_admin_finance_report,
        get_admin_partner_details,
        get_admin_partner_stats,
        get_admin_promo_stats,
        get_admin_prompt_details,
        get_admin_prompt_stats,
        get_admin_prompts,
        get_admin_stats,
        get_pending_partner_withdrawals,
        get_promo_code_by_code,
        get_promo_code_details,
    )
    from bot.handlers import admin as admin_handlers

    async def answer(
        text_value: str,
        reply_markup: types.InlineKeyboardMarkup | None = None,
    ) -> None:
        await message.answer(
            text_value,
            reply_markup=reply_markup
            or get_ai_assistant_keyboard(telegram_id=message.from_user.id),
            parse_mode="HTML",
        )

    if admin_word and _ai_admin_contains_any(
        text, ("помощ", "умееш", "функц", "команд", "что мож")
    ):
        await answer(_format_ai_admin_help(), _ai_admin_keyboard())
        return True

    if text in {"админ", "admin", "админка", "панель", "админ панель"} or (
        admin_word and "панел" in text
    ):
        stats = await get_admin_stats()
        await answer(_format_ai_admin_stats(stats), get_admin_keyboard())
        return True

    if "рассыл" in text:
        await answer(
            "⚙️ <b>Рассылка</b>\n\n"
            "Я могу открыть защищённый сценарий рассылки. Текст и фото рассылки подтверждаются перед отправкой.",
            _ai_admin_single_action_keyboard(
                "⚙️ Открыть рассылку",
                "admin_broadcast",
            ),
        )
        return True

    if _ai_admin_contains_any(text, ("пользовател", "юзер", "user")):
        telegram_id = _ai_admin_extract_telegram_id(text)
        if telegram_id is None:
            await answer(
                "👥 <b>Пользователи</b>\n\n"
                "Напишите Telegram ID, например: <code>пользователь 123456789</code>.",
                _ai_admin_single_action_keyboard("👥 Открыть поиск", "admin_users"),
            )
            return True
        if not await _ai_admin_user_exists(telegram_id):
            await answer(
                f"❌ Пользователь с Telegram ID <code>{telegram_id}</code> не найден.",
                _ai_admin_single_action_keyboard("👥 Искать другого", "admin_users"),
            )
            return True
        stats = await get_user_stats(telegram_id)
        await answer(
            _format_ai_admin_user_stats(telegram_id, stats),
            _ai_admin_user_keyboard(telegram_id),
        )
        return True

    if _ai_admin_contains_any(
        text,
        ("баланс пользовател", "бананы пользовател", "кредиты пользовател"),
    ):
        telegram_id = _ai_admin_extract_telegram_id(text)
        if telegram_id and await _ai_admin_user_exists(telegram_id):
            stats = await get_user_stats(telegram_id)
            await answer(
                _format_ai_admin_user_stats(telegram_id, stats),
                _ai_admin_user_keyboard(telegram_id),
            )
            return True

    if _ai_admin_contains_any(text, ("партнер", "реферал", "рефы")) and (
        admin_word
        or _ai_admin_contains_any(text, ("статист", "топ", "карточ", "вывод", "заявк"))
        or _ai_admin_extract_telegram_id(text) is not None
    ):
        if "вывод" in text or "заявк" in text:
            withdrawals = await get_pending_partner_withdrawals()
            await answer(
                admin_handlers._format_admin_withdrawals_text(withdrawals),
                admin_handlers._admin_withdrawals_keyboard(withdrawals),
            )
            return True

        telegram_id = _ai_admin_extract_telegram_id(text)
        if telegram_id is not None:
            details = await get_admin_partner_details(telegram_id)
            if not details:
                await answer(
                    f"❌ Партнёр/пользователь с Telegram ID <code>{telegram_id}</code> не найден.",
                    _ai_admin_single_action_keyboard(
                        "🤝 Открыть поиск",
                        "admin_partner_lookup",
                    ),
                )
                return True
            await answer(
                admin_handlers._format_admin_partner_details_text(details),
                admin_handlers._admin_partner_detail_keyboard(telegram_id),
            )
            return True

        stats = await get_admin_partner_stats()
        await answer(
            admin_handlers._format_admin_partners_text(stats),
            admin_handlers._admin_partners_keyboard(stats.get("top_partners", [])),
        )
        return True

    finance_request = _ai_admin_contains_any(
        text,
        ("финанс", "выруч", "транзакц", "списан", "отчет"),
    ) or (
        admin_word
        and _ai_admin_contains_any(text, ("пополн", "оплат", "платеж", "вывод"))
    ) or _ai_admin_contains_any(
        text,
        ("пополнения", "пополнений", "платежи", "платежей", "оплаты"),
    )

    if finance_request:
        section = _ai_admin_finance_section(text)
        report = await get_admin_finance_report(25)
        if section:
            await answer(
                admin_handlers._format_admin_finance_section_text(section, report),
                admin_handlers._admin_finance_section_keyboard(section),
            )
        else:
            await answer(
                admin_handlers._format_admin_finance_overview(report),
                admin_handlers._admin_finance_keyboard(),
            )
        return True

    if _ai_admin_contains_any(text, ("статист", "метрик", "сводк", "дашборд")) and (
        admin_word
        or not _ai_admin_contains_any(text, ("модель", "промпт", "пользовател", "партнер"))
    ):
        stats = await get_admin_stats()
        await answer(_format_ai_admin_stats(stats), get_admin_keyboard())
        return True

    promo_code = _ai_admin_extract_promo_code(raw_text)
    if _ai_admin_contains_any(text, ("промокод", "promo")) and (
        admin_word
        or promo_code
        or _ai_admin_contains_any(text, ("найди", "открой", "статист", "включ", "выключ"))
    ):
        if promo_code:
            promo = await get_promo_code_by_code(promo_code, active_only=False)
            if not promo:
                await answer(
                    f"❌ Промокод <code>{html.escape(promo_code)}</code> не найден.",
                    _ai_admin_single_action_keyboard(
                        "🎟 Открыть промокоды",
                        "admin_promocodes",
                    ),
                )
                return True
            details = await get_promo_code_details(promo.id)
            await answer(
                admin_handlers._format_admin_promo_details_text(details),
                admin_handlers._admin_promo_detail_keyboard(details["promo"]),
            )
            return True

        stats = await get_admin_promo_stats()
        await answer(
            admin_handlers._format_admin_promocodes_text(stats),
            admin_handlers._admin_promocodes_keyboard(stats.get("promocodes", [])),
        )
        return True

    if "промпт" in text and (
        admin_word
        or _ai_admin_contains_any(
            text,
            (
                "модерац",
                "провер",
                "опублик",
                "отклон",
                "скрыт",
                "карточ",
                "статист",
                "#",
            ),
        )
    ):
        prompt_id = _ai_admin_extract_prompt_id(text)
        if prompt_id is not None:
            prompt = await get_admin_prompt_details(prompt_id)
            if not prompt:
                await answer(
                    f"❌ Промпт <code>#{prompt_id}</code> не найден.",
                    _ai_admin_single_action_keyboard(
                        "📚 Открыть промпты",
                        "admin_prompts",
                    ),
                )
                return True
            await answer(
                admin_handlers._format_admin_prompt_detail_text(prompt),
                admin_handlers._admin_prompt_detail_keyboard(prompt),
            )
            return True

        status = _ai_admin_prompt_status(text)
        stats = await get_admin_prompt_stats()
        prompts = await get_admin_prompts(status=status, limit=10, offset=0)
        total = int(stats.get("total" if status == "all" else status, 0) or 0)
        await answer(
            admin_handlers._format_admin_prompts_list_text(status, prompts, stats, 1),
            admin_handlers._admin_prompts_list_keyboard(status, prompts, 1, total),
        )
        return True

    if _ai_admin_contains_any(text, ("цен", "прайс", "стоимость")) and (
        admin_word
        or _ai_admin_contains_any(text, ("управ", "измен", "помен", "настро"))
    ):
        await answer(
            "💸 <b>Управление ценами</b>\n\n"
            "Откройте раздел, где нужно изменить пакеты, фото-модели или видео-модели.",
            admin_handlers._admin_price_menu_keyboard(),
        )
        return True

    if admin_word:
        await answer(_format_ai_admin_help(), _ai_admin_keyboard())
        return True

    return False


async def _build_ai_assistant_context(user_id: int, ai_mode: str) -> dict:
    user = await get_or_create_user(user_id)
    db_settings = await get_user_settings(user_id)
    is_admin_user = config.is_admin(user_id)

    context = {
        "user_credits": user.credits,
        "preferred_model": db_settings["preferred_model"],
        "preferred_video_model": db_settings["preferred_video_model"],
        "image_service": db_settings.get("image_service", "nanobanana"),
        "menu_location": "главное меню" if ai_mode == "main_menu" else "настройки",
    }
    if is_admin_user:
        context["is_admin"] = True
        context["admin_capabilities"] = (
            "статистика, финансы, пользователи, партнёры, промокоды, цены, "
            "рассылки и модерация промптов через защищённые кнопки"
        )
    return context


async def _answer_ai_assistant_message(
    message: types.Message,
    *,
    ai_mode: str,
) -> None:
    from bot.services.ai_assistant_service import ai_assistant_service

    user_id = message.from_user.id
    user_message = _ai_assistant_message_text(message)
    audio_bytes = None
    audio_format = ""

    await message.bot.send_chat_action(message.chat.id, "typing")

    if _ai_assistant_audio_media(message):
        try:
            audio_bytes, _mime_type, audio_format = await _download_ai_assistant_audio(
                message
            )
        except ValueError as e:
            await message.answer(
                _ai_assistant_audio_error_text(e),
                reply_markup=get_ai_assistant_keyboard(telegram_id=user_id),
                parse_mode="HTML",
            )
            return

    if not user_message and not audio_bytes:
        await message.answer(
            "Напишите вопрос текстом или отправьте голосовое/аудио для BotAI.",
            reply_markup=get_ai_assistant_keyboard(telegram_id=user_id),
            parse_mode="HTML",
        )
        return

    if not audio_bytes and await _answer_admin_ai_assistant_message(
        message,
        user_message,
    ):
        return

    context = await _build_ai_assistant_context(user_id, ai_mode)

    try:
        if audio_bytes:
            response = await ai_assistant_service.get_assistant_response_with_audio(
                user_message=user_message,
                context=context,
                audio_bytes=audio_bytes,
                audio_format=audio_format,
            )
        else:
            response = await ai_assistant_service.get_assistant_response(
                user_message=user_message,
                context=context,
            )

        if response:
            await message.answer(
                f"🤖 <b>BotAI:</b>{response}",
                reply_markup=get_ai_assistant_keyboard(telegram_id=user_id),
                parse_mode="HTML",
            )
        else:
            await message.answer(
                "😕 Извини, я временно недоступен. Попробуй ещё раз позже или напиши в поддержку @only_tany",
                reply_markup=get_ai_assistant_keyboard(telegram_id=user_id),
                parse_mode="HTML",
            )

    except Exception as e:
        logger.exception(f"AI Assistant error: {e}")
        await message.answer(
            "😕 Что-то пошло не так. Попробуй ещё раз или обратись в поддержку @only_tany",
            reply_markup=get_ai_assistant_keyboard(telegram_id=user_id),
            parse_mode="HTML",
        )


async def _safe_show_text(
    message: types.Message,
    text: str,
    reply_markup: types.InlineKeyboardMarkup | None = None,
    *,
    parse_mode: str = "HTML",
) -> None:
    if _message_has_media(message):
        try:
            await message.delete()
        except Exception as e:
            if _should_log_edit_warning(e):
                logger.info("Cannot delete media message before text render: %s", e)
        await message.answer(text, reply_markup=reply_markup, parse_mode=parse_mode)
        return

    if not getattr(getattr(message, "from_user", None), "is_bot", False):
        await message.answer(text, reply_markup=reply_markup, parse_mode=parse_mode)
        return

    try:
        await message.edit_text(text, reply_markup=reply_markup, parse_mode=parse_mode)
    except Exception as e:
        if _should_log_edit_warning(e):
            logger.info("Cannot edit message text, sending a new one: %s", e)
        await message.answer(text, reply_markup=reply_markup, parse_mode=parse_mode)


async def _bot_username(bot: Bot) -> str:
    cached = _cached_bot_username(bot)
    if cached is not None:
        return cached
    try:
        me = await bot.get_me()
        username = me.username or ""
        _store_bot_username(bot, username)
        return username
    except Exception as e:
        logger.info("Cannot resolve bot username for share link: %s", e)
        return ""


async def _sync_telegram_profile(user: types.User | None) -> None:
    if not user:
        return
    try:
        await update_user_profile(
            user.id,
            username=getattr(user, "username", None),
            first_name=getattr(user, "first_name", None),
            last_name=getattr(user, "last_name", None),
        )
    except Exception:
        logger.debug("Unable to sync Telegram profile for %s", getattr(user, "id", None), exc_info=True)


async def _notify_partner_if_new_referral(
    bot: Bot,
    referred: types.User,
    referral_code: str | None,
) -> None:
    """Уведомляет реферрера, если referral_code валидный и пользователь привязан.
    
    Используется как уведомительный вызов после того, как get_or_create_user
    уже выполнил привязку атомарно.
    
    Важно: если реферальный код принадлежит самому пользователю — уведомление НЕ отправляется.
    """
    code = str(referral_code or "").strip().upper()
    if not code:
        return
    referred_id = getattr(referred, "id", None)
    if not referred_id:
        return
    # Защита от самопривязки: свой код на себя
    referrer = await get_user_by_referral_code(code)
    if not referrer:
        return
    if referrer.telegram_id == referred_id:
        logger.info(
            "Referral self-notification skipped: user_id=%s code=%s",
            referred_id,
            code,
        )
        return
    try:
        sent = await _notify_partner_about_new_referral(
            bot,
            referrer_telegram_id=referrer.telegram_id,
            referred=referred,
        )
        if sent:
            logger.info(
                "Referral partner notified: referrer_telegram_id=%s referred_id=%s code=%s",
                referrer.telegram_id,
                referred_id,
                code,
            )
    except Exception:
        logger.exception(
            "Failed to notify partner about referral: referrer=%s referred=%s code=%s",
            getattr(referrer, "telegram_id", None),
            referred_id,
            code,
        )


async def _activate_referral_code(
    bot: Bot,
    referred: types.User,
    referral_code: str | None,
) -> str:
    code = str(referral_code or "").strip().upper()
    if not code:
        logger.info(
            "Referral activation skipped: empty code user_id=%s username=%s",
            getattr(referred, "id", None),
            getattr(referred, "username", None),
        )
        return ""

    logger.info(
        "Referral activation requested: user_id=%s username=%s code=%s",
        getattr(referred, "id", None),
        getattr(referred, "username", None),
        code,
    )
    referrer = await get_user_by_referral_code(code)
    from bot.services.referral_service import process_referral_click
    ref_result = await process_referral_click(
        referred.id,
        code,
        source="start_command",
    )
    if not ref_result.attached:
        logger.info(
            "Referral activation not applied: user_id=%s username=%s code=%s reason=%s referrer_found=%s",
            getattr(referred, "id", None),
            getattr(referred, "username", None),
            code,
            ref_result.reason,
            bool(referrer),
        )
        # Возвращаем сообщение с пояснением
        if not referrer:
            return (
                "\n❌ <b>Реферальный код не найден</b>\n"
                "Проверьте ссылку — возможно, она устарела."
            )
        return (
            "\nℹ️ <b>Реферальный бонус не начислен</b>\n"
            "Вы уже зарегистрированы в боте. Бонус даётся только при первом входе "
            "по ссылке-приглашению.\n\n"
            "💡 Если вы ещё не нажимали «Запустить» — удалите чат с ботом "
            "и перейдите по ссылке заново."
        )

    # Уведомление партнёру отправляется в cmd_start, не дублируем здесь.
    logger.info(
        "Referral activation applied: user_id=%s username=%s code=%s referrer_telegram_id=%s",
        getattr(referred, "id", None),
        getattr(referred, "username", None),
        code,
        getattr(referrer, "telegram_id", None) if referrer else None,
    )
    return (
        "\n🎁 <b>Реферальный бонус активирован!</b>\n"
        "Вы получили бонус за регистрацию по приглашению."
    )


def _feed_start_param(gen_id: int | str, referral_code: str | None = None) -> str:
    return build_feed_start_param(gen_id, referral_code)


def _feed_share_link(bot_username: str, gen_id: int | str, referral_code: str | None = None) -> str:
    if not gen_id:
        return config.mini_app_url
    return build_feed_bot_link(bot_username, gen_id, referral_code)


def _feed_miniapp_link(bot_username: str, gen_id: int | str, referral_code: str | None = None) -> str:
    if not gen_id:
        return config.mini_app_url
    return build_feed_link(bot_username, gen_id, referral_code)


def _feed_remix_link(bot_username: str, gen_id: int | str, referral_code: str | None = None) -> str:
    if not gen_id:
        return config.mini_app_url
    return build_remix_link(bot_username, gen_id, referral_code)


def _split_feed_deeplink(value: str) -> tuple[str, str]:
    raw = str(value or "").strip()
    gen_id, sep, referral_code = raw.partition("_ref_")
    return gen_id, (referral_code if sep else "")


def _miniapp_open_markup(start_param: str, *, text: str = "🚀 Открыть Mini App") -> InlineKeyboardMarkup | None:
    url = _mini_app_url_with_start_param(start_param)
    if not url:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=text, web_app=WebAppInfo(url=url))]]
    )


def _feed_card_photos(card: dict) -> list[str]:
    urls = [
        str(item).strip()
        for item in card.get("result_urls", []) or []
        if str(item or "").strip()
    ]
    result_url = str(card.get("result_url") or "").strip()
    if result_url and result_url not in urls:
        urls.insert(0, result_url)
    if str(card.get("gen_type") or card.get("type") or "").strip().lower() == "video":
        # The thumbnail is not a playable result and must not reach sendVideo.
        return urls
    preview_url = str(card.get("preview_url") or "").strip()
    if preview_url and not _is_probably_video_url(preview_url):
        replaced = False
        next_urls: list[str] = []
        for url in urls:
            if url == result_url and not replaced:
                next_urls.append(preview_url)
                replaced = True
                continue
            if url != preview_url:
                next_urls.append(url)
        urls = next_urls if replaced else [preview_url, *next_urls]
    return urls


def _is_probably_video_url(url: str) -> bool:
    candidate = str(url or "").strip().split("?", 1)[0].lower()
    return candidate.endswith((".mp4", ".mov", ".avi", ".mkv", ".webm", ".3gp", ".flv", ".m4v"))


def _feed_card_media_kind(card: dict, photo_url: str) -> str:
    gen_type = str(card.get("gen_type") or card.get("type") or "").strip().lower()
    if gen_type == "video":
        return "video"
    return "video" if _is_probably_video_url(photo_url) else "photo"


def _feed_card_public_references(card: dict) -> list[tuple[str, str]]:
    refs: list[tuple[str, str]] = []
    for url in card.get("reference_images", []) or []:
        value = str(url or "").strip()
        if value:
            refs.append(("photo", value))
    for url in card.get("reference_videos", []) or []:
        value = str(url or "").strip()
        if value:
            refs.append(("video", value))
    return refs


def _preview_filename(url: str, content_type: str = "") -> str:
    parsed_name = urlparse(url).path.rsplit("/", 1)[-1].strip()
    if parsed_name and "." in parsed_name and len(parsed_name) <= 80:
        return parsed_name
    media_type = (content_type or "").split(";", 1)[0].strip().lower()
    extension = mimetypes.guess_extension(media_type) or ".jpg"
    if extension == ".jpe":
        extension = ".jpg"
    return f"feed-preview{extension}"


def _build_feed_preview_photo_bytes(image_bytes: bytes, *, blurred: bool = False) -> bytes:
    if not image_bytes:
        raise ValueError("empty preview image")

    from io import BytesIO

    from PIL import Image, ImageFilter, ImageOps

    with Image.open(BytesIO(image_bytes)) as img:
        img = ImageOps.exif_transpose(img)
        if img.mode in {"RGBA", "LA"}:
            background = Image.new("RGB", img.size, (255, 255, 255))
            alpha = img.getchannel("A") if "A" in img.getbands() else None
            background.paste(img.convert("RGBA"), mask=alpha)
            img = background
        else:
            img = img.convert("RGB")

        if max(img.size) > FEED_PREVIEW_MAX_SIDE:
            img.thumbnail((FEED_PREVIEW_MAX_SIDE, FEED_PREVIEW_MAX_SIDE))

        for max_side in (FEED_PREVIEW_MAX_SIDE, 1600, 1400, 1200, 960):
            working = img.copy()
            if max(working.size) > max_side:
                working.thumbnail((max_side, max_side))
            if blurred:
                working = working.filter(ImageFilter.GaussianBlur(radius=22))
            for quality in (88, 80, 72, 64, 56, 48, 40):
                out = BytesIO()
                working.save(out, format="JPEG", quality=quality, optimize=True)
                data = out.getvalue()
                if data and len(data) <= FEED_PREVIEW_MAX_BYTES:
                    return data

    raise ValueError("could not build feed preview under Telegram photo limit")


def _build_feed_placeholder_photo_bytes() -> bytes:
    from io import BytesIO

    from PIL import Image

    img = Image.new("RGB", (1200, 900), (22, 24, 28))
    out = BytesIO()
    img.save(out, format="JPEG", quality=86, optimize=True)
    return out.getvalue()


async def _download_preview_photo(url: str, *, blurred: bool = False) -> types.BufferedInputFile:
    timeout = aiohttp.ClientTimeout(total=20)
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; Telegram Bot SDK/1.0)",
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }
    async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
        async with session.get(url) as response:
            response.raise_for_status()
            data = await response.read()

    if not data:
        raise ValueError("empty preview response")
    preview = _build_feed_preview_photo_bytes(data, blurred=blurred)
    return types.BufferedInputFile(
        preview,
        filename="feed-preview-blurred.jpg" if blurred else "feed-preview.jpg",
    )


def _feed_placeholder_photo() -> types.BufferedInputFile:
    return types.BufferedInputFile(
        _build_feed_placeholder_photo_bytes(),
        filename="feed-preview.jpg",
    )


def _build_feed_caption(
    card: dict,
    *,
    index: int,
    total: int,
    photo_index: int,
    photos_count: int,
    source_code: str,
) -> str:
    model = html.escape(str(card.get("model") or "AI"))
    author = html.escape(str(card.get("author") or "автор"))
    aspect_ratio = html.escape(str(card.get("aspect_ratio") or ""))
    likes = int(card.get("likes_count") or 0)
    shares = int(card.get("shares_count") or 0)
    remixes = int(card.get("remixes") or 0)
    photo_line = (
        f"\nФото: <code>{photo_index + 1}/{photos_count}</code>"
        if photos_count > 1
        else ""
    )
    ratio_line = f" • {aspect_ratio}" if aspect_ratio else ""
    return (
        f"🖼 <b>Лента</b> · {_feed_source_label(source_code)} "
        f"<code>{index + 1}/{total}</code>\n"
        f"<b>{model}</b>{ratio_line}{photo_line}\n"
        f"Автор: <code>{author}</code>\n\n"
        f"❤️ Лайки: <code>{likes}</code> · 🔁 Повторы: <code>{remixes}</code> · "
        f"🔗 Ссылки: <code>{shares}</code>\n"
        "Листайте работы кнопками ниже."
    )


async def _build_feed_keyboard(
    *,
    bot: Bot,
    card: dict,
    index: int,
    total: int,
    photo_index: int,
    photos_count: int,
    source_code: str,
    profile_code: str | None = None,
    viewer_telegram_id: int | None = None,
) -> types.InlineKeyboardMarkup:
    gen_id = int(card.get("id") or 0)
    author_referral_code = str(card.get("author_referral_code") or "").strip()
    username = await _bot_username(bot)
    prev_index = (index - 1) % total
    next_index = (index + 1) % total
    rows: list[list[types.InlineKeyboardButton]] = [
        [
            types.InlineKeyboardButton(
                text="◀️",
                callback_data=(
                    f"bfp:{profile_code}:{prev_index}:0"
                    if profile_code
                    else f"bf:{source_code}:{prev_index}:0"
                ),
            ),
            types.InlineKeyboardButton(text=f"{index + 1}/{total}", callback_data="noop"),
            types.InlineKeyboardButton(
                text="▶️",
                callback_data=(
                    f"bfp:{profile_code}:{next_index}:0"
                    if profile_code
                    else f"bf:{source_code}:{next_index}:0"
                ),
            ),
        ]
    ]

    if photos_count > 1:
        prev_photo = (photo_index - 1) % photos_count
        next_photo = (photo_index + 1) % photos_count
        rows.append(
            [
                types.InlineKeyboardButton(
                    text="◀️ Фото",
                    callback_data=(
                        f"bfp:{profile_code}:{index}:{prev_photo}"
                        if profile_code
                        else f"bf:{source_code}:{index}:{prev_photo}"
                    ),
                ),
                types.InlineKeyboardButton(
                    text=f"{photo_index + 1}/{photos_count}",
                    callback_data="noop",
                ),
                types.InlineKeyboardButton(
                    text="Фото ▶️",
                    callback_data=(
                        f"bfp:{profile_code}:{index}:{next_photo}"
                        if profile_code
                        else f"bf:{source_code}:{index}:{next_photo}"
                    ),
                ),
            ]
        )

    public_refs = _feed_card_public_references(card)
    if public_refs:
        rows.append(
            [
                types.InlineKeyboardButton(
                    text=f"🧩 Референсы ({len(public_refs)})",
                    callback_data=f"bfr:{gen_id}",
                )
            ]
        )

    gen_type = str(card.get("gen_type") or card.get("type") or "").strip().lower()
    task_id = str(card.get("task_id") or "").strip()
    recipe_id = card.get("genjutsu_recipe_id")
    if recipe_id and gen_type == "video":
        rows.append([types.InlineKeyboardButton(
            text="🔁 Повторить в Genjutsu",
            web_app=WebAppInfo(url=_mini_app_url_with_start_param(
                build_remix_start_param(gen_id, author_referral_code)
            )),
        )])
    from bot.services.nano_banana_3_settings import model_hidden_in_ui

    if task_id and gen_type == "image" and not model_hidden_in_ui(card.get("model")):
        if username and gen_id:
            rows.append(
                [
                    types.InlineKeyboardButton(
                        text="🚀 Повторить в Mini App",
                        web_app=WebAppInfo(
                            url=_mini_app_url_with_start_param(
                                build_remix_start_param(gen_id, author_referral_code)
                            )
                        ),
                    )
                ]
            )
        rows.append(
            [
                types.InlineKeyboardButton(
                    text="🔁 Повторить в боте",
                    callback_data=f"repeat_image_{task_id}",
                )
            ]
        )

    action_row = [
        types.InlineKeyboardButton(
            text=f"❤️ {int(card.get('likes_count') or 0)}",
            callback_data=(
                f"bflp:{gen_id}:{profile_code}:{index}:{photo_index}"
                if profile_code
                else f"bfl:{gen_id}:{source_code}:{index}:{photo_index}"
            ),
        )
    ]
    rows.append(action_row)

    if gen_id and viewer_telegram_id:
        is_admin_viewer = config.is_admin(viewer_telegram_id)
        can_blur = is_admin_viewer or bool(card.get("is_mine"))
        admin_buttons: list[types.InlineKeyboardButton] = []
        if can_blur:
            next_blur = 0 if bool(card.get("feed_blurred")) else 1
            blur_callback = (
                f"bfblur:{gen_id}:{next_blur}:p:{profile_code}:{index}:{photo_index}"
                if profile_code
                else f"bfblur:{gen_id}:{next_blur}:s:{source_code}:{index}:{photo_index}"
            )
            admin_buttons.append(
                types.InlineKeyboardButton(
                    text="👁 Снять blur" if bool(card.get("feed_blurred")) else "🙈 Blur",
                    callback_data=blur_callback,
                )
            )
        if is_admin_viewer:
            delete_callback = (
                f"bfdel:{gen_id}:p:{profile_code}:{index}:{photo_index}"
                if profile_code
                else f"bfdel:{gen_id}:s:{source_code}:{index}:{photo_index}"
            )
            admin_buttons.append(
                types.InlineKeyboardButton(
                    text="🗑 Удалить",
                    callback_data=delete_callback,
                )
            )
        if admin_buttons:
            rows.append(admin_buttons)

    if username and gen_id and viewer_telegram_id and viewer_telegram_id > 0:
        # Shared cards may be cached; resolve invitation attribution per viewer.
        sharer = await get_or_create_user(viewer_telegram_id)
        sharer_referral_code = getattr(sharer, "referral_code", None)
        rows.append(
            [
                types.InlineKeyboardButton(
                    text="🔗 Ссылка на пост в боте",
                    copy_text=types.CopyTextButton(
                        text=_feed_share_link(username, gen_id, sharer_referral_code)
                    ),
                ),
            ]
        )
    elif gen_id:
        rows.append(
            [
                types.InlineKeyboardButton(
                    text="🔗 Ссылки",
                    callback_data=f"bfs:{gen_id}",
                )
            ]
        )

    if (
        profile_code and gen_id and viewer_telegram_id and viewer_telegram_id > 0
        and card.get("is_mine") and card.get("publication_scope") in {"profile", "feed"}
        and gen_type in {"image", "video"} and not model_hidden_in_ui(card.get("model"))
    ):
        from bot.miniapp_links import telegram_repeat_share_url

        if not card.get("feed_blurred"):
            rows.append([types.InlineKeyboardButton(text="Поделиться постом с кнопкой", callback_data=f"tpfp_{gen_id}")])
        if username:
            url = telegram_repeat_share_url(username, gen_id, sharer_referral_code)
            if url:
                rows.append([types.InlineKeyboardButton(text="Отправить ссылку (без кнопки)", url=url)])
    elif gen_id and viewer_telegram_id and viewer_telegram_id > 0 and card.get("publication_scope", "feed") == "feed":
        # Native share URLs send only text. Media posts must go through the
        # channel publisher to retain the selected repeat-button layout.
        if gen_type in {"image", "video"} and not card.get("feed_blurred") and not model_hidden_in_ui(card.get("model")):
            rows.append([types.InlineKeyboardButton(text="Поделиться в Telegram", callback_data=f"tpf_{gen_id}")])
        if username:
            from bot.services.feed_share_caption import get_share_caption

            url = _feed_telegram_share_url(username, gen_id, gen_type, sharer_referral_code, await get_share_caption())
            rows.append([types.InlineKeyboardButton(text="Отправить ссылку (без кнопки)", url=url)])

    rows.extend(
        [
            [
                types.InlineKeyboardButton(text="🆕 Новые", callback_data="bf:r:0:0"),
                types.InlineKeyboardButton(text="🔥 Топ дня", callback_data="bf:d:0:0"),
                types.InlineKeyboardButton(text="⭐ Топ", callback_data="bf:t:0:0"),
            ],
            [
                types.InlineKeyboardButton(text="📚 Промпты", callback_data="menu_prompts"),
                types.InlineKeyboardButton(text="🏠 Главное меню", callback_data="back_main"),
            ],
        ]
    )
    return types.InlineKeyboardMarkup(inline_keyboard=rows)


async def _fetch_feed_cards(
    source_code: str,
    *,
    viewer_user_id: int | None = None,
) -> list[dict]:
    cache_key = _feed_source_cache_key(source_code, None)
    cached = _feed_cache_get(_feed_cards_cache, cache_key)
    if cached:
        _feed_cache_log_hit("feed", cache_key)
        return _feed_cards_for_viewer(cached[0], viewer_user_id)

    async with _feed_cache_lock(cache_key):
        cached = _feed_cache_get(_feed_cards_cache, cache_key)
        if cached:
            _feed_cache_log_hit("feed", cache_key)
            return _feed_cards_for_viewer(cached[0], viewer_user_id)

        _feed_cache_log_miss("feed", cache_key)
        started_at = time.monotonic()
        source = FEED_SOURCE_CODES.get(source_code, "recent")
        cards = await _load_feed_cards(source)
        _feed_cache_put(_feed_cards_cache, cache_key, cards)
        _log_feed_timing("fetch_feed_cards", started_at, source=source_code, viewer_user_id=viewer_user_id, count=len(cards))
        return _feed_cards_for_viewer(cards, viewer_user_id)


async def _warm_feed_cache() -> None:
    await asyncio.sleep(FEED_CACHE_WARMUP_DELAY_SECONDS)
    try:
        started_at = time.monotonic()
        cards = await _fetch_feed_cards("r", viewer_user_id=None)
        _log_feed_timing("warm_feed_cache", started_at, source="r", count=len(cards))
    except Exception:
        logger.exception("Failed to warm feed cache")


def ensure_feed_cache_warmup() -> None:
    global _feed_cache_warmup_task
    if _feed_cache_warmup_task and not _feed_cache_warmup_task.done():
        return
    _feed_cache_warmup_task = asyncio.create_task(_warm_feed_cache())


async def _schedule_feed_cache_warmup(*_args, **_kwargs) -> None:
    ensure_feed_cache_warmup()


# Main startup schedules this explicitly. Avoid registering a second warmup task
# through the router: with a large public feed it can starve Mini App bootstrap
# right after deploy/restart.


async def _render_feed_carousel(
    message: types.Message,
    cards: list[dict],
    *,
    index: int = 0,
    photo_index: int = 0,
    source_code: str = "r",
    replace_message: bool = False,
    profile_code: str | None = None,
) -> None:
    if not cards:
        await _safe_show_text(
            message,
            "🖼 <b>Лента</b>\n\nПока здесь нет опубликованных работ. "
            "Когда пользователи начнут делиться генерациями, они появятся в этом разделе.",
            reply_markup=get_back_keyboard(),
            parse_mode="HTML",
        )
        return

    total = len(cards)
    index = _clamp(index, 0, total - 1)
    card = cards[index]
    photos = _feed_card_photos(card)
    if not photos:
        await _safe_show_text(
            message,
            "🖼 <b>Лента</b>\n\nУ этого поста нет доступного изображения.",
            reply_markup=get_back_keyboard(),
            parse_mode="HTML",
        )
        return

    photo_index = photo_index % len(photos)
    photo_url = photos[photo_index]
    media_kind = _feed_card_media_kind(card, photo_url)
    is_blurred_photo = bool(card.get("feed_blurred")) and media_kind == "photo"
    caption = _build_feed_caption(
        card,
        index=index,
        total=total,
        photo_index=photo_index,
        photos_count=len(photos),
        source_code=source_code,
    )
    markup = await _build_feed_keyboard(
        bot=message.bot,
        card=card,
        index=index,
        total=total,
        photo_index=photo_index,
        photos_count=len(photos),
        source_code=source_code,
        profile_code=profile_code,
        # In a shared chat, resolve the clicker through bfs instead of embedding
        # one viewer's referral into a CopyText button visible to everybody.
        viewer_telegram_id=(
            message.chat.id if message.chat and message.chat.type == "private" else None
        ),
    )

    fallback_photo = str(card.get("preview_url") or "").strip()
    if _is_probably_video_url(fallback_photo):
        fallback_photo = ""

    def preview_only_markup():
        return types.InlineKeyboardMarkup(inline_keyboard=[
            row for row in markup.inline_keyboard
            if not any((button.callback_data or "").startswith(("tpf_", "tpfp_", "bfshare:")) for button in row)
        ])

    if media_kind == "video" and card.get("feed_blurred"):
        # Never pass a blurred work's original video to Telegram.
        media_kind, photo_url, is_blurred_photo = "photo", fallback_photo, True
        markup = preview_only_markup()

    if not replace_message and (getattr(message, "photo", None) or getattr(message, "video", None)):
        if media_kind == "video":
            try:
                await message.edit_media(
                    media=types.InputMediaVideo(
                        media=photo_url,
                        caption=caption,
                        parse_mode="HTML",
                        supports_streaming=True,
                    ),
                    reply_markup=markup,
                )
                return
            except TelegramBadRequest as e:
                if "message is not modified" in str(e).lower():
                    return
                logger.debug("Cannot edit feed video via remote URL: %s", e)
            except Exception as e:
                logger.debug("Cannot edit feed video via remote URL: %s", e)
        else:
            try:
                downloaded_photo = await _download_preview_photo(photo_url)
                await message.edit_media(
                    media=types.InputMediaPhoto(
                        media=downloaded_photo,
                        caption=caption,
                        parse_mode="HTML",
                        has_spoiler=is_blurred_photo,
                    ),
                    reply_markup=markup,
                )
                return
            except Exception as e:
                logger.debug(
                    "Cannot edit feed media with downloaded preview, trying remote URL: %s",
                    e,
                )
                if is_blurred_photo:
                    try:
                        await message.edit_media(
                            media=types.InputMediaPhoto(
                                media=_feed_placeholder_photo(),
                                caption=caption,
                                parse_mode="HTML",
                                has_spoiler=is_blurred_photo,
                            ),
                            reply_markup=markup,
                        )
                        return
                    except Exception as placeholder_error:
                        logger.warning(
                            "Cannot edit blurred feed media with placeholder: %s",
                            placeholder_error,
                        )

            try:
                await message.edit_media(
                    media=types.InputMediaPhoto(
                        media=photo_url,
                        caption=caption,
                        parse_mode="HTML",
                        has_spoiler=is_blurred_photo,
                    ),
                    reply_markup=markup,
                )
                return
            except TelegramBadRequest as e:
                if "message is not modified" in str(e).lower():
                    return
                logger.debug("Cannot edit feed media via remote URL: %s", e)
            except Exception as e:
                logger.info("Cannot edit feed media via remote URL: %s", e)

            try:
                await message.edit_media(
                    media=types.InputMediaPhoto(
                        media=_feed_placeholder_photo(),
                        caption=caption,
                        parse_mode="HTML",
                        has_spoiler=is_blurred_photo,
                    ),
                    reply_markup=markup,
                )
                return
            except Exception as e:
                logger.warning("Cannot edit feed media with placeholder preview: %s", e)

    if replace_message:
        try:
            await message.delete()
        except Exception as e:
            if _should_log_edit_warning(e):
                logger.info("Cannot delete old feed message before replacement: %s", e)

    if media_kind == "video":
        try:
            await message.answer_video(
                video=photo_url,
                caption=caption,
                reply_markup=markup,
                parse_mode="HTML",
                supports_streaming=True,
            )
            return
        except Exception as e:
            logger.warning("Cannot send feed video, falling back to preview photo: %s", type(e).__name__)
            photo_url = fallback_photo
            markup = preview_only_markup()

    try:
        photo = await _download_preview_photo(photo_url)
        await message.answer_photo(
            photo=photo,
            caption=caption,
            reply_markup=markup,
            parse_mode="HTML",
            has_spoiler=is_blurred_photo,
        )
        return
    except Exception as e:
        logger.warning(
            "Cannot build/send feed preview for %s, trying remote URL: %s",
            photo_url,
            e,
        )
        if is_blurred_photo:
            try:
                await message.answer_photo(
                    photo=_feed_placeholder_photo(),
                    caption=caption,
                    reply_markup=markup,
                    parse_mode="HTML",
                    has_spoiler=is_blurred_photo,
                )
                return
            except Exception as placeholder_error:
                logger.error("Cannot send blurred feed placeholder photo: %s", placeholder_error)
                return

    try:
        await message.answer_photo(
            photo=photo_url,
            caption=caption,
            reply_markup=markup,
            parse_mode="HTML",
            has_spoiler=is_blurred_photo,
        )
        return
    except Exception as e:
        logger.warning("Cannot send feed photo via remote URL, trying placeholder: %s", e)
        # A placeholder must not be forwarded as the owner's actual profile photo.
        placeholder_markup = types.InlineKeyboardMarkup(inline_keyboard=[
            row for row in markup.inline_keyboard
            if not any((button.callback_data or "").startswith("tpfp_") for button in row)
        ])
        try:
            await message.answer_photo(
                photo=_feed_placeholder_photo(),
                caption=caption,
                reply_markup=placeholder_markup,
                parse_mode="HTML",
                has_spoiler=is_blurred_photo,
            )
        except Exception as placeholder_error:
            logger.error("Cannot send feed placeholder photo: %s", placeholder_error)


async def _render_feed_by_source(
    message: types.Message,
    *,
    telegram_id: int,
    source_code: str = "r",
    index: int = 0,
    photo_index: int = 0,
    replace_message: bool = False,
) -> None:
    user = await get_or_create_user(telegram_id)
    cards = await _fetch_feed_cards(source_code, viewer_user_id=user.id)
    await _render_feed_carousel(
        message,
        cards,
        index=index,
        photo_index=photo_index,
        source_code=source_code,
        replace_message=replace_message,
    )


async def _open_repeat_screen_from_feed_deeplink(
    message: types.Message,
    state: FSMContext,
    user,
    gen_id: str,
) -> None:
    task = await get_task_by_id(gen_id)
    if not task or task.type != "image" or not task.is_public_feed:
        return

    try:
        from bot.handlers.generation import (
            _restore_image_task_to_state,
            _show_repeat_image_screen,
        )
    except Exception:
        logger.exception("Cannot import repeat image helpers for feed deeplink")
        return

    include_references = bool(task.user_id == user.id)
    hide_prompt = bool(task.user_id != user.id)
    restored, error_message = await _restore_image_task_to_state(
        task,
        state,
        include_references=include_references,
        repeat_source_task_id=str(task.id),
        hide_prompt=hide_prompt,
    )
    if not restored:
        logger.info(
            "Cannot restore feed repeat deeplink: gen_id=%s user_id=%s error=%s",
            gen_id,
            getattr(user, "id", None),
            error_message,
        )
        return

    await _show_repeat_image_screen(message, state)


async def _open_shared_profile_photo_repeat(message, state, user, gen_id: str) -> None:
    from bot.services.nano_banana_3_settings import model_hidden_in_ui

    unavailable = "Этот повтор недоступен. Попросите автора поделиться работой заново."
    if message.chat.type != "private":
        return
    if not gen_id.isascii() or not gen_id.isdecimal() or len(gen_id) > 18:
        await message.answer(unavailable)
        return
    card = await get_profile_generation_card(gen_id, viewer_user_id=user.id, include_unavailable=True)
    if (not card or card.get("publication_scope") not in {"profile", "feed"}
            or card.get("gen_type") != "image" or card.get("feed_blurred")
            or model_hidden_in_ui(card.get("model"))):
        await message.answer(unavailable)
        return
    task = await get_task_by_id(gen_id)
    if (not task or str(task.id) != gen_id or task.type != "image" or task.status != "completed"
            or not (task.is_public_feed or task.is_profile_visible) or getattr(task, "feed_blurred", False)):
        await message.answer(unavailable)
        return
    from bot.handlers.generation import (
        _restore_image_task_to_state,
        _show_repeat_image_screen,
    )

    restored, _ = await _restore_image_task_to_state(
        task, state, include_references=False, repeat_source_task_id=gen_id, hide_prompt=True,
    )
    if not restored:
        await message.answer(unavailable)
        return
    # Open only the setup screen; do not render the author's image or launch.
    await _show_repeat_image_screen(message, state)


async def _render_feed_deeplink(
    message: types.Message,
    user,
    gen_id: str,
    *,
    state: FSMContext | None = None,
    open_repeat: bool = False,
) -> bool:
    card = await get_feed_generation_card(gen_id, viewer_user_id=user.id)
    if not card:
        profile_card = await get_profile_generation_card(
            gen_id,
            viewer_user_id=user.id,
        )
        if profile_card:
            referral_code = str(profile_card.get("author_referral_code") or "").strip().upper()
            author, profile_cards = await _fetch_profile_feed_cards(
                referral_code,
                viewer_user_id=user.id,
            )
            if author and profile_cards:
                profile_index = next(
                    (
                        index
                        for index, item in enumerate(profile_cards)
                        if item.get("id") == profile_card.get("id")
                    ),
                    -1,
                )
                if profile_index < 0:
                    profile_cards.insert(0, profile_card)
                    profile_index = 0
                await _render_feed_carousel(
                    message,
                    profile_cards,
                    index=profile_index,
                    source_code="m",
                    profile_code=referral_code,
                )
                return True
        await message.answer(
            "🖼 <b>Лента</b>\n\nПост не найден или больше не опубликован.",
            reply_markup=get_back_keyboard(),
            parse_mode="HTML",
        )
        return True

    cards = await _fetch_feed_cards("r", viewer_user_id=user.id)
    index = next((i for i, item in enumerate(cards) if item.get("id") == card.get("id")), -1)
    if index < 0:
        cards.insert(0, card)
        index = 0
    await _render_feed_carousel(
        message,
        cards,
        index=index,
        source_code="r",
    )
    if open_repeat and state is not None:
        await _open_repeat_screen_from_feed_deeplink(message, state, user, str(card["id"]))
    return True


async def _fetch_profile_feed_cards(
    referral_code: str,
    *,
    viewer_user_id: int | None = None,
) -> tuple[object | None, list[dict]]:
    code = str(referral_code or "").strip().upper()
    if not code:
        return None, []

    cache_key = _profile_feed_cache_key(code, viewer_user_id)
    cached = _feed_cache_get(_profile_feed_cards_cache, cache_key)
    if cached:
        _feed_cache_log_hit("profile_feed", cache_key)
        return cached[0], cached[1]

    _feed_cache_log_miss("profile_feed", cache_key)
    started_at = time.monotonic()
    author = await get_user_by_referral_code(code)
    if not author:
        return None, []
    cards = await get_user_feed_generations(author.id, limit=FEED_PAGE_LIMIT)
    for card in cards:
        card["is_mine"] = bool(viewer_user_id and author.id == viewer_user_id)
    _feed_cache_put(_profile_feed_cards_cache, cache_key, author, cards)
    _log_feed_timing("fetch_profile_feed_cards", started_at, referral_code=code, viewer_user_id=viewer_user_id, count=len(cards))
    return author, cards


async def _render_profile_feed_deeplink(
    message: types.Message,
    viewer_user,
    referral_code: str,
    *,
    index: int = 0,
    photo_index: int = 0,
) -> bool:
    author, cards = await _fetch_profile_feed_cards(
        referral_code,
        viewer_user_id=getattr(viewer_user, "id", None),
    )
    if not author:
        await message.answer(
            "🖼 <b>Профиль</b>\n\nАвтор не найден.",
            reply_markup=get_back_keyboard(),
            parse_mode="HTML",
        )
        return True
    if not cards:
        await message.answer(
            "🖼 <b>Профиль</b>\n\nУ автора пока нет опубликованных работ.",
            reply_markup=get_back_keyboard(),
            parse_mode="HTML",
        )
        return True

    await _render_feed_carousel(
        message,
        cards,
        index=index,
        photo_index=photo_index,
        source_code="m",
        profile_code=str(referral_code or "").strip().upper(),
    )
    return True


async def _fetch_prompt_cards(mode_code: str) -> list[dict]:
    if mode_code == "p":
        return await get_popular_prompts(PROMPT_PAGE_LIMIT)
    if mode_code == "n":
        return await get_approved_prompts(limit=PROMPT_PAGE_LIMIT)
    return await get_top_prompts(PROMPT_PAGE_LIMIT)


def _build_prompt_card_text(
    prompt: dict,
    *,
    index: int,
    total: int,
    mode_code: str,
) -> str:
    title = html.escape(str(prompt.get("title") or "Промпт"))
    description = html.escape(_short_text(prompt.get("description") or "", 180))
    category = html.escape(str(prompt.get("category") or "other"))
    model = html.escape(str(prompt.get("model") or "любой"))
    tags = [
        html.escape(str(tag))
        for tag in prompt.get("tags", []) or []
        if str(tag).strip()
    ][:4]
    tags_line = f"\nТеги: <code>{', '.join(tags)}</code>" if tags else ""
    preview_url = str(prompt.get("preview_url") or "").strip()
    preview_line = f"\n<a href=\"{html.escape(preview_url)}\">Превью</a>" if preview_url else ""
    prompt_preview = html.escape(_short_text(prompt.get("prompt_text") or "", 650))
    return (
        f"📚 <b>Библиотека промптов</b> · {_prompt_mode_label(mode_code)} "
        f"<code>{index + 1}/{total}</code>\n\n"
        f"<b>{title}</b>\n"
        f"{description}\n\n"
        f"Категория: <code>{category}</code> · Модель: <code>{model}</code>"
        f"{tags_line}{preview_line}\n"
        f"❤️ <code>{int(prompt.get('likes') or 0)}</code> · "
        f"Использований: <code>{int(prompt.get('uses_count') or 0)}</code>\n\n"
        f"<pre>{prompt_preview}</pre>"
    )


def _build_prompt_keyboard(
    prompt: dict,
    *,
    index: int,
    total: int,
    mode_code: str,
) -> types.InlineKeyboardMarkup:
    prompt_id = int(prompt.get("id") or 0)
    prev_index = (index - 1) % total
    next_index = (index + 1) % total
    prompt_text = str(prompt.get("prompt_text") or "")
    copy_label = "📋 Скопировать" if len(prompt_text) <= 256 else "📋 Скопировать начало"
    rows: list[list[types.InlineKeyboardButton]] = [
        [
            types.InlineKeyboardButton(
                text="◀️", callback_data=f"bp:{mode_code}:{prev_index}"
            ),
            types.InlineKeyboardButton(text=f"{index + 1}/{total}", callback_data="noop"),
            types.InlineKeyboardButton(
                text="▶️", callback_data=f"bp:{mode_code}:{next_index}"
            ),
        ],
        [
            types.InlineKeyboardButton(text="⭐ Лучшие", callback_data="bp:u:0"),
            types.InlineKeyboardButton(text="🔥 Популярные", callback_data="bp:p:0"),
            types.InlineKeyboardButton(text="🆕 Новые", callback_data="bp:n:0"),
        ],
        [
            types.InlineKeyboardButton(
                text=f"❤️ {int(prompt.get('likes') or 0)}",
                callback_data=f"bpl:{prompt_id}:{mode_code}:{index}",
            ),
            types.InlineKeyboardButton(
                text="📄 Полный prompt",
                callback_data=f"bpu:{prompt_id}",
            ),
        ],
    ]
    if prompt_text:
        rows.append(
            [
                types.InlineKeyboardButton(
                    text=copy_label,
                    copy_text=types.CopyTextButton(text=prompt_text[:256]),
                )
            ]
        )
    rows.extend(
        [
            [
                types.InlineKeyboardButton(
                    text="🖼 Создать фото",
                    callback_data="create_image_text_new",
                ),
                types.InlineKeyboardButton(
                    text="🎬 Создать видео",
                    callback_data="create_video_new",
                ),
            ],
            [
                types.InlineKeyboardButton(text="🖼 Лента", callback_data="menu_feed"),
                types.InlineKeyboardButton(text="🏠 Главное меню", callback_data="back_main"),
            ],
        ]
    )
    return types.InlineKeyboardMarkup(inline_keyboard=rows)


def _build_prompt_use_keyboard() -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup(
        inline_keyboard=[
            [
                types.InlineKeyboardButton(
                    text="🖼 Создать фото",
                    callback_data="create_image_text_new",
                ),
                types.InlineKeyboardButton(
                    text="🎬 Создать видео",
                    callback_data="create_video_new",
                ),
            ],
            [
                types.InlineKeyboardButton(text="📚 Библиотека", callback_data="menu_prompts"),
                types.InlineKeyboardButton(text="🏠 Главное меню", callback_data="back_main"),
            ],
        ]
    )


async def _render_prompt_library(
    message: types.Message,
    prompts: list[dict],
    *,
    index: int = 0,
    mode_code: str = "u",
) -> None:
    if not prompts:
        await _safe_show_text(
            message,
            "📚 <b>Библиотека промптов</b>\n\n"
            "Пока здесь нет одобренных промптов. Новые промпты появятся после модерации.",
            reply_markup=get_back_keyboard(),
            parse_mode="HTML",
        )
        return

    total = len(prompts)
    index = _clamp(index, 0, total - 1)
    prompt = prompts[index]
    await _safe_show_text(
        message,
        _build_prompt_card_text(
            prompt,
            index=index,
            total=total,
            mode_code=mode_code,
        ),
        reply_markup=_build_prompt_keyboard(
            prompt,
            index=index,
            total=total,
            mode_code=mode_code,
        ),
        parse_mode="HTML",
    )


async def _render_prompt_deeplink(message: types.Message, prompt_id: str) -> bool:
    prompt = await get_prompt_by_id(_parse_int(prompt_id), approved_public_only=True)
    if not prompt:
        await message.answer(
            "📚 <b>Библиотека промптов</b>\n\nПромпт не найден или ещё не опубликован.",
            reply_markup=get_back_keyboard(),
            parse_mode="HTML",
        )
        return True

    prompts = await _fetch_prompt_cards("u")
    index = next((i for i, item in enumerate(prompts) if item.get("id") == prompt.get("id")), -1)
    if index < 0:
        prompts.insert(0, prompt)
        index = 0
    await _render_prompt_library(message, prompts, index=index, mode_code="u")
    return True


async def _send_full_prompt(message: types.Message, prompt: dict) -> None:
    raw_prompt = str(prompt.get("prompt_text") or "").strip()
    if not raw_prompt:
        await message.answer(
            "У этого элемента нет текста prompt.",
            reply_markup=_build_prompt_use_keyboard(),
        )
        return

    # HTML escaping can expand special characters, so keep raw chunks conservative.
    chunk_size = 500
    chunks = [
        raw_prompt[i : i + chunk_size] for i in range(0, len(raw_prompt), chunk_size)
    ] or [raw_prompt]
    title = html.escape(str(prompt.get("title") or "Промпт"))
    for idx, chunk in enumerate(chunks):
        part = f" · часть {idx + 1}/{len(chunks)}" if len(chunks) > 1 else ""
        await message.answer(
            f"📄 <b>{title}</b>{part}\n\n<pre>{html.escape(chunk)}</pre>",
            reply_markup=_build_prompt_use_keyboard() if idx == len(chunks) - 1 else None,
            parse_mode="HTML",
        )


@router.callback_query(F.data == "ux_create")
async def show_create_hub(callback: types.CallbackQuery, state: FSMContext):
    """Показывает сценарии создания."""
    await state.clear()
    user = await get_or_create_user(callback.from_user.id)
    text = (
        "✨ <b>Создать</b>\n"
        f"🍌 Баланс: <code>{user.credits}</code> бананов\n\n"
        "Выберите, что хотите получить. Можно использовать готовый сценарий "
        "или открыть пошаговый режим."
    )
    await callback.message.edit_text(
        text, reply_markup=get_create_hub_keyboard(), parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data == "ux_edit")
async def show_edit_hub(callback: types.CallbackQuery, state: FSMContext):
    """Показывает сценарии редактирования фото."""
    await state.clear()
    user = await get_or_create_user(callback.from_user.id)
    text = (
        "✏️ <b>Изменить фото</b>\n"
        f"🍌 Баланс: <code>{user.credits}</code> бананов\n\n"
        "Здесь можно поменять стиль, фон, одежду, детали или настроение кадра.\n"
        "Сначала выберите сценарий ниже."
    )
    await callback.message.edit_text(
        text, reply_markup=get_edit_hub_keyboard(), parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data == "ux_animate")
async def show_animate_hub(callback: types.CallbackQuery, state: FSMContext):
    """Показывает сценарии оживления."""
    await state.clear()
    user = await get_or_create_user(callback.from_user.id)
    text = (
        "🎬 <b>Оживить</b>\n"
        f"🍌 Баланс: <code>{user.credits}</code> бананов\n\n"
        "Выберите, как хотите сделать видео:\n"
        "• оживить фото\n"
        "• перенести движение\n"
        "• использовать видео-референсы"
    )
    await callback.message.edit_text(
        text, reply_markup=get_animate_hub_keyboard(), parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data == "ux_more")
async def show_more_menu(callback: types.CallbackQuery, state: FSMContext):
    """Показывает вторичные разделы."""
    await state.clear()
    user = await get_or_create_user(callback.from_user.id)
    text = (
        "⋯ <b>Ещё</b>\n"
        f"🍌 Баланс: <code>{user.credits}</code> бананов\n\n"
        "Здесь находятся баланс, помощь, поддержка и юридические документы."
    )
    await _safe_show_text(
        callback.message, text, reply_markup=get_more_menu_keyboard(), parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data == "noop")
async def noop_callback(callback: types.CallbackQuery):
    await _safe_callback_answer(callback)


@router.callback_query(F.data == "menu_feed")
async def show_feed(callback: types.CallbackQuery, state: FSMContext):
    """Показывает публичную ленту как карусель в одном сообщении."""
    await _safe_callback_answer(callback)
    await state.clear()
    logger.info(
        "Opening feed from main menu: telegram_id=%s message_id=%s",
        callback.from_user.id if callback.from_user else None,
        callback.message.message_id if callback.message else None,
    )
    target_message = callback.message
    try:
        if callback.message:
            target_message = await callback.message.answer(
                "🖼 Открываю ленту…",
                reply_to_message_id=None,
            )
    except Exception as e:
        logger.info("Cannot send temporary feed loading message: %s", e)
        target_message = callback.message
    await _render_feed_by_source(
        target_message,
        telegram_id=callback.from_user.id,
        source_code="r",
        index=0,
        photo_index=0,
        replace_message=True,
    )


@router.message(Command("feed"), StateFilter(None))
async def cmd_feed(message: types.Message, state: FSMContext):
    """Команда /feed: публичная лента в боте."""
    await state.clear()
    await _render_feed_by_source(
        message,
        telegram_id=message.from_user.id,
        source_code="r",
        index=0,
        photo_index=0,
    )


@router.callback_query(F.data.startswith("bf:"))
async def navigate_feed(callback: types.CallbackQuery):
    parts = (callback.data or "").split(":")
    source_code = parts[1] if len(parts) > 1 and parts[1] in FEED_SOURCE_CODES else "r"
    index = _parse_int(parts[2], 0) if len(parts) > 2 else 0
    photo_index = _parse_int(parts[3], 0) if len(parts) > 3 else 0
    await _safe_callback_answer(callback)
    await _render_feed_by_source(
        callback.message,
        telegram_id=callback.from_user.id,
        source_code=source_code,
        index=index,
        photo_index=photo_index,
    )


@router.callback_query(F.data.startswith("bfp:"))
async def navigate_profile_feed(callback: types.CallbackQuery):
    parts = (callback.data or "").split(":")
    referral_code = parts[1] if len(parts) > 1 else ""
    index = _parse_int(parts[2], 0) if len(parts) > 2 else 0
    photo_index = _parse_int(parts[3], 0) if len(parts) > 3 else 0
    await _safe_callback_answer(callback)
    viewer = await get_or_create_user(callback.from_user.id)
    await _render_profile_feed_deeplink(
        callback.message,
        viewer,
        referral_code,
        index=index,
        photo_index=photo_index,
    )


@router.callback_query(F.data.startswith("bfdel:"))
async def delete_feed_card(callback: types.CallbackQuery):
    if not config.is_admin(callback.from_user.id):
        await _safe_callback_answer(callback, "Нет доступа", show_alert=True)
        return

    parts = (callback.data or "").split(":")
    gen_id = _parse_int(parts[1], 0) if len(parts) > 1 else 0
    mode = parts[2] if len(parts) > 2 else "s"
    viewer = await get_or_create_user(callback.from_user.id)

    removed = await remove_from_feed(gen_id, viewer.id, allow_any_user=True)
    if not removed:
        await _safe_callback_answer(callback, "Пост не найден", show_alert=True)
        return

    await _safe_callback_answer(callback, "Удалено из ленты")
    if mode == "p":
        referral_code = parts[3] if len(parts) > 3 else ""
        _remove_feed_card_caches(gen_id, viewer.id, profile_code=referral_code)
        index = _parse_int(parts[4], 0) if len(parts) > 4 else 0
        photo_index = _parse_int(parts[5], 0) if len(parts) > 5 else 0
        await _render_profile_feed_deeplink(
            callback.message,
            viewer,
            referral_code,
            index=index,
            photo_index=photo_index,
        )
    else:
        source_code = parts[3] if len(parts) > 3 and parts[3] in FEED_SOURCE_CODES else "r"
        _remove_feed_card_caches(gen_id, viewer.id)
        index = _parse_int(parts[4], 0) if len(parts) > 4 else 0
        photo_index = _parse_int(parts[5], 0) if len(parts) > 5 else 0
        await _render_feed_by_source(
            callback.message,
            telegram_id=callback.from_user.id,
            source_code=source_code,
            index=index,
            photo_index=photo_index,
        )


@router.callback_query(F.data.startswith("bfblur:"))
async def toggle_feed_blur(callback: types.CallbackQuery):
    parts = (callback.data or "").split(":")
    gen_id = _parse_int(parts[1], 0) if len(parts) > 1 else 0
    blurred = bool(_parse_int(parts[2], 0)) if len(parts) > 2 else False
    mode = parts[3] if len(parts) > 3 else "s"
    viewer = await get_or_create_user(callback.from_user.id)
    is_admin_viewer = config.is_admin(callback.from_user.id)

    updated = await set_feed_blurred(
        gen_id,
        viewer.id,
        blurred,
        allow_any_user=is_admin_viewer,
    )
    if not updated:
        await _safe_callback_answer(callback, "Пост не найден или нет доступа", show_alert=True)
        return

    await _safe_callback_answer(
        callback,
        "Blur включён" if blurred else "Blur снят",
    )
    if mode == "p":
        referral_code = parts[4] if len(parts) > 4 else ""
        _patch_like_caches(updated, viewer.id, profile_code=referral_code)
        index = _parse_int(parts[5], 0) if len(parts) > 5 else 0
        photo_index = _parse_int(parts[6], 0) if len(parts) > 6 else 0
        await _render_profile_feed_deeplink(
            callback.message,
            viewer,
            referral_code,
            index=index,
            photo_index=photo_index,
        )
    else:
        source_code = parts[4] if len(parts) > 4 and parts[4] in FEED_SOURCE_CODES else "r"
        _patch_like_caches(updated, viewer.id)
        index = _parse_int(parts[5], 0) if len(parts) > 5 else 0
        photo_index = _parse_int(parts[6], 0) if len(parts) > 6 else 0
        await _render_feed_by_source(
            callback.message,
            telegram_id=callback.from_user.id,
            source_code=source_code,
            index=index,
            photo_index=photo_index,
        )


@router.callback_query(F.data.startswith("bfl:"))
async def like_feed_card(callback: types.CallbackQuery):
    parts = (callback.data or "").split(":")
    gen_id = _parse_int(parts[1], 0) if len(parts) > 1 else 0
    source_code = parts[2] if len(parts) > 2 and parts[2] in FEED_SOURCE_CODES else "r"
    index = _parse_int(parts[3], 0) if len(parts) > 3 else 0
    photo_index = _parse_int(parts[4], 0) if len(parts) > 4 else 0
    user = await get_or_create_user(callback.from_user.id)
    cards = await _fetch_feed_cards(source_code, viewer_user_id=user.id)
    previous_card = _current_feed_card(cards, index)
    liked = await like_feed_generation(gen_id, user.id)
    if not liked:
        await _safe_callback_answer(callback, _feed_share_not_found_text(), show_alert=True)
        return

    _patch_like_caches(liked, user.id)
    cards = await _fetch_feed_cards(source_code, viewer_user_id=user.id)
    refreshed_index = next(
        (i for i, item in enumerate(cards) if item.get("id") == liked.get("id")),
        index,
    )
    await _render_feed_carousel(
        callback.message,
        cards,
        index=refreshed_index,
        photo_index=_reset_photo_index_if_needed(cards, refreshed_index, photo_index, previous_card),
        source_code=source_code,
    )
    await _safe_callback_answer(callback, "❤️ Готово")


@router.callback_query(F.data.startswith("bflp:"))
async def like_profile_feed_card(callback: types.CallbackQuery):
    parts = (callback.data or "").split(":")
    gen_id = _parse_int(parts[1], 0) if len(parts) > 1 else 0
    referral_code = parts[2] if len(parts) > 2 else ""
    index = _parse_int(parts[3], 0) if len(parts) > 3 else 0
    photo_index = _parse_int(parts[4], 0) if len(parts) > 4 else 0
    viewer = await get_or_create_user(callback.from_user.id)
    liked = await like_feed_generation(gen_id, viewer.id)
    if not liked:
        await _safe_callback_answer(callback, "Пост не найден", show_alert=True)
        return

    await _render_profile_feed_deeplink(
        callback.message,
        viewer,
        referral_code,
        index=index,
        photo_index=photo_index,
    )
    await _safe_callback_answer(callback, "❤️ Готово")


def _feed_telegram_share_url(username, gen_id, gen_type, referral_code, caption):
    from urllib.parse import quote, urlencode

    from bot.miniapp_links import remix_bot_link

    link_builder = {
        "image": remix_bot_link,
        "video": build_remix_link,
    }.get(gen_type, build_feed_bot_link)
    link = link_builder(username, gen_id, referral_code)
    # Telegram clients may only percent-decode, leaving form-style + as text.
    return "https://t.me/share/url?" + urlencode({"url": link, "text": caption}, quote_via=quote)


@router.callback_query(F.data.startswith("bfshare:"))
async def share_feed_with_caption(callback: types.CallbackQuery):
    # Compatibility for already delivered callback keyboards. Media cards
    # must enter the real post workflow, not a text-only Telegram share.
    from bot.services.feed_share_caption import get_share_caption

    if callback.message.chat.type != "private" or callback.message.chat.id != callback.from_user.id:
        await _safe_callback_answer(callback, "Откройте ленту в личном чате с ботом", show_alert=True)
        return
    gen_id = _parse_int((callback.data or "").removeprefix("bfshare:"), 0)
    current_card = await get_feed_generation_card(gen_id)
    if not current_card:
        await _safe_callback_answer(callback, "Пост не найден", show_alert=True)
        return
    if current_card.get("gen_type") == "image" or (
        current_card.get("gen_type") == "video" and getattr(callback.message, "video", None)
    ):
        from bot.handlers.telegram_photo_channel_share import offer_feed_photo_share

        await offer_feed_photo_share(callback)
        return
    card = await increment_feed_share(gen_id)
    if not card:
        await _safe_callback_answer(callback, "Пост не найден", show_alert=True)
        return
    sharer = await get_or_create_user(callback.from_user.id)
    username = await _bot_username(callback.bot)
    if not username:
        await _safe_callback_answer(callback, "Ссылка пока недоступна", show_alert=True)
        return
    url = _feed_telegram_share_url(
        username, card["id"], card.get("gen_type"), sharer.referral_code, await get_share_caption(),
    )
    await callback.message.answer(
        "Это отправка ссылки без фотографии и кнопки. Текст можно изменить перед отправкой.",
        reply_markup=types.InlineKeyboardMarkup(inline_keyboard=[[
            types.InlineKeyboardButton(text="Отправить ссылку (без кнопки)", url=url),
        ]]), parse_mode=None,
    )
    await _safe_callback_answer(callback)


@router.callback_query(F.data.startswith("bfs:"))
async def share_feed_card(callback: types.CallbackQuery):
    gen_id = _parse_int((callback.data or "").replace("bfs:", "", 1), 0)
    # Profile-only publications are also link-shareable; hidden cards are not.
    card = await increment_feed_share(gen_id, allow_profile=True)
    if not card:
        await _safe_callback_answer(callback, "Пост не найден", show_alert=True)
        return

    sharer = await get_or_create_user(callback.from_user.id)
    sharer_referral_code = getattr(sharer, "referral_code", None)
    username = await _bot_username(callback.bot)
    bot_link = _feed_share_link(username, card["id"], sharer_referral_code)
    miniapp_link = _feed_miniapp_link(username, card["id"], sharer_referral_code)
    await _safe_callback_answer(
        callback,
        f"Бот: {bot_link}\nMini App: {miniapp_link}",
        show_alert=True,
    )


@router.callback_query(F.data.startswith("bfr:"))
async def show_feed_references(callback: types.CallbackQuery):
    gen_id = _parse_int((callback.data or "").replace("bfr:", "", 1), 0)
    user = await get_or_create_user(callback.from_user.id)
    card = await get_feed_generation_card(gen_id, viewer_user_id=user.id)
    refs = _feed_card_public_references(card or {})
    if not card or not refs:
        await _safe_callback_answer(callback, "Референсы скрыты автором", show_alert=True)
        return

    media: list[types.InputMediaPhoto | types.InputMediaVideo] = []
    for kind, url in refs[:10]:
        if kind == "video":
            media.append(types.InputMediaVideo(media=url, supports_streaming=True))
        else:
            media.append(types.InputMediaPhoto(media=url))

    try:
        await callback.message.answer_media_group(media)
    except Exception as e:
        logger.info("Cannot send feed references media group: %s", e)
        links = "\n".join(
            f"{index}. {html.escape(url)}"
            for index, (_kind, url) in enumerate(refs[:10], start=1)
        )
        await callback.message.answer(
            f"🧩 <b>Открытые референсы</b>\n\n{links}",
            parse_mode="HTML",
        )
    await _safe_callback_answer(callback, "Референсы отправлены")


@router.callback_query(F.data == "menu_prompts")
async def show_prompt_library(callback: types.CallbackQuery, state: FSMContext):
    """Показывает библиотеку промптов внутри Telegram-бота."""
    await _safe_callback_answer(callback)
    await state.clear()
    prompts = await _fetch_prompt_cards("u")
    await _render_prompt_library(callback.message, prompts, index=0, mode_code="u")


@router.message(Command("prompts"), StateFilter(None))
async def cmd_prompts(message: types.Message, state: FSMContext):
    """Команда /prompts: библиотека промптов в боте."""
    await state.clear()
    prompts = await _fetch_prompt_cards("u")
    await _render_prompt_library(message, prompts, index=0, mode_code="u")


@router.callback_query(F.data.startswith("bp:"))
async def navigate_prompt_library(callback: types.CallbackQuery):
    parts = (callback.data or "").split(":")
    mode_code = parts[1] if len(parts) > 1 and parts[1] in PROMPT_MODE_CODES else "u"
    index = _parse_int(parts[2], 0) if len(parts) > 2 else 0
    prompts = await _fetch_prompt_cards(mode_code)
    await _render_prompt_library(
        callback.message,
        prompts,
        index=index,
        mode_code=mode_code,
    )
    await _safe_callback_answer(callback)


@router.callback_query(F.data.startswith("bpl:"))
async def like_prompt_card(callback: types.CallbackQuery):
    parts = (callback.data or "").split(":")
    prompt_id = _parse_int(parts[1], 0) if len(parts) > 1 else 0
    mode_code = parts[2] if len(parts) > 2 and parts[2] in PROMPT_MODE_CODES else "u"
    index = _parse_int(parts[3], 0) if len(parts) > 3 else 0
    user = await get_or_create_user(callback.from_user.id)
    liked = await like_prompt(prompt_id, user.id)
    if not liked:
        await _safe_callback_answer(callback, "Промпт не найден", show_alert=True)
        return

    prompts = await _fetch_prompt_cards(mode_code)
    refreshed_index = next(
        (i for i, item in enumerate(prompts) if item.get("id") == liked.get("id")),
        index,
    )
    await _render_prompt_library(
        callback.message,
        prompts,
        index=refreshed_index,
        mode_code=mode_code,
    )
    await _safe_callback_answer(callback, "❤️ Готово")


@router.callback_query(F.data.startswith("bpu:"))
async def send_prompt_to_use(callback: types.CallbackQuery):
    prompt_id = _parse_int((callback.data or "").replace("bpu:", "", 1), 0)
    user = await get_or_create_user(callback.from_user.id)
    prompt = await use_prompt(prompt_id, user.id)
    if not prompt:
        await _safe_callback_answer(callback, "Промпт не найден", show_alert=True)
        return

    await _send_full_prompt(callback.message, prompt)
    await _safe_callback_answer(callback, "Prompt отправлен")


@router.callback_query(F.data == SUBSCRIPTION_CHECK_CALLBACK)
async def check_required_subscription(callback: types.CallbackQuery, state: FSMContext):
    """Re-check required channel subscription and open the main menu."""
    subscription_required = await is_channel_subscription_required()
    if subscription_required:
        result = await check_required_channel_subscription(
            callback.bot,
            callback.from_user.id,
            use_cache=False,
        )
    else:
        result = None

    if should_block_for_subscription(result):
        text = (
            "🔐 Доступ к боту открыт только подписчикам канала "
            f"@{REQUIRED_CHANNEL_USERNAME}.\n\n"
            "Подпишитесь на канал и нажмите «Проверить подписку»."
        )
        try:
            await callback.message.edit_text(
                text,
                reply_markup=get_required_subscription_keyboard(),
            )
        except Exception as e:
            if _should_log_edit_warning(e):
                logger.warning("Cannot edit subscription gate message: %s", e)
            await callback.message.answer(
                text,
                reply_markup=get_required_subscription_keyboard(),
            )
        await _safe_callback_answer(
            callback,
            "Подписка пока не найдена",
            show_alert=True,
        )
        return

    await state.clear()
    user = await get_or_create_user(callback.from_user.id)
    welcome_text = _build_main_menu_text(user.credits)
    _set_user_menu(callback.from_user.id, "main_menu")

    try:
        await callback.message.edit_text(
            welcome_text,
            reply_markup=get_main_menu_keyboard(user.credits, callback.from_user.id),
            parse_mode="HTML",
        )
    except Exception as e:
        if _should_log_edit_warning(e):
            logger.warning("Cannot edit subscription success message: %s", e)
        await callback.message.answer(
            welcome_text,
            reply_markup=get_main_menu_keyboard(user.credits, callback.from_user.id),
            parse_mode="HTML",
        )
    await _safe_callback_answer(callback, "✅ Подписка подтверждена")


@router.callback_query(F.data.startswith("wba:"))
async def telegram_browser_auth_decision(callback: types.CallbackQuery):
    """Accept web login only from an authenticated Telegram callback sender."""
    from bot.telegram_browser_approval import decide

    await decide(callback)


@router.message(CommandStart())
async def cmd_start(
    message: types.Message, state: FSMContext, private_chat_evidence_recorded_for: int | None = None,
):
    """Обработчик команды /start"""
    from bot.services.telegram_photo_repeat_links import START_PREFIX, UNAVAILABLE

    # Извлекаем аргументы deep linking
    args = message.text.split()[1:] if message.text and len(message.text.split()) > 1 else []
    # Website sign-in is not a navigation command: preserve any generation FSM.
    if not (args and args[0].startswith("auth_")):
        await state.clear()
    logger.info(
        "Start command received: user_id=%s username=%s args=%s",
        getattr(message.from_user, "id", None),
        getattr(message.from_user, "username", None),
        ["<browser-login>"] if args and args[0].startswith("auth_")
        else ["<photo-repeat>"] if args and args[0].startswith(START_PREFIX) else args,
    )

    if args and args[0].startswith("auth_"):
        # Handle the opaque one-time browser challenge before referral parsing
        # and ordinary /start navigation. Never print the raw token in logs.
        from bot.telegram_browser_approval import send_confirmation

        await get_or_create_user(message.from_user.id)
        if private_chat_evidence_recorded_for != message.from_user.id:
            await mark_telegram_chat_available(message.from_user.id)
        await _sync_telegram_profile(message.from_user)
        await send_confirmation(message, args[0][5:])
        return

    shared_photo = None
    if args and args[0].startswith(START_PREFIX):
        from bot.handlers.generation import get_shared_photo_repeat

        if message.chat.type != "private":
            return
        shared_photo = await get_shared_photo_repeat(args[0].removeprefix(START_PREFIX))
        if not shared_photo:
            await message.answer(UNAVAILABLE)
            return

    # Определяем реферальный код из любого типа deep link (единая функция)
    from bot.services.referral_service import referral_code_from_start_param
    referral_code_from_args: str | None = None
    if shared_photo:
        referral_code_from_args = shared_photo[0].referral_code
    elif args:
        code = referral_code_from_start_param(args[0])
        if code:
            referral_code_from_args = code

    # Создаём или получаем пользователя (referred_by=NULL для новых)
    user = await get_or_create_user(message.from_user.id)
    if private_chat_evidence_recorded_for != message.from_user.id:
        await mark_telegram_chat_available(message.from_user.id)
    await _sync_telegram_profile(message.from_user)

    # Пытаемся привязать реферала через единый сервис (если есть код и пользователь новый/без привязки)
    if user and not user.referred_by and referral_code_from_args:
        from bot.services.referral_service import process_referral_click
        ref_result = await process_referral_click(
            message.from_user.id,
            referral_code_from_args,
            source="start",
            start_param=referral_code_from_args,
        )
        if ref_result.attached and ref_result.notify_partner and ref_result.referrer_telegram_id:
            from bot.database import get_user_by_referral_code
            referrer = await get_user_by_referral_code(ref_result.clicked_code or "")
            if referrer:
                await _notify_partner_about_new_referral(
                    message.bot,
                    referrer_telegram_id=referrer.telegram_id,
                    referred=message.from_user,
                )
        # Обновляем пользователя после возможной привязки
        user = await get_or_create_user(message.from_user.id)

    if shared_photo:
        from bot.handlers.generation import open_shared_photo_repeat

        await open_shared_photo_repeat(message, state, args[0].removeprefix(START_PREFIX), shared_photo)
        return

    if args and args[0].startswith("success_"):
        # Извлекаем order_id из аргумента
        order_id = args[0].replace("success_", "")

        # Проверяем транзакцию в базе данных
        from bot.database import get_transaction_by_order, update_transaction_status
        from bot.handlers.payments import _complete_transaction, _resolve_payment_state

        transaction = await get_transaction_by_order(order_id)

        if transaction:
            if transaction.status == "completed":
                await message.answer(
                    f"✅ <b>Оплата уже обработана!</b>"
                    f"🍌 Ваш баланс: <code>{user.credits}</code> бананов",
                    reply_markup=get_main_menu_keyboard(user.credits, message.from_user.id),
                    parse_mode="HTML",
                )
                return
            elif transaction.status == "pending":
                pstate = await _resolve_payment_state(transaction)

                if pstate.get("paid"):
                    await _complete_transaction(order_id, bot=message.bot)

                    user = await get_or_create_user(message.from_user.id)

                    await message.answer(
                        f"🎉 <b>Оплата успешно обработана!</b>"
                        f"🍌 Начислено: <code>{transaction.credits}</code> бананов\n"
                        f"💰 Сумма: <code>{transaction.amount_rub}</code> ₽\n"
                        f"💎 Ваш баланс: <code>{user.credits}</code> бананов",
                        reply_markup=get_main_menu_keyboard(user.credits, message.from_user.id),
                        parse_mode="HTML",
                    )
                    return

                if pstate.get("failed"):
                    await update_transaction_status(order_id, "failed")
                    await message.answer(
                        "⚠️ <b>Оплата не подтверждена</b>\n"
                        "Похоже, платёж отменён или истёк. Попробуй создать новый.",
                        reply_markup=get_main_menu_keyboard(user.credits, message.from_user.id),
                        parse_mode="HTML",
                    )
                    return

                await message.answer(
                    "⏳ <b>Оплата в обработке...</b>"
                    "Пожалуйста, подождите. Кредиты будут начислены в течение нескольких минут.",
                    reply_markup=get_main_menu_keyboard(user.credits, message.from_user.id),
                    parse_mode="HTML",
                )
                return
        else:
            await message.answer(
                "❌ <b>Транзакция не найдена</b>" "Пожалуйста, свяжитесь с поддержкой.",
                reply_markup=get_main_menu_keyboard(user.credits, message.from_user.id),
                parse_mode="HTML",
            )
            return

    elif args and args[0].startswith("fail_"):
        await message.answer(
            "❌ <b>Оплата не была завершена</b>"
            "Вы можете попробовать снова в любое время.",
            reply_markup=get_main_menu_keyboard(user.credits, message.from_user.id),
            parse_mode="HTML",
        )
        return

    elif args and args[0].startswith("feed_"):
        feed_gen_id, _referral_code = _split_feed_deeplink(
            args[0].replace("feed_", "", 1)
        )
        # Привязка реферала обрабатывается в общем блоке выше (строки 3511-3526)
        await _render_feed_deeplink(
            message,
            user,
            feed_gen_id,
        )
        return

    elif args and args[0].startswith("repeatphoto_"):
        await message.answer(
            "Старая ссылка не содержит саму работу. Попросите автора поделиться фото заново."
        )
        return

    elif args and args[0].startswith("photoremix_"):
        gen_id, _ = _split_feed_deeplink(args[0].removeprefix("photoremix_"))
        await _open_shared_profile_photo_repeat(message, state, user, gen_id)
        return

    elif args and args[0].startswith("remix_"):
        feed_gen_id, _referral_code = _split_feed_deeplink(
            args[0].replace("remix_", "", 1)
        )
        # Привязка реферала обрабатывается в общем блоке выше
        await _render_feed_deeplink(
            message,
            user,
            feed_gen_id,
        )
        return

    elif args and args[0].startswith("prompt_"):
        await _render_prompt_deeplink(
            message,
            args[0].replace("prompt_", "", 1),
        )
        return

    elif args and args[0].startswith("posts_"):
        profile_code, _referral_code = _split_feed_deeplink(
            args[0].replace("posts_", "", 1)
        )
        # Привязка реферала обрабатывается в общем блоке выше
        await _render_profile_feed_deeplink(
            message,
            user,
            profile_code,
        )
        return

    referral_bonus_text = ""
    main_menu_referral_code = None
    if args and args[0].startswith("ref_"):
        referral_code = args[0].replace("ref_", "", 1)
        main_menu_referral_code = referral_code.strip().upper() or None
        # Уведомление реферрера, если привязка уже произошла в get_or_create_user
        if user.referred_by:
            referral_bonus_text = (
                "\n🎁 <b>Реферальный бонус активирован!</b>\n"
                "Вы получили бонус за регистрацию по приглашению."
            )
        else:
            # Fallback — старый путь, если get_or_create_user не смог привязать
            referral_bonus_text = await _activate_referral_code(
                message.bot,
                message.from_user,
                referral_code,
            )

    welcome_text = _build_main_menu_text(user.credits, referral_bonus_text)

    try:
        await message.answer(
            welcome_text,
            reply_markup=get_main_menu_keyboard(user.credits, message.from_user.id, mini_app_referral_code=main_menu_referral_code),
            parse_mode="HTML",
        )
    except TelegramBadRequest as e:
        if "chat not found" in str(e).lower():
            logger.warning(
                f"Chat not found for user {message.from_user.id}, user may have deleted chat or blocked bot"
            )
        else:
            raise

    # Запоминаем, что пользователь в главном меню
    _set_user_menu(message.from_user.id, "main_menu")


@router.message(Command("check_ref"), StateFilter(None))
async def cmd_check_ref(message: types.Message):
    """Команда /check_ref <CODE> — диагностика реферального кода."""
    args = message.text.split()[1:] if len(message.text.split()) > 1 else []
    if not args:
        await message.answer(
            "🔍 <b>Проверка реферального кода</b>\n\n"
            "Использование: <code>/check_ref КОД</code>\n"
            "Например: <code>/check_ref JXZWPGFA</code>\n\n"
            "Покажет, существует ли такой код и кому принадлежит.",
            parse_mode="HTML",
        )
        return

    code = args[0].strip().upper()
    referrer = await get_user_by_referral_code(code)
    if not referrer:
        await message.answer(
            f"❌ Код <code>{code}</code> не найден в базе данных.\n\n"
            "Возможные причины:\n"
            "• код введён с ошибкой\n"
            "• пользователь удалил свой код\n"
            "• код был изменён",
            parse_mode="HTML",
        )
        return

    # Считаем сколько рефералов привёл этот пользователь
    async with db_backend.connect(DATABASE_PATH) as db:
        db.row_factory = db_backend.Row
        cursor = await db.execute(
            "SELECT COUNT(*) as cnt FROM users WHERE referred_by = ?",
            (referrer.id,),
        )
        ref_count = (await cursor.fetchone())["cnt"] or 0
        cursor = await db.execute(
            "SELECT COUNT(*) as cnt FROM users WHERE referred_by = ? AND created_at >= datetime('now', '-1 hour')",
            (referrer.id,),
        )
        hourly_count = (await cursor.fetchone())["cnt"] or 0

    await message.answer(
        f"✅ <b>Код найден!</b>\n\n"
        f"Код: <code>{code}</code>\n"
        f"Владелец: <code>{referrer.telegram_id}</code>\n"
        f"Рефералов: {ref_count}\n"
        f"За последний час: {hourly_count}\n"
        f"(лимит: {REFERRAL_ANTIFRAUD_MAX_PER_HOUR}/час, {REFERRAL_ANTIFRAUD_MAX_PER_DAY}/день)\n\n"
        f"Антифрод блокировка кода: {'ДА' if code in REFERRAL_ANTIFRAUD_BLOCK_CODES else 'НЕТ'}\n"
        f"Антифрод блокировка владельца: {'ДА' if referrer.telegram_id in REFERRAL_ANTIFRAUD_BLOCK_REFERRER_IDS else 'НЕТ'}",
        parse_mode="HTML",
    )


@router.message(Command("help"), StateFilter(None))
async def cmd_help(message: types.Message):
    """Обработчик команды /help"""
    help_text = (
        "📖 <b>Помощь</b>\n"
        "Коротко и простыми словами.\n\n"
        "<b>Фото</b>\n"
        "• можно создать фото с нуля\n"
        "• можно изменить готовое фото\n"
        "• можно добавить фото-референсы для большей точности\n\n"
        "<b>Видео</b>\n"
        "• можно сделать видео из текста\n"
        "• можно оживить фото\n"
        "• можно использовать видео-референсы\n\n"
        "<b>Дополнительно</b>\n"
        "• Motion Control переносит движение из видео на фото\n"
        "• «Промпт по фото» помогает разобрать картинку в описание\n"
        "• баланс можно пополнить прямо в боте\n\n"
        "<b>Как получить хороший результат</b>\n"
        "• пишите простыми фразами, что хотите увидеть\n"
        "• добавляйте стиль, свет, ракурс и настроение\n"
        "• используйте референсы, если важно сохранить человека или стиль\n\n"
        "<b>Поддержка</b>\n"
        "@only_tany"
    )

    await message.answer(help_text, reply_markup=get_back_keyboard(), parse_mode="HTML")


@router.callback_query(F.data == "menu_help")
async def show_help(callback: types.CallbackQuery):
    """Показывает справку через inline-кнопку"""
    help_text = (
        "📖 <b>Помощь</b>\n\n"
        "<b>Что можно сделать в боте</b>\n"
        "• создать фото по промпту\n"
        "• изменить фото\n"
        "• создать видео из текста, фото или видео\n"
        "• запустить Motion Control\n"
        "• разобрать фото в готовый промпт\n\n"
        "<b>О чём можно спросить AI-ассистента</b>\n"
        "• какую модель выбрать под задачу\n"
        "• как написать сильный промпт\n"
        "• какой формат лучше для Reels, TikTok, YouTube\n"
        "• как использовать референсы\n"
        "• как работает Motion Control\n"
        "• сколько стоит нужный сценарий\n\n"
        "<b>Поддержка</b>\n"
        "@only_tany"
    )

    try:
        await callback.message.edit_text(
            help_text, reply_markup=get_back_keyboard(), parse_mode="HTML"
        )
    except Exception as e:
        if _should_log_edit_warning(e):
            logger.warning(f"Cannot edit message in show_help: {e}")
        await callback.message.answer(
            help_text, reply_markup=get_back_keyboard(), parse_mode="HTML"
        )
    await callback.answer()


@router.callback_query(F.data == "menu_prompt_channel")
async def show_prompt_channel(callback: types.CallbackQuery):
    """Показывает информацию о канале с промптами."""
    text = (
        "📚 <b>Канал промптов</b>\n\n"
        "Здесь позже будет ссылка на канал с готовыми промптами и примерами.\n\n"
        "Пока можно использовать:\n"
        "• кнопку <b>Промпт по фото</b> для разбора референса\n"
        "• AI-помощника для сборки промпта под вашу задачу\n\n"
        "Когда добавите ссылку на канал, её можно будет поставить сюда отдельной кнопкой."
    )
    try:
        await callback.message.edit_text(
            text, reply_markup=get_back_keyboard(), parse_mode="HTML"
        )
    except Exception as e:
        if _should_log_edit_warning(e):
            logger.warning(f"Cannot edit message in show_prompt_channel: {e}")
        await callback.message.answer(
            text, reply_markup=get_back_keyboard(), parse_mode="HTML"
        )
    await callback.answer()


@router.callback_query(F.data == "back_main")
async def back_to_main(callback: types.CallbackQuery, state: FSMContext):
    """Возврат в главное меню"""
    await state.clear()

    user = await get_or_create_user(callback.from_user.id)

    # Запоминаем, что пользователь в главном меню
    _set_user_menu(callback.from_user.id, "main_menu")

    welcome_text = _build_main_menu_text(user.credits)

    try:
        await callback.message.edit_text(
            welcome_text,
            reply_markup=get_main_menu_keyboard(user.credits, callback.from_user.id),
            parse_mode="HTML",
        )
    except Exception as e:
        # Если сообщение нельзя отредактировать (например, нет текста или сообщение удалено)
        if _should_log_edit_warning(e):
            logger.warning(f"Cannot edit message: {e}")
        # Отправляем новое сообщение
        await callback.message.answer(
            welcome_text,
            reply_markup=get_main_menu_keyboard(user.credits, callback.from_user.id),
            parse_mode="HTML",
        )


@router.callback_query(F.data == "menu_balance")
async def show_balance(callback: types.CallbackQuery):
    """Показывает баланс и статистику пользователя"""
    user = await get_or_create_user(callback.from_user.id)
    stats = await get_user_stats(callback.from_user.id)

    balance_text = _build_balance_text(stats)

    await callback.message.edit_text(
        balance_text,
        reply_markup=get_balance_keyboard(user.credits),
        parse_mode="HTML",
    )


@router.message(Command("ref"), StateFilter(None))
@router.message(Command("earn"), StateFilter(None))
async def cmd_partner(message: types.Message):
    """Показывает партнёрскую программу."""
    await render_partner_program(message, user_id=message.from_user.id)


@router.callback_query(F.data.in_({"menu_referrals", "menu_partner"}))
async def show_partner(callback: types.CallbackQuery, state: FSMContext):
    """Показывает партнёрскую программу."""
    await _safe_callback_answer(callback)
    await state.clear()
    await render_partner_program(callback.message, user_id=callback.from_user.id)


@router.callback_query(F.data == "legal_documents")
async def show_legal_documents(callback: types.CallbackQuery):
    """Show documents without replacing active checkout or invoice messages."""
    await callback.message.answer(
        "📄 <b>Юридические документы</b>\n\n"
        "Ознакомьтесь с условиями сервиса и обработкой персональных данных:",
        reply_markup=get_legal_documents_keyboard(),
        parse_mode="HTML",
    )
    await _safe_callback_answer(callback)


async def _show_legal_document(
    callback: types.CallbackQuery, *, kind: str, title: str
) -> None:
    """Show the full approved legal text in Telegram messages, not as a file."""
    if callback.message is None:
        await callback.answer("Документ недоступен в этом сообщении", show_alert=True)
        return

    try:
        parts = telegram_text_parts(document_text(kind))
        if not parts:
            raise ValueError(f"Empty legal document: {kind}")
    except (OSError, ValueError) as exc:
        logger.warning(
            "Legal document text unavailable: kind=%s type=%s",
            kind,
            type(exc).__name__,
        )
        await callback.answer(
            "Документ пока недоступен. Обратитесь в поддержку.",
            show_alert=True,
        )
        return

    await _safe_callback_answer(callback)
    try:
        await send_legal_parts(
            callback.message, parts, get_legal_document_view_keyboard()
        )
    except Exception:
        logger.exception("Failed to deliver legal document text: kind=%s", kind)
        await callback.message.answer(
            "Не удалось полностью показать документ. Повторите попытку позже.",
            reply_markup=get_legal_document_view_keyboard(),
        )


@router.callback_query(F.data.in_({"partner_offer", "more_public_offer"}))
async def show_partner_offer(callback: types.CallbackQuery):
    """Fallback legacy route; the higher-priority router handles the offer."""
    await _show_legal_document(
        callback,
        kind="offer",
        title="📜 Публичная оферта",
    )


@router.callback_query(F.data == "privacy_policy")
async def show_privacy_policy(callback: types.CallbackQuery):
    """Expose the approved full privacy policy as plain chat text."""
    await _show_legal_document(
        callback,
        kind="privacy",
        title="🔒 Политика конфиденциальности",
    )

async def render_partner_program(target, user_id: int):
    """Рендерит экран партнёрской программы."""
    user = await get_or_create_user(user_id)
    stats = await get_partner_overview(user_id)

    bot = target.bot
    me = await bot.get_me()
    referral_code = user.referral_code or ""
    referral_link = (
        build_referral_link(me.username, referral_code)
        if referral_code
        else ""
    )
    referral_bot_link_str = (
        build_referral_bot_link(me.username, referral_code)
        if referral_code
        else ""
    )

    links_text = ""
    if referral_code:
        links_text = (
            "<b>Ваши ссылки:</b>\n"
            f"• На бота: <code>{referral_bot_link_str}</code>\n"
            f"• На Mini App: <code>{referral_link}</code>\n"
            "Для канала рекомендуем ссылку на бота (надёжнее).\n\n"
        )
    else:
        links_text = "Ссылка временно недоступна. Обновите кабинет.\n\n"

    text = (
        "💼 <b>Партнёрам</b>\n\n"
        "Это практическое руководство по участию в партнёрской программе.\n"
        f"{links_text}"
        f"<b>1 уровень</b> — ваш личный процент: <code>{stats['percent']}%</code> от всех покупок ваших рефералов.\n"
        f"<b>2 уровень</b> — <code>{stats['level2_percent']}%</code> от покупок рефералов ваших рефералов.\n\n"
        "<b>Как это работает:</b>\n"
        "• Пользователь переходит по вашей ссылке\n"
        "• Регистрируется и закрепляется за вами навсегда\n"
        "• После оплат рефералов начисляется денежное вознаграждение\n\n"
        "<b>2 уровень:</b>\n"
        f"Ваш реферал привёл ещё рефералов. С их покупок начисляется вознаграждение по вашей ставке — <code>{stats['level2_percent']}%</code>.\n"
        f"{'Для отдельных реферальных веток действуют индивидуальные ставки.' if stats.get('level2_has_branch_overrides') else ''}\n\n"
        f"• Вывод доступен после достижения минимальной суммы <code>{config.PARTNER_MIN_WITHDRAWAL_RUB:g}₽</code>\n"
        f"• Новый пользователь получает 🍌 <code>{stats['new_user_bonus']}</code> бананов при регистрации\n"
        f"• За реферала вам начисляется 🍌 <code>{stats['inviter_bonus']}</code> банана после его первой генерации, принятой сервисом в работу\n\n"
        "<b>Ваша статистика:</b>\n"
        f"👥 1 уровень: <code>{stats.get('level1_count', stats.get('referrals_count', 0))}</code>\n"
        f"👥 2 уровень: <code>{stats.get('level2_count', 0)}</code>\n"
        f"🔁 Повторы prompt: <code>{stats.get('prompt_repeat_balance_rub', 0)}</code> ₽\n"
        f"💰 К выводу: <code>{stats.get('balance_rub', 0)}</code> ₽\n"
        f"💸 Выведено: <code>{stats.get('withdrawn_rub', 0)}</code> ₽"
    )

    markup = get_partner_program_keyboard(
        referral_bot_link_str if referral_code else "",
        is_partner=stats.get("is_partner", False),
    )

    if isinstance(target, types.Message):
        await target.answer(text, reply_markup=markup, parse_mode="HTML")
    else:
        await target.edit_text(text, reply_markup=markup, parse_mode="HTML")


@router.callback_query(F.data == "partner_accept")
async def accept_partner(callback: types.CallbackQuery):
    """Compatibility path for stale activation buttons; no agreement is written."""
    await render_partner_program(callback.message, user_id=callback.from_user.id)
    await callback.answer("Партнёрская программа доступна всем пользователям")


@router.callback_query(F.data == "partner_stats")
async def partner_stats(callback: types.CallbackQuery):
    """Показывает детальную статистику партнёра."""
    stats = await get_partner_overview(callback.from_user.id)
    text = (
        "📈 <b>Детальная статистика</b>\n\n"
        f"• Всего рефералов: <code>{stats.get('referrals_count', 0)}</code>\n"
        f"• Активных за 7 дней: <code>{stats.get('active_7d', 0)}</code>\n"
        f"• Всего покупок: <code>{stats.get('total_payments', 0)}</code>\n"
        f"• Доход за 30 дней: <code>{stats.get('monthly_revenue', 0)}</code> ₽\n"
        f"• Баланс с повторов prompt: <code>{stats.get('prompt_repeat_balance_rub', 0)}</code> ₽\n"
        f"• Новые за сегодня: <code>{stats.get('today_payments', 0)}</code>\n"
        f"• Доход за сегодня: <code>{stats.get('today_revenue', 0)}</code> ₽\n"
    )
    # Подготавливаем корректную реферальную ссылку — без лишнего 'ref_' если кода нет
    user = await get_or_create_user(callback.from_user.id)
    me = await callback.bot.get_me()
    referral_code = user.referral_code
    referral_bot_link_str = (
        build_referral_bot_link(me.username, referral_code) if referral_code else ""
    )

    await callback.message.edit_text(
        text,
        reply_markup=get_partner_program_keyboard(
            referral_bot_link_str, is_partner=stats.get("is_partner", False)
        ),
        parse_mode="HTML",
    )
    await callback.answer()


def _partner_exchange_rate_rub_per_credit() -> float:
    return preset_manager.get_partner_exchange_rub_per_credit()


@router.callback_query(F.data == "partner_withdraw")
async def partner_withdraw(callback: types.CallbackQuery, state: FSMContext):
    """Запускает сценарий создания заявки на вывод."""
    stats = await get_partner_overview(callback.from_user.id)
    min_withdraw = config.PARTNER_MIN_WITHDRAWAL_RUB
    available_amount = await get_partner_available_withdrawal(callback.from_user.id)

    if not stats.get("is_partner", False):
        await callback.answer("Партнёрский кабинет временно недоступен", show_alert=True)
        return

    if available_amount < min_withdraw:
        await callback.message.edit_text(
            "🎟️ <b>Вывод заработка</b>\n\n"
            f"Сейчас доступно: <code>{available_amount:.2f}</code> ₽\n"
            f"Минимальная сумма вывода: <code>{min_withdraw}</code> ₽\n\n"
            "Когда баланс станет больше, здесь можно будет создать заявку на выплату.",
            reply_markup=get_back_keyboard("menu_partner"),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    await state.set_state(PaymentStates.waiting_partner_withdraw_requisites)
    await state.update_data(
        partner_withdraw_available=available_amount,
        partner_withdraw_min=min_withdraw,
    )

    await callback.message.edit_text(
        "🎟️ <b>Заявка на вывод</b>\n\n"
        f"Сейчас доступно: <code>{available_amount:.2f}</code> ₽\n"
        f"Минимальная сумма вывода: <code>{min_withdraw}</code> ₽\n\n"
        "Шаг 1 из 2. Отправьте платёжные данные одним сообщением.\n"
        "Например: номер карты / СБП / USDT TRC20 и имя получателя.",
        reply_markup=get_back_keyboard("menu_partner"),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "partner_exchange")
async def partner_exchange(callback: types.CallbackQuery, state: FSMContext):
    """Запускает сценарий обмена партнёрского баланса в бананы."""
    stats = await get_partner_overview(callback.from_user.id)
    available_amount = await get_partner_available_withdrawal(callback.from_user.id)
    rub_per_credit = _partner_exchange_rate_rub_per_credit()

    if not stats.get("is_partner", False):
        await callback.answer("Партнёрский кабинет временно недоступен", show_alert=True)
        return

    if available_amount < rub_per_credit:
        await callback.message.edit_text(
            "🍌 <b>Обмен в бананы</b>\n\n"
            f"Сейчас доступно: <code>{available_amount:.2f}</code> ₽\n"
            f"Текущий курс: <code>{rub_per_credit:g}</code> ₽ → <code>1</code> 🍌\n\n"
            "Пока суммы недостаточно даже для 1 банана.",
            reply_markup=get_back_keyboard("menu_partner"),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    max_credits = floor(available_amount / rub_per_credit)
    max_debit = max_credits * rub_per_credit
    await state.set_state(PaymentStates.waiting_partner_exchange_amount)
    await state.update_data(
        partner_exchange_available=available_amount,
        partner_exchange_rate=rub_per_credit,
    )
    await callback.message.edit_text(
        "🍌 <b>Обмен в бананы</b>\n\n"
        f"Доступно для обмена: <code>{available_amount:.2f}</code> ₽\n"
        f"Курс: <code>{rub_per_credit:g}</code> ₽ → <code>1</code> 🍌\n"
        f"Максимум сейчас: <code>{max_credits}</code> 🍌 за <code>{max_debit:.2f}</code> ₽\n\n"
        "Отправьте сумму в рублях, которую хотите обменять.\n"
        "Если сумма не кратна курсу, я округлю вниз до целого числа бананов.",
        reply_markup=get_back_keyboard("menu_partner"),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(PaymentStates.waiting_partner_exchange_amount)
async def partner_exchange_amount(message: types.Message, state: FSMContext):
    """Обменивает партнёрский баланс в бананы по текущему курсу."""
    raw_amount = (message.text or "").strip().replace(",", ".")
    try:
        requested_amount = round(float(raw_amount), 2)
    except ValueError:
        await message.answer(
            "❌ Неверная сумма. Введите число, например <code>150</code>.",
            reply_markup=get_back_keyboard("menu_partner"),
            parse_mode="HTML",
        )
        return

    data = await state.get_data()
    rub_per_credit = float(
        data.get("partner_exchange_rate") or _partner_exchange_rate_rub_per_credit()
    )
    available_amount = await get_partner_available_withdrawal(message.from_user.id)

    if requested_amount <= 0:
        await message.answer(
            "❌ Сумма должна быть больше нуля.",
            reply_markup=get_back_keyboard("menu_partner"),
        )
        return

    if requested_amount > available_amount:
        await message.answer(
            "❌ Сумма больше доступного остатка.\n\n"
            f"Сейчас можно обменять максимум: <code>{available_amount:.2f}</code> ₽.",
            reply_markup=get_back_keyboard("menu_partner"),
            parse_mode="HTML",
        )
        return

    credits_to_add = floor(requested_amount / rub_per_credit)
    debit_amount = round(credits_to_add * rub_per_credit, 2)
    if credits_to_add < 1:
        await message.answer(
            f"❌ Минимум для обмена сейчас: <code>{rub_per_credit:g}</code> ₽ за <code>1</code> 🍌.",
            reply_markup=get_back_keyboard("menu_partner"),
            parse_mode="HTML",
        )
        return

    result = await exchange_partner_balance_to_credits(
        message.from_user.id, requested_amount, rub_per_credit
    )
    if not result.get("ok"):
        reason = result.get("reason")
        if reason == "insufficient_balance":
            error_text = (
                "❌ Недостаточно доступного остатка для обмена.\n\n"
                f"Сейчас доступно: <code>{result.get('available_rub', available_amount):.2f}</code> ₽."
            )
        elif reason == "too_small":
            error_text = (
                f"❌ Минимум для обмена: <code>{rub_per_credit:g}</code> ₽ за <code>1</code> 🍌."
            )
        else:
            error_text = "❌ Не удалось выполнить обмен. Попробуйте ещё раз."
        await message.answer(
            error_text,
            reply_markup=get_back_keyboard("menu_partner"),
            parse_mode="HTML",
        )
        await state.clear()
        return

    rounded_down_text = ""
    if abs(debit_amount - requested_amount) >= 0.01:
        rounded_down_text = (
            f"\nЗапросили: <code>{requested_amount:.2f}</code> ₽\n"
            f"Списано по курсу: <code>{debit_amount:.2f}</code> ₽"
        )

    await message.answer(
        "✅ <b>Обмен выполнен</b>\n\n"
        f"Начислено: <code>{result['credits_added']}</code> 🍌\n"
        f"Списано с партнёрского баланса: <code>{result['debited_rub']:.2f}</code> ₽\n"
        f"Остаток доступно: <code>{result['available_rub_after']:.2f}</code> ₽"
        f"{rounded_down_text}",
        reply_markup=get_back_keyboard("menu_partner"),
        parse_mode="HTML",
    )
    await state.clear()


@router.message(PaymentStates.waiting_partner_withdraw_requisites)
async def partner_withdraw_requisites(message: types.Message, state: FSMContext):
    """Сохраняет реквизиты и запрашивает сумму."""
    requisites = (message.text or "").strip()
    if len(requisites) < 8:
        await message.answer(
            "❌ Слишком короткие платёжные данные. Отправьте реквизиты одним сообщением.",
            reply_markup=get_back_keyboard("menu_partner"),
        )
        return

    data = await state.get_data()
    available_amount = float(data.get("partner_withdraw_available", 0))
    min_withdraw = int(data.get("partner_withdraw_min", config.PARTNER_MIN_WITHDRAWAL_RUB))

    await state.update_data(partner_withdraw_requisites=requisites)
    await state.set_state(PaymentStates.waiting_partner_withdraw_amount)
    await message.answer(
        "🎟️ <b>Заявка на вывод</b>\n\n"
        f"Реквизиты сохранены.\n"
        f"Доступно: <code>{available_amount:.2f}</code> ₽\n"
        f"Минимум: <code>{min_withdraw}</code> ₽\n\n"
        "Шаг 2 из 2. Введите сумму вывода числом.",
        reply_markup=get_back_keyboard("menu_partner"),
        parse_mode="HTML",
    )


@router.message(PaymentStates.waiting_partner_withdraw_amount)
async def partner_withdraw_amount(message: types.Message, state: FSMContext):
    """Создаёт заявку на вывод и уведомляет админов."""
    raw_amount = (message.text or "").strip().replace(",", ".")
    try:
        amount_rub = round(float(raw_amount), 2)
    except ValueError:
        await message.answer(
            "❌ Неверная сумма. Введите число, например <code>2500</code>.",
            reply_markup=get_back_keyboard("menu_partner"),
            parse_mode="HTML",
        )
        return

    data = await state.get_data()
    requisites = (data.get("partner_withdraw_requisites") or "").strip()
    min_withdraw = int(data.get("partner_withdraw_min", config.PARTNER_MIN_WITHDRAWAL_RUB))
    available_amount = await get_partner_available_withdrawal(message.from_user.id)

    if amount_rub <= 0:
        await message.answer(
            "❌ Сумма должна быть больше нуля.",
            reply_markup=get_back_keyboard("menu_partner"),
        )
        return

    if amount_rub < min_withdraw:
        await message.answer(
            f"❌ Минимальная сумма вывода: <code>{min_withdraw}</code> ₽.",
            reply_markup=get_back_keyboard("menu_partner"),
            parse_mode="HTML",
        )
        return

    if amount_rub > available_amount:
        await message.answer(
            "❌ Сумма больше доступного остатка.\n\n"
            f"Сейчас можно запросить максимум: <code>{available_amount:.2f}</code> ₽.",
            reply_markup=get_back_keyboard("menu_partner"),
            parse_mode="HTML",
        )
        return

    withdrawal = await create_partner_withdrawal(
        message.from_user.id,
        amount_rub=amount_rub,
        method="manual",
        requisites=requisites,
    )
    if not withdrawal:
        await message.answer(
            "❌ Не удалось создать заявку. Проверьте сумму и попробуйте ещё раз.",
            reply_markup=get_back_keyboard("menu_partner"),
        )
        await state.clear()
        return

    await _notify_admins_about_partner_withdrawal(message.bot, withdrawal)
    await message.answer(
        "✅ <b>Заявка на вывод создана</b>\n\n"
        f"ID заявки: <code>{withdrawal['id']}</code>\n"
        f"Сумма: <code>{withdrawal['amount_rub']:.2f}</code> ₽\n\n"
        "Заявка отправлена администратору на подтверждение. Баланс будет списан только после одобрения.",
        reply_markup=get_back_keyboard("menu_partner"),
        parse_mode="HTML",
    )
    await state.clear()


@router.callback_query(F.data.startswith("partner_withdraw_approve_"))
async def partner_withdraw_approve(callback: types.CallbackQuery):
    """Подтверждает заявку на вывод администратором."""
    if not config.is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    withdrawal_id = int(callback.data.replace("partner_withdraw_approve_", ""))
    request_data = await get_partner_withdrawal_request(withdrawal_id)
    result = await approve_partner_withdrawal(withdrawal_id)

    if not result:
        await callback.answer("Заявка не найдена", show_alert=True)
        return

    if not result.get("ok"):
        if result.get("reason") == "insufficient_balance":
            await callback.message.edit_text(
                "⚠️ <b>Нельзя подтвердить выплату</b>\n\n"
                f"Заявка: <code>{withdrawal_id}</code>\n"
                f"Нужно: <code>{result['amount_rub']:.2f}</code> ₽\n"
                f"Сейчас на балансе: <code>{result['current_balance_rub']:.2f}</code> ₽\n\n"
                "Баланс пользователя уже изменился, поэтому заявка не была списана.",
                parse_mode="HTML",
            )
        else:
            await callback.message.edit_text(
                "ℹ️ <b>Заявка уже обработана</b>\n\n"
                f"Текущий статус: <code>{result.get('status', 'unknown')}</code>",
                parse_mode="HTML",
            )
        await callback.answer()
        return

    await callback.message.edit_text(
        "✅ <b>Выплата подтверждена</b>\n\n"
        f"Заявка: <code>{withdrawal_id}</code>\n"
        f"Telegram ID: <code>{result['telegram_id']}</code>\n"
        f"Списано: <code>{result['amount_rub']:.2f}</code> ₽\n"
        f"Было на балансе: <code>{result['current_balance_rub']:.2f}</code> ₽\n"
        f"Осталось: <code>{result['new_balance_rub']:.2f}</code> ₽",
        parse_mode="HTML",
    )

    try:
        await callback.bot.send_message(
            result["telegram_id"],
            "✅ <b>Заявка на вывод одобрена</b>\n\n"
            f"Сумма: <code>{result['amount_rub']:.2f}</code> ₽\n"
            "Баланс партнёра списан. Ожидайте фактическую выплату по указанным реквизитам.",
            parse_mode="HTML",
        )
    except Exception:
        logger.exception(
            "Failed to notify user %s about approved withdrawal %s",
            result["telegram_id"],
            withdrawal_id,
        )

    if request_data:
        logger.info(
            "Partner withdrawal %s approved by admin %s for user %s, requisites=%s",
            withdrawal_id,
            callback.from_user.id,
            result["telegram_id"],
            request_data.get("requisites", ""),
        )

    await callback.answer("Выплата подтверждена")


@router.callback_query(F.data.startswith("partner_withdraw_cancel_"))
async def partner_withdraw_cancel(callback: types.CallbackQuery):
    """Отменяет заявку на вывод администратором."""
    if not config.is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    withdrawal_id = int(callback.data.replace("partner_withdraw_cancel_", ""))
    result = await cancel_partner_withdrawal(withdrawal_id)

    if not result:
        await callback.answer("Заявка не найдена", show_alert=True)
        return

    if not result.get("ok"):
        await callback.message.edit_text(
            "ℹ️ <b>Заявка уже обработана</b>\n\n"
            f"Текущий статус: <code>{result.get('status', 'unknown')}</code>",
            parse_mode="HTML",
        )
        await callback.answer()
        return

    await callback.message.edit_text(
        "❌ <b>Выплата отменена</b>\n\n"
        f"Заявка: <code>{withdrawal_id}</code>\n"
        f"Telegram ID: <code>{result['telegram_id']}</code>\n"
        f"Сумма: <code>{result['amount_rub']:.2f}</code> ₽\n\n"
        "Баланс пользователя не изменён.",
        parse_mode="HTML",
    )

    try:
        await callback.bot.send_message(
            result["telegram_id"],
            "❌ <b>Заявка на вывод отменена</b>\n\n"
            f"Сумма: <code>{result['amount_rub']:.2f}</code> ₽\n"
            "Баланс не списан. При необходимости можно создать новую заявку.",
            parse_mode="HTML",
        )
    except Exception:
        logger.exception(
            "Failed to notify user %s about cancelled withdrawal %s",
            result["telegram_id"],
            withdrawal_id,
        )

    await callback.answer("Заявка отменена")


@router.callback_query(F.data == "menu_settings")
async def show_settings(callback: types.CallbackQuery, state: FSMContext):
    """Показывает настройки с выбором модели и кнопкой ИИ"""
    from bot.keyboards import get_settings_keyboard_with_ai

    # Запоминаем, что пользователь в настройках
    _set_user_menu(callback.from_user.id, "settings")

    # Загружаем настройки из БД
    db_settings = await get_user_settings(callback.from_user.id)

    # Сохраняем в состояние
    await state.update_data(
        preferred_model=db_settings["preferred_model"],
        preferred_video_model=db_settings["preferred_video_model"],
        preferred_i2v_model=db_settings["preferred_i2v_model"],
        image_service=db_settings.get("image_service", "nanobanana"),
        referral_purchase_notifications_enabled=db_settings.get(
            "referral_purchase_notifications_enabled", True
        ),
    )

    settings_text = _build_settings_text()

    await callback.message.edit_text(
        settings_text,
        reply_markup=get_settings_keyboard_with_ai(
            db_settings["preferred_model"],
            db_settings["preferred_video_model"],
            db_settings["preferred_i2v_model"],
            db_settings.get("image_service", "nanobanana"),
            db_settings.get("referral_purchase_notifications_enabled", True),
        ),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "menu_motion_control")
async def show_motion_control_menu(callback: types.CallbackQuery):
    """Показывает меню Motion Control"""
    from bot.database import get_user_credits
    from bot.keyboards import get_motion_control_keyboard

    user_credits = await get_user_credits(callback.from_user.id)

    motion_text = _build_motion_control_menu_text(user_credits)

    await callback.message.edit_text(
        motion_text,
        reply_markup=get_motion_control_keyboard(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "menu_support")
async def show_support(callback: types.CallbackQuery):
    """Показывает меню тех. поддержки"""
    from bot.keyboards import get_support_keyboard

    support_text = (
        "🆘 <b>Поддержка</b>\n\n"
        "Можно написать прямо сюда — AI-ассистент поможет с:\n"
        "• генерацией изображений и видео\n"
        "• выбором модели и настроек\n"
        "• оплатой и балансом\n"
        "• любыми непонятными шагами в боте\n\n"
        "<b>Если нужен человек:</b>\n"
        "@only_tany"
    )

    await callback.message.edit_text(
        support_text,
        reply_markup=get_support_keyboard(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "menu_history")
async def show_history(callback: types.CallbackQuery):
    """Показывает историю генераций пользователя"""
    from bot.database import get_user_stats
    from bot.keyboards import get_main_menu_keyboard

    user = await get_or_create_user(callback.from_user.id)
    stats = await get_user_stats(callback.from_user.id)

    history_text = (
        "📋 <b>История</b>\n\n"
        f"• Всего генераций: <code>{stats['generations']}</code>\n"
        f"• Потрачено бананов: <code>{stats['total_spent']}</code>\n"
        f"• Текущий баланс: <code>{user.credits}</code>🍌\n"
        f"• Дата регистрации: <code>{stats['member_since']}</code>\n\n"
        "<i>Подробная история запусков появится здесь чуть позже.</i>"
    )

    try:
        await callback.message.edit_text(
            history_text,
            reply_markup=get_main_menu_keyboard(user.credits, callback.from_user.id),
            parse_mode="HTML",
        )
    except Exception as e:
        # Если сообщение нельзя отредактировать
        if _should_log_edit_warning(e):
            logger.warning(f"Cannot edit message: {e}")
        await callback.message.answer(
            history_text,
            reply_markup=get_main_menu_keyboard(user.credits, callback.from_user.id),
            parse_mode="HTML",
        )
    await callback.answer()


@router.callback_query(F.data == "motion_control_std")
async def start_motion_control_std(callback: types.CallbackQuery, state: FSMContext):
    """Запускает Motion Control Standard"""
    from bot.database import get_user_credits
    from bot.services.preset_manager import preset_manager
    from bot.states import GenerationStates

    user_credits = await get_user_credits(callback.from_user.id)
    cost = preset_manager.get_video_cost("v26_motion_std", 5)

    if user_credits < cost:
        await callback.answer(
            "❌ Недостаточно бананов! Пополни баланс.", show_alert=True
        )
        return

    # Сохраняем тип генерации
    await state.set_state(GenerationStates.waiting_for_motion_character_image)
    await state.update_data(
        generation_type="motion_control",
        video_model="v26_motion_std",
        cost=cost,
        mode="std",
    )

    await callback.message.edit_text(
        _build_motion_control_step_text("🎬 <b>Motion Control Standard</b>", cost),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "motion_control_pro")
async def start_motion_control_pro(callback: types.CallbackQuery, state: FSMContext):
    """Запускает Motion Control Pro"""
    from bot.database import get_user_credits
    from bot.services.preset_manager import preset_manager
    from bot.states import GenerationStates

    user_credits = await get_user_credits(callback.from_user.id)
    cost = preset_manager.get_video_cost("v26_motion_pro", 5)

    if user_credits < cost:
        await callback.answer(
            "❌ Недостаточно бананов! Пополни баланс.", show_alert=True
        )
        return

    # Сохраняем тип генерации
    await state.set_state(GenerationStates.waiting_for_motion_character_image)
    await state.update_data(
        generation_type="motion_control",
        video_model="v26_motion_pro",
        cost=cost,
        mode="pro",
    )

    await callback.message.edit_text(
        _build_motion_control_step_text("💎 <b>Motion Control Pro</b>", cost),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.startswith("settings_model_"))
async def handle_settings_model(callback: types.CallbackQuery, state: FSMContext):
    """Обработка выбора модели изображений в настройках"""
    model_type = callback.data.replace("settings_model_", "")

    # Сохраняем выбор модели в БД
    await save_user_settings(callback.from_user.id, preferred_model=model_type)

    # Сохраняем в состояние
    await state.update_data(preferred_model=model_type)

    from bot.keyboards import get_settings_keyboard_with_ai

    data = await state.get_data()
    current_video_model = data.get("preferred_video_model", "v3_std")
    current_i2v_model = data.get("preferred_i2v_model", "v3_std")
    current_image_service = data.get("image_service", "nanobanana")
    current_ref_notifications = data.get("referral_purchase_notifications_enabled", True)

    await callback.message.edit_text(
        _build_settings_text(),
        reply_markup=get_settings_keyboard_with_ai(
            model_type,
            current_video_model,
            current_i2v_model,
            image_service=current_image_service,
            referral_purchase_notifications_enabled=current_ref_notifications,
        ),
        parse_mode="HTML",
    )
    await callback.answer("Настройки изображений обновлены")


@router.callback_query(F.data.startswith("settings_video_"))
async def handle_settings_video_model(callback: types.CallbackQuery, state: FSMContext):
    """Обработка выбора модели видео в настройках"""
    video_model = callback.data.replace("settings_video_", "")

    # Сохраняем выбор модели видео в БД
    await save_user_settings(callback.from_user.id, preferred_video_model=video_model)

    # Сохраняем в состояние
    await state.update_data(preferred_video_model=video_model)

    from bot.keyboards import get_settings_keyboard_with_ai

    data = await state.get_data()
    current_model = data.get("preferred_model", "flash")
    current_i2v_model = data.get("preferred_i2v_model", "v3_std")
    current_image_service = data.get("image_service", "nanobanana")
    current_ref_notifications = data.get("referral_purchase_notifications_enabled", True)

    await callback.message.edit_text(
        _build_settings_text(),
        reply_markup=get_settings_keyboard_with_ai(
            current_model,
            video_model,
            current_i2v_model,
            image_service=current_image_service,
            referral_purchase_notifications_enabled=current_ref_notifications,
        ),
        parse_mode="HTML",
    )
    await callback.answer("Настройки видео обновлены")


@router.callback_query(F.data.startswith("settings_i2v_"))
async def handle_settings_i2v_model(callback: types.CallbackQuery, state: FSMContext):
    """Обработка выбора модели для фото-в-видео в настройках"""
    i2v_model = callback.data.replace("settings_i2v_", "")

    # Сохраняем выбор модели i2v в БД
    await save_user_settings(callback.from_user.id, preferred_i2v_model=i2v_model)

    # Сохраняем в состояние
    await state.update_data(preferred_i2v_model=i2v_model)

    from bot.keyboards import get_settings_keyboard_with_ai

    data = await state.get_data()
    current_model = data.get("preferred_model", "flash")
    current_video_model = data.get("preferred_video_model", "v3_std")
    current_image_service = data.get("image_service", "nanobanana")
    current_ref_notifications = data.get("referral_purchase_notifications_enabled", True)

    await callback.message.edit_text(
        _build_settings_text(),
        reply_markup=get_settings_keyboard_with_ai(
            current_model,
            current_video_model,
            i2v_model,
            image_service=current_image_service,
            referral_purchase_notifications_enabled=current_ref_notifications,
        ),
        parse_mode="HTML",
    )
    await callback.answer("Настройки фото -> видео обновлены")


@router.callback_query(F.data.startswith("settings_service_"))
async def handle_settings_service(callback: types.CallbackQuery, state: FSMContext):
    """Обработка выбора сервиса/модели для генерации изображений."""
    service = callback.data.replace("settings_service_", "")

    # Сохраняем выбор сервиса в БД
    await save_user_settings(callback.from_user.id, image_service=service)

    # Сохраняем в состояние
    await state.update_data(image_service=service)

    from bot.keyboards import get_settings_keyboard_with_ai

    data = await state.get_data()
    current_model = data.get("preferred_model", "flash")
    current_video_model = data.get("preferred_video_model", "v3_std")
    current_i2v_model = data.get("preferred_i2v_model", "v3_std")
    current_ref_notifications = data.get("referral_purchase_notifications_enabled", True)

    await callback.message.edit_text(
        _build_settings_text(),
        reply_markup=get_settings_keyboard_with_ai(
            current_model,
            current_video_model,
            current_i2v_model,
            image_service=service,
            referral_purchase_notifications_enabled=current_ref_notifications,
        ),
        parse_mode="HTML",
    )
    await callback.answer("Сервис изображений обновлён")


@router.callback_query(F.data == "settings_ref_purchase_notify_toggle")
async def handle_settings_ref_purchase_notify_toggle(
    callback: types.CallbackQuery, state: FSMContext
):
    """Включает или выключает уведомления о покупках рефералов."""
    db_settings = await get_user_settings(callback.from_user.id)
    new_value = not db_settings.get("referral_purchase_notifications_enabled", True)

    await save_user_settings(
        callback.from_user.id,
        referral_purchase_notifications_enabled=new_value,
    )

    refreshed_settings = {
        **db_settings,
        "referral_purchase_notifications_enabled": new_value,
    }
    await state.update_data(**refreshed_settings)

    from bot.keyboards import get_settings_keyboard_with_ai

    await callback.message.edit_text(
        _build_settings_text(),
        reply_markup=get_settings_keyboard_with_ai(
            refreshed_settings.get("preferred_model", "flash"),
            refreshed_settings.get("preferred_video_model", "v3_std"),
            refreshed_settings.get("preferred_i2v_model", "v3_std"),
            image_service=refreshed_settings.get("image_service", "nanobanana"),
            referral_purchase_notifications_enabled=new_value,
        ),
        parse_mode="HTML",
    )
    await callback.answer(
        "Уведомления о покупках включены"
        if new_value
        else "Уведомления о покупках выключены"
    )


@router.callback_query(F.data.startswith("back_cat_"))
async def back_to_category(callback: types.CallbackQuery, state: FSMContext):
    """Возврат к категории пресетов"""
    category = callback.data.replace("back_cat_", "")

    # Вызываем show_category напрямую с callback
    # show_category уже ожидает callback и bot
    await callback.message.edit_text(
        f"Загрузка категории {category}...", reply_markup=None
    )

    # Просто редактируем сообщение категории
    from bot.services.preset_manager import preset_manager

    presets = preset_manager.get_category_presets(category)
    categories = preset_manager.get_categories()

    if not presets:
        await callback.answer("Категория пуста")
        return

    user_credits = 0  # Default value
    from bot.database import get_user_credits

    try:
        user_credits = await get_user_credits(callback.from_user.id)
    except Exception:
        pass

    from bot.keyboards import get_category_keyboard

    await callback.message.edit_text(
        f"📂 <b>{categories[category]['name']}</b>\n"
        f"📝 {categories[category].get('description', '')}"
        f"🍌 Ваш баланс: <code>{user_credits}</code> бананов"
        f"Выберите пресет:",
        reply_markup=get_category_keyboard(category, presets, user_credits),
        parse_mode="HTML",
    )


# =============================================================================
# ИИ-ассистент: обработка сообщений без FSM
# Позволяет отправлять вопросы ИИ напрямую из главного меню или настройках
# =============================================================================


@router.message(StateFilter(None), F.text)
async def handle_message_in_menu(message: types.Message, state: FSMContext):
    """Обработка текстовых сообщений в главном меню или настройках - перенаправление к ИИ"""
    user_id = message.from_user.id
    last_menu = _get_user_menu(user_id)

    # Проверяем, находится ли пользователь в главном меню или настройках
    if last_menu not in ("main_menu", "settings"):
        # Если пользователь не в главном меню или настройках, не обрабатываем
        return

    # Устанавливаем состояние ожидания сообщения
    await state.set_state(AIAssistantStates.waiting_for_message)
    await state.update_data(ai_mode=last_menu)

    await _answer_ai_assistant_message(message, ai_mode=last_menu)


@router.message(
    StateFilter(None),
    F.voice
    | F.audio
    | (F.document & F.document.mime_type.in_(AI_ASSISTANT_AUDIO_MIME_TYPES)),
)
async def handle_audio_in_menu(message: types.Message, state: FSMContext):
    """Перенаправление голосовых/аудио из главного меню или настроек к ИИ."""
    user_id = message.from_user.id
    last_menu = _get_user_menu(user_id)

    if last_menu not in ("main_menu", "settings"):
        return

    await state.set_state(AIAssistantStates.waiting_for_message)
    await state.update_data(ai_mode=last_menu)

    await _answer_ai_assistant_message(message, ai_mode=last_menu)


# =============================================================================
# ВАЖНО: НЕ ДОБАВЛЯЙТЕ СЮДА ОБРАБОТЧИКИ СООБЩЕНИЙ БЕЗ FSM STATE FILTER!
# Это перехватит сообщения до FSM-хэндлеров в generation_router
# =============================================================================

# Для диагностики оставляем только callback_query обработчики
# Все message хэндлеры должны быть в generation_router с явными StateFilter


@router.callback_query(F.data.startswith("ignore_"))
@router.callback_query(F.data == "ignore")
async def handle_ignore_callback(callback: types.CallbackQuery):
    """Обработчик для неинтерактивных кнопок-заголовков и разделителей"""
    await callback.answer()  # Просто закрываем уведомление о нажатии


# =============================================================================
# ИИ-ассистент (Дипсик)
# =============================================================================


@router.callback_query(F.data == "menu_ai_assistant")
async def open_ai_assistant_main(callback: types.CallbackQuery, state: FSMContext):
    """Открытие ИИ-ассистента из главного меню"""
    await state.set_state(AIAssistantStates.waiting_for_message)
    await state.update_data(ai_mode="main_menu")

    user = await get_or_create_user(callback.from_user.id)

    # Формируем контекст для ИИ
    context = {
        "user_credits": user.credits,
        "menu_location": "главное меню",
        "available_models": "Banana Pro, Banana 2, Seedream 4.5, Grok Imagine i2i, Kling 3, Grok Imagine, Veo 3.1, Motion Control",
    }

    # Приветственное сообщение от ИИ
    admin_hint = ""
    if config.is_admin(callback.from_user.id):
        admin_hint = (
            "\n\n<b>Для админа:</b>\n"
            "• напишите <code>статистика</code>, <code>финансы</code>, "
            "<code>пользователь 123456789</code>\n"
            "• или нажмите «Админ-функции» ниже"
        )

    welcome_ai = f"""🍌 <b>AI-ассистент</b>

Я помогу с моделями, промптами, настройками и сценариями генерации.

<b>Например, можно спросить:</b>
• какая модель лучше для фотореализма
• что выбрать для видео из фото
• как использовать референсы
• как собрать промпт под fashion / anime / product
• чем отличается Veo от Kling
• как работает Motion Control

<i>Просто напишите вопрос — отвечу по делу и подскажу следующий шаг в боте.</i>{admin_hint}"""

    await callback.message.edit_text(
        welcome_ai,
        reply_markup=get_ai_assistant_keyboard(
            telegram_id=callback.from_user.id,
        ),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "menu_ai_settings")
async def open_ai_assistant_settings(callback: types.CallbackQuery, state: FSMContext):
    """Открытие ИИ-ассистента из меню настройки"""
    await state.set_state(AIAssistantStates.waiting_for_message)
    await state.update_data(ai_mode="settings")

    # Загружаем настройки пользователя
    db_settings = await get_user_settings(callback.from_user.id)

    # Формируем контекст для ИИ
    context = {
        "menu_location": "меню настройки",
        "preferred_model": db_settings["preferred_model"],
        "preferred_video_model": db_settings["preferred_video_model"],
        "image_service": db_settings.get("image_service", "nanobanana"),
        "available_models": "Banana Pro, Banana 2, Seedream 4.5, Grok Imagine i2i, Kling 3, Grok Imagine, Veo 3.1",
    }

    welcome_ai = """🍌 <b>AI-ассистент по настройкам</b>

Сейчас я могу помочь выбрать подходящую модель и объяснить опции в меню.

<b>Чем могу помочь:</b>
• подобрать модель под портрет, product, anime или edit
• подсказать формат под TikTok, Reels, Shorts или YouTube
• объяснить разницу между Kling, Grok Imagine и Veo
• рассказать, когда использовать референсы и Motion Control

<i>Напишите вопрос в свободной форме — например: «что лучше для рекламного ролика?»</i>"""

    await callback.message.edit_text(
        welcome_ai,
        reply_markup=get_ai_assistant_keyboard(
            telegram_id=callback.from_user.id,
            back_callback="menu_settings",
            back_text="🔙 К настройкам",
        ),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "ai_admin_help")
async def open_ai_admin_assistant_help(callback: types.CallbackQuery, state: FSMContext):
    """Показывает быстрые админ-функции внутри AI-ассистента."""
    if not config.is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await state.set_state(AIAssistantStates.waiting_for_message)
    await state.update_data(ai_mode="main_menu")
    await callback.message.edit_text(
        _format_ai_admin_help(),
        reply_markup=_ai_admin_keyboard(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(GenerationStates.waiting_for_motion_character_image, F.photo)
async def handle_motion_character_upload(message: types.Message, state: FSMContext):
    """Загрузка фото персонажа для motion control"""
    import os
    import uuid

    from bot.config import config

    data = await state.get_data()
    photo = message.photo[-1]
    file = await message.bot.get_file(photo.file_id)
    image_bytes = await message.bot.download_file(file.file_path)
    image_data = image_bytes.read()

    fname = f"{uuid.uuid4().hex}.jpg"
    from bot.services.media_storage import persist_upload_bytes

    v_image_url = await asyncio.to_thread(
        persist_upload_bytes,
        fname,
        image_data,
        content_type="image/jpeg",
        cache_control="private, max-age=0",
    )

    await state.update_data(v_image_url=v_image_url)
    await message.answer(
        "✅ <b>Фото персонажа загружено!</b>"
        "📹 <b>Шаг 2:</b> Загрузите видео с движением\n"
        "(3-10 секунд, четкое движение)",
        parse_mode="HTML",
    )
    await state.set_state(GenerationStates.waiting_for_motion_video)


@router.message(GenerationStates.waiting_for_motion_video, F.video)
async def handle_motion_video_upload(message: types.Message, state: FSMContext):
    """Загрузка видео движения для motion control"""
    import os
    import uuid

    from bot.config import config
    from bot.database import (
        add_credits,
        add_generation_task,
        deduct_credits,
        get_or_create_user,
    )
    from bot.services.kling_service import kling_service

    data = await state.get_data()
    v_image_url = data.get("v_image_url")
    if not v_image_url:
        await message.answer("❌ Сначала загрузите фото персонажа!", parse_mode="HTML")
        return

    video = message.video
    file = await message.bot.get_file(video.file_id)
    video_bytes = await message.bot.download_file(file.file_path)
    video_data = video_bytes.read()

    fname = f"{uuid.uuid4().hex}.mp4"
    from bot.services.media_storage import persist_upload_bytes

    v_video_url = await asyncio.to_thread(
        persist_upload_bytes,
        fname,
        video_data,
        content_type="video/mp4",
        cache_control="private, max-age=0",
    )

    telegram_id = message.from_user.id
    user = await get_or_create_user(telegram_id)
    video_model = data.get("video_model")
    mode = data.get("mode", "std")

    raw_duration = getattr(video, "duration", 0) or 0
    actual_duration = max(1, min(30, raw_duration)) if raw_duration > 0 else 5
    from bot.services.preset_manager import preset_manager as _pm

    quality = mode if mode in {"720p", "1080p", "4k"} else None
    cost = _pm.get_video_cost_with_quality(video_model, actual_duration, quality)

    if not await deduct_credits(telegram_id, cost):
        await message.answer("❌ Недостаточно бананов. Пополните баланс и попробуйте снова.")
        return

    local_task_id = f"motion_{uuid.uuid4().hex[:12]}"
    await add_generation_task(
        user_id=user.id,
        telegram_id=telegram_id,
        task_id=local_task_id,
        type="motion_control",
        preset_id="motion_control",
        model=video_model,
        prompt="motion control",
        cost=cost,
    )

    task_result = await kling_service.generate_motion_control(
        image_url=v_image_url,
        video_urls=[v_video_url],
        mode=mode,
        webhook_url=config.kie_notification_url,
    )

    if task_result and "task_id" in task_result:
        api_task_id = task_result["task_id"]
        async with db_backend.connect(DATABASE_PATH) as db:
            db.row_factory = db_backend.Row
            cursor = await db.execute(
                "SELECT request_data FROM generation_tasks WHERE task_id = ? AND user_id = ?",
                (local_task_id, user.id),
            )
            row = await cursor.fetchone()
            request_data = {}
            if row and row["request_data"]:
                try:
                    request_data = json.loads(row["request_data"])
                except Exception:
                    request_data = {}
            request_data = _merge_task_id_aliases(request_data, local_task_id, api_task_id)
            from bot.partner_policy import generation_partner_snapshot

            request_data = generation_partner_snapshot(request_data, accepted=True, previous=request_data)
            await db.execute(
                "UPDATE generation_tasks SET task_id = ?, request_data = ? WHERE task_id = ? AND user_id = ?",
                (api_task_id, json.dumps(request_data, ensure_ascii=False), local_task_id, user.id),
            )
            await db.commit()
        from bot.partner_policy import mark_generation_accepted

        await mark_generation_accepted(api_task_id)

        await message.answer(
            f"🚀 <b>Motion Control запущен!</b>"
            f"💰 <code>{cost}</code>🍌\n"
            f"🤖 <code>{mode.upper()}</code>\n"
            f"🆔 <code>{api_task_id}</code>"
            f"Ожидайте результат (1-5 мин)...",
            parse_mode="HTML",
        )
        await state.clear()
    else:
        await add_credits(telegram_id, cost)
        await message.answer("❌ Ошибка запуска. Бананы возвращены.", parse_mode="HTML")
        await state.clear()


@router.message(GenerationStates.waiting_for_motion_character_image)
async def invalid_motion_character_upload(message: types.Message, state: FSMContext):
    """Невалидный ввод при загрузке фото персонажа"""
    await message.answer(
        "⚠️ <b>Пожалуйста, отправьте фото персонажа</b>", parse_mode="HTML"
    )


@router.message(GenerationStates.waiting_for_motion_video)
async def invalid_motion_video_upload(message: types.Message, state: FSMContext):
    """Невалидный ввод при загрузке видео движения"""
    await message.answer(
        "⚠️ <b>Пожалуйста, отправьте видео (3-10 сек)</b>", parse_mode="HTML"
    )


@router.message(StateFilter(AIAssistantStates.waiting_for_message))
async def handle_ai_assistant_message(message: types.Message, state: FSMContext):
    """Обработка сообщения пользователя ИИ-ассистентом"""
    # Получаем текущий режим
    data = await state.get_data()
    ai_mode = data.get("ai_mode", "main_menu")

    await _answer_ai_assistant_message(message, ai_mode=ai_mode)
