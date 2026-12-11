"""Telegram photo sharing and repeat confirmation helpers."""

from redis.exceptions import RedisError

from bot.services.redis_service import redis_service
from bot.services.telegram_photo_repeat_links import TOKEN_RE

# Only public handlers with a clean image creation screen. Never re-enable a hidden model.
_REPEAT_MODELS = frozenset({"nanobanana", "banana_pro", "banana_2", "banana_2_classic", "nano-banana-2-lite"})
_ALIASES = {"nano_banana": "nanobanana", "nano_banana_pro": "banana_pro", "nano_banana_2": "banana_2", "nano_banana_2_lite": "nano-banana-2-lite"}


def photo_inline_webhook_updates(current, wanted: list[str]) -> list[str]:
    """An existing empty Telegram allowlist is the broad default, not an empty set."""
    if current.url and not current.allowed_updates:
        return []
    return sorted(set(wanted).union(current.allowed_updates or ()))


def photo_share_available(bot) -> bool:
    # Publishing a native photo post does not require inline mode.
    return isinstance(getattr(bot, "id", None), int)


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


async def claim_photo_repeat_launch(session_id: str) -> bool:
    """One explicit chargeable launch per screen, even for concurrent callbacks."""
    return await claim_photo_share_action("repeat-launch", session_id)


async def claim_photo_share_action(action: str, session_id: str) -> bool:
    if not TOKEN_RE.fullmatch(session_id):
        return False
    client = await redis_service.get_client()
    if client is None:
        return False
    try:
        return bool(await client.set(
            redis_service.build_key(f"telegram-photo-share-action:{action}:{session_id}"),
            "claimed", nx=True, ex=3600,
        ))
    except (OSError, TimeoutError, RedisError):
        return False
