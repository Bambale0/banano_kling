"""Runtime-admin-controlled independent Nano Banana 3 product rates."""
from __future__ import annotations

import math

from bot.services.preset_manager import preset_manager

MODEL = "banana_3"
QUALITY_PRICE_KEYS = {"1K": "banana_3_1k", "2K": "banana_3_2k", "4K": "banana_3_4k"}
_HIDDEN_FROM_UI = frozenset({MODEL})


def quality_prices() -> dict[str, float]:
    config = preset_manager.get_price_config()
    rows = config.get("costs_reference", {}).get("image_models", {})
    result = {}
    for quality, key in QUALITY_PRICE_KEYS.items():
        value = rows.get(key)
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError("Не настроена стоимость Nano Banana 3")
        result[quality] = float(value)
    return result


def provider_configured() -> bool:
    from bot.services.neironych_nano_banana_provider import nano_banana_3_provider

    return nano_banana_3_provider.configured


def public_enabled() -> bool:
    try:
        config = preset_manager.get_price_config()
        return (
            config.get("nano_banana_3", {}).get("enabled") is True
            and bool(quality_prices())
            and provider_configured()
        )
    except (AttributeError, TypeError, ValueError):
        return False


def image_ui_enabled() -> bool:
    """Keep the persisted execution setting independent of UI exposure."""
    return MODEL not in _HIDDEN_FROM_UI and public_enabled()


def model_hidden_in_ui(model: str | None) -> bool:
    return model in {MODEL, "nano-banana-3"} and not image_ui_enabled()


def image_metadata() -> dict:
    from bot.services.neironych_nano_banana_provider import NeironychNanoBanana3Service

    rates = quality_prices()
    return {
        "id": MODEL,
        "label": "Nano Banana 3",
        "description": "Создавайте фотографии с нуля и редактируйте свои снимки",
        "cost": rates["2K"],
        "ratios": list(NeironychNanoBanana3Service.ratios("nano-banana-3")),
        "requires_reference": False,
        "max_references": NeironychNanoBanana3Service.MAX_REFERENCES,
        "qualities": list(QUALITY_PRICE_KEYS),
        "quality_costs": rates,
    }
