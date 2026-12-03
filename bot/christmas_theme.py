"""Non-critical, administrator-managed seasonal Mini App visuals."""
import asyncio
import logging

from bot.config import config
from bot.database import get_bot_setting, set_bot_setting

logger = logging.getLogger(__name__)
SETTING_KEY = "miniapp_christmas_theme"


def is_admin(actor_id: int) -> bool:
    return config.is_admin(actor_id)


async def read_christmas_theme_enabled() -> bool:
    """Read the persistent setting; errors remain visible to the admin."""
    return await get_bot_setting(SETTING_KEY, "0") == "1"


async def is_christmas_theme_enabled() -> bool:
    """Optional decoration must never make authenticated bootstrap fail."""
    try:
        return await asyncio.wait_for(read_christmas_theme_enabled(), timeout=0.75)
    except Exception as exc:  # noqa: BLE001 - optional visual settings must fail closed
        logger.warning("Christmas theme unavailable; using normal UI: %s", type(exc).__name__)
        return False


async def set_christmas_theme_enabled(actor_id: int, enabled: bool) -> bool:
    if not is_admin(actor_id):
        raise PermissionError("Seasonal theme changes require administrator access")
    if type(enabled) is not bool:
        raise ValueError("Expected a boolean seasonal theme state")
    updated = await set_bot_setting(
        SETTING_KEY, enabled, updated_by_telegram_id=actor_id,
    )
    if updated:
        logger.info("Christmas theme saved: actor=%s enabled=%s", actor_id, enabled)
    return updated
