"""Server-owned Astro rollout and free-report admission policy."""
from __future__ import annotations

import os

from bot.config import config


def astro_public_enabled() -> bool:
    return os.getenv("ASTRO_PUBLIC_ENABLED", "0") == "1"


def astro_actor_allowed(actor_id: int, *, is_admin=None) -> bool:
    if type(actor_id) is not int or actor_id <= 0:
        return False
    return astro_public_enabled() or (is_admin or config.is_admin)(actor_id)


def astro_public_limits() -> tuple[int, int, int]:
    """Rolling 24h per-account/global budgets and global pending capacity."""
    limits = (
        int(os.getenv("ASTRO_PUBLIC_REPORTS_PER_USER_24H", "2")),
        int(os.getenv("ASTRO_PUBLIC_REPORTS_GLOBAL_24H", "30")),
        int(os.getenv("ASTRO_PUBLIC_MAX_ACTIVE_REPORTS", "20")),
    )
    if not (1 <= limits[0] <= limits[1] <= 10000 and 1 <= limits[2] <= 1000):
        raise ValueError("Invalid Astro public admission configuration")
    return limits
