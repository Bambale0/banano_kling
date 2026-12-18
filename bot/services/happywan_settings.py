"""HappyWan retail configuration in the existing versioned tariff publisher."""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy

from bot.services.happywan_billing import _rate, build_quote
from bot.services.happywan_contract import (
    DEFAULT_SCENARIO,
    OUTPUT_FORMATS,
    RATIOS,
    RESOLUTION_OPTIONS,
    RESOLUTIONS,
    valid_duration,
)
from bot.services.wan3_models import HAPPYWAN_MODELS

MODEL_KEYS = {key: spec.provider_model for key, spec in HAPPYWAN_MODELS.items()}
DEFAULTS = {
    "scenario": DEFAULT_SCENARIO,
    "resolution": "720P",
    "duration": 5,
    "aspect_ratio": "adaptive",
    "audio": True,
    "output_format": "mp4",
    "return_last_frame": False,
}


def validate_model_config(key, model_config):
    if key not in MODEL_KEYS or not isinstance(model_config, dict):
        raise ValueError("Invalid HappyWan tariff configuration")
    if set(model_config) - {"public_enabled", "billing_rates", "defaults"}:
        raise ValueError("Unknown HappyWan tariff configuration field")
    enabled = model_config.get("public_enabled", False)
    if type(enabled) is not bool:
        raise ValueError("HappyWan public_enabled must be boolean")
    rates = model_config.get("billing_rates", {})
    if not isinstance(rates, dict) or set(rates) - RESOLUTIONS:
        raise ValueError("Invalid HappyWan resolution tariffs")
    fields = {"output", "input"} if key == "happywan_prime" else {"output"}
    normalized = {}
    for resolution, row in rates.items():
        if not isinstance(row, dict) or set(row) - fields:
            raise ValueError("Invalid HappyWan tariff row")
        if enabled and set(row) != fields:
            raise ValueError("HappyWan requires complete input/output rates")
        normalized[resolution] = {field: str(_rate(value)) for field, value in row.items()}
    if enabled and set(normalized) != RESOLUTIONS:
        raise ValueError("HappyWan requires all three resolution tariffs")
    overrides = model_config.get("defaults", {})
    if not isinstance(overrides, dict) or set(overrides) - set(DEFAULTS):
        raise ValueError("Invalid HappyWan defaults")
    defaults = {**DEFAULTS, **overrides}
    if defaults["scenario"] != DEFAULT_SCENARIO:
        raise ValueError("HappyWan opens in reference mode")
    duration = defaults["duration"]
    if not valid_duration(duration):
        raise ValueError("Invalid HappyWan default duration")
    if defaults["resolution"] not in RESOLUTIONS or defaults["aspect_ratio"] not in RATIOS:
        raise ValueError("Invalid HappyWan default resolution or ratio")
    if defaults["output_format"] not in OUTPUT_FORMATS or any(
        type(defaults[field]) is not bool for field in ("audio", "return_last_frame")
    ):
        raise ValueError("Invalid HappyWan default output flags")
    return {"public_enabled": enabled, "billing_rates": normalized, "defaults": defaults}


def read_model_config(price_config, key):
    models = price_config.get("costs_reference", {}).get("video_models", {})
    return validate_model_config(key, models.get(key, {}))


def is_public_enabled(price_config, key):
    try:
        return read_model_config(price_config, key)["public_enabled"]
    except (ValueError, TypeError, AttributeError):
        return False


def creator_rate_cells(key):
    if key not in MODEL_KEYS:
        raise ValueError("Unknown HappyWan creator model")
    directions = ("input", "output") if key == "happywan_prime" else ("output",)
    return tuple((quality, direction) for quality in RESOLUTION_OPTIONS for direction in directions)


def validate_creator_rates(raw):
    """Optional independent overrides; absent cells keep ordinary tariffs."""
    if not isinstance(raw, dict) or set(raw) - set(MODEL_KEYS):
        raise ValueError("Invalid HappyWan creator models")
    normalized = {}
    for key, rates in raw.items():
        validated = validate_model_config(key, {"billing_rates": rates})
        normalized[key] = validated["billing_rates"]
    return normalized


def quote_from_config(price_config, *, key, resolution, duration, video_durations, tariff="standard"):
    config = read_model_config(price_config, key)
    model = MODEL_KEYS[key]
    rates = deepcopy(config["billing_rates"])
    revision_payload = {"model": model, "rates": rates}
    creator = price_config.get("creator_tariff", {})
    # The lifecycle resolves tariff from authenticated server membership and
    # rechecks it inside the locked reservation transaction.
    if tariff == "creator" and isinstance(creator, dict) and creator.get("enabled") is True:
        try:
            overrides = validate_creator_rates(creator.get("happywan_rates", {})).get(key, {})
        except (TypeError, ValueError):
            overrides = {}
        for quality, cells in overrides.items():
            # Never use a creator override to make an unpriced public model available.
            if quality in rates:
                rates[quality].update({direction: rate for direction, rate in cells.items() if direction in rates[quality]})
        if overrides.get(resolution):
            revision_payload["profile"] = "creator"
    revision = hashlib.sha256(json.dumps(
        revision_payload, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()
    return build_quote(model=model, resolution=resolution, duration=duration,
                       video_durations=video_durations, rates={model: rates}, revision=revision)
