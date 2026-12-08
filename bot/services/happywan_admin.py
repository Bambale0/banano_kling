"""Atomic HappyWan rate-cell and availability editing for trusted admin handlers."""
from __future__ import annotations

import json

from bot.services.happywan_billing import _rate
from bot.services.happywan_settings import (
    MODEL_KEYS,
    read_model_config,
    validate_model_config,
)


def admin_rate_rows(key, model):
    if key not in MODEL_KEYS:
        raise ValueError("Unknown HappyWan model")
    rates = model.get("billing_rates", {})
    fields = ("input", "output") if key == "happywan_prime" else ("output",)
    return [
        (field[0] + quality, quality, field,
         quality + (" · вход" if field == "input" else " · выход" if key == "happywan_prime" else " · видео"),
         float(_rate(rates[quality][field])) if field in rates.get(quality, {}) else None)
        for quality in ("480P", "720P", "1080P") for field in fields
    ]


async def update_model_config(manager, key, *, field=None, value=None, expected_old=None, enabled=None):
    """Serialize with the existing admin API; preserve unrelated prices and rollback on failure."""
    from bot import internal_admin_tariffs as tariffs

    if key not in MODEL_KEYS:
        raise ValueError("Unknown HappyWan model")
    async with tariffs._publish_lock():
        path = manager.price_path
        old_bytes = path.read_bytes()
        config = json.loads(old_bytes)
        model = read_model_config(config, key)
        old_value = model["public_enabled"]
        if field is not None:
            row = next((row for row in admin_rate_rows(key, model) if row[0] == field), None)
            if row is None:
                raise ValueError("Unknown HappyWan rate")
            _, quality, direction, _, old_value = row
            if old_value != expected_old:
                raise ValueError("HappyWan price changed: reopen editor")
            model["billing_rates"].setdefault(quality, {})[direction] = str(_rate(value))
        elif type(enabled) is bool:
            model["public_enabled"] = enabled
        else:
            raise ValueError("Missing HappyWan action")
        model = validate_model_config(key, model)
        config.setdefault("costs_reference", {}).setdefault("video_models", {})[key] = model
        new_bytes = json.dumps(config, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
        try:
            tariffs._atomic_write(path, new_bytes)
            if not manager.reload():
                raise RuntimeError("HappyWan price reload failed")
            if read_model_config(manager.get_price_config(), key) != model:
                raise RuntimeError("HappyWan configuration read-back mismatch")
        except Exception:
            tariffs._atomic_write(path, old_bytes)
            manager.reload()
            raise
        return old_value
