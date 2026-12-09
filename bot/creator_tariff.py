"""Server-owned Seedance price profiles and immutable per-launch quotes.

Membership grants pricing only. Missing/disabled/invalid configuration uses
ordinary rates; no creator economics are supplied by code or by a client.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable
from copy import deepcopy
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from bot.config import config
from bot.model_capabilities import get_video_capability
from bot.services.happywan_settings import validate_creator_rates
from bot.services.preset_manager import preset_manager
from bot.video_reference_policy import (
    apply_video_reference_cost,
    measure_video_reference_seconds,
    normalize_reference_urls,
)

LEGACY_CREATOR_MODELS = ('seedance_2', 'seedance_2_5')
CREATOR_MODELS = (*LEGACY_CREATOR_MODELS, 'wan_3', 'wan_3_prime')
CREATOR_IMAGE_QUALITIES = {
    "nano-banana-pro": ("1K", "2K", "4K"),
    "banana_2": ("1K", "2K", "4K"),
    "banana_3": ("1K", "2K", "4K"),
    "seedream_5_pro": ("basic", "high"),
    "seedream_55": ("1K", "1.5K", "2K"),
}
CREATOR_IMAGE_ALIASES = {
    "banana_pro": "nano-banana-pro",
    "nano_banana_pro": "nano-banana-pro",
    "nano-banana-pro": "nano-banana-pro",
    "banana_2": "banana_2",
    "banana_3": "banana_3",
    "nano-banana-3": "banana_3",
    "banana_2_classic": "banana_2",
    "nano_banana_2": "banana_2",
    "nano-banana-2": "banana_2",
    "nanobanana": "nano-banana-pro",
    "seedream_5_pro": "seedream_5_pro",
    "seedream_55": "seedream_55",
    "seedream_55_layers": "seedream_55",
}
GENJUTSU_QUALITIES = {key: tuple(value['resolutions']) for key, value in json.loads(
    Path(__file__).with_name('genjutsu').joinpath('catalog.json').read_text()
).items()}
STRICT_QUALITY_PRICED_VIDEO_MODELS = {'wan_3_prime', 'wan_3'}


def _required_qualities(raw: dict[str, Any] | None = None) -> dict[str, list[str]]:
    ordinary = preset_manager.get_price_config().get('costs_reference', {}).get('video_models', {})
    models = (raw or {}).get('video_models', {})
    if not isinstance(models, dict):
        models = {}
    result = {}
    for model in CREATOR_MODELS:
        capability = get_video_capability(model)
        keys = {str(key).strip().lower() for key in (capability.resolutions or ('720p',))} if capability else {'720p'}
        for entry in (ordinary.get(model, {}), models.get(model, {})):
            rates = entry.get('quality_costs', {}) if isinstance(entry, dict) else {}
            if isinstance(rates, dict):
                keys.update(str(key).strip().lower() for key in rates)
        result[model] = sorted(keys, key=lambda q: (len(q), q))
    return result


def _parse_config(raw: Any) -> tuple[dict[str, Any], list[str], list[str]]:
    if not isinstance(raw, dict):
        return {'enabled': False, 'video_models': {}}, ['Тариф не настроен'], []
    enabled = raw.get('enabled', False)
    invalid = []
    if not isinstance(enabled, bool):
        invalid.append('enabled должен быть логическим значением')
        enabled = False
    models = raw.get('video_models', {})
    if not isinstance(models, dict):
        invalid.append('video_models должен быть объектом')
        models = {}
    if set(models) - set(CREATOR_MODELS):
        invalid.append('Неизвестная модель креаторского тарифа')
    normalized = {'enabled': enabled, 'video_models': {}}
    missing = []
    for model, qualities in _required_qualities(raw).items():
        entry = models.get(model, {})
        if not isinstance(entry, dict):
            invalid.append(f'{model}: настройки должны быть объектом')
            entry = {}
        rates = entry.get('quality_costs', {})
        if not isinstance(rates, dict):
            invalid.append(f'{model}: quality_costs должен быть объектом')
            rates = {}
        normalized_rates = {}
        for quality, rate in rates.items():
            key = str(quality).strip().lower()
            if not key or len(key) > 20 or not key.replace('_', '').isalnum():
                invalid.append(f'{model}: неверное качество')
                continue
            try:
                numeric_rate = float(rate)
            except (TypeError, ValueError, OverflowError):
                numeric_rate = float("nan")
            if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not math.isfinite(numeric_rate) or numeric_rate <= 0:
                invalid.append(f'{model}/{key}: нужна конечная положительная цена')
                continue
            capability = get_video_capability(model)
            minimum = min(d for d in capability.durations if d > 0) if capability else 4
            maximum = max(d for d in capability.durations if d > 0) if capability else 30
            ordinary = preset_manager.get_price_config().get('costs_reference', {}).get('video_models', {}).get(model, {})
            maximum = max(maximum, int(ordinary.get('duration_max', 30) or 30))
            # Existing half-credit rounding multiplies by 2, then references
            # multiply the total by 2. Reject overflow for every allowed length.
            if not math.isfinite(numeric_rate * maximum * 4):
                invalid.append(f'{model}/{key}: цена слишком велика для расчёта')
                continue
            total = numeric_rate * minimum
            if preset_manager._format_cost(total) <= 0:
                invalid.append(f'{model}/{key}: цена после округления должна быть больше нуля')
                continue
            normalized_rates[key] = numeric_rate
        if model in models:
            normalized['video_models'][model] = {'quality_costs': normalized_rates}
        for quality in qualities:
            if model in LEGACY_CREATOR_MODELS and quality not in normalized_rates:
                missing.append(f'{model}/{quality}: цена не задана')

    if "image_models" in raw:
        image_models = raw["image_models"]
        clean_image_models: dict[str, dict[str, dict[str, float]]] = {}
        if not isinstance(image_models, dict):
            invalid.append("image_models должен быть объектом")
        else:
            unknown_models = sorted(set(image_models) - set(CREATOR_IMAGE_QUALITIES))
            if unknown_models:
                invalid.append("Неизвестная модель изображения креаторского тарифа")
            for model, allowed_qualities in CREATOR_IMAGE_QUALITIES.items():
                if model not in image_models:
                    continue
                entry = image_models[model]
                if not isinstance(entry, dict):
                    invalid.append(f"{model}: настройки должны быть объектом")
                    continue
                rates = entry.get("quality_costs", {})
                if not isinstance(rates, dict):
                    invalid.append(f"{model}: quality_costs должен быть объектом")
                    continue
                if set(rates) - set(allowed_qualities):
                    invalid.append(f"{model}: неизвестное качество изображения")
                normalized_rates: dict[str, float] = {}
                for quality in allowed_qualities:
                    if quality not in rates:
                        continue
                    rate = rates[quality]
                    try:
                        numeric_rate = float(rate)
                    except (TypeError, ValueError, OverflowError):
                        numeric_rate = float("nan")
                    if (
                        isinstance(rate, bool)
                        or not isinstance(rate, (int, float))
                        or not math.isfinite(numeric_rate)
                        or numeric_rate <= 0
                    ):
                        invalid.append(
                            f"{model}/{quality}: нужна конечная положительная цена"
                        )
                        continue
                    normalized_rates[quality] = numeric_rate
                clean_entry = {"quality_costs": normalized_rates}
                if model == "seedream_55" and "reference_unit_cost" in entry:
                    ref = entry["reference_unit_cost"]
                    try:
                        ref_rate = float(ref)
                    except (TypeError, ValueError, OverflowError):
                        ref_rate = float("nan")
                    if (
                        isinstance(ref, bool) or not isinstance(ref, (int, float))
                        or not math.isfinite(ref_rate) or ref_rate <= 0
                    ):
                        invalid.append("seedream_55/ref: нужна конечная положительная цена")
                    else:
                        clean_entry["reference_unit_cost"] = ref_rate
                elif model != "seedream_55" and "reference_unit_cost" in entry:
                    invalid.append(f"{model}: цена референса недоступна")
                clean_image_models[model] = clean_entry
        normalized["image_models"] = clean_image_models

    if 'happywan_rates' in raw:
        try:
            normalized['happywan_rates'] = validate_creator_rates(raw['happywan_rates'])
        except (TypeError, ValueError) as exc:
            invalid.append(f'HappyWan Creator: {exc}')

    if 'genjutsu' in raw:
        block = raw['genjutsu']
        prices = block.get('prices', {}) if isinstance(block, dict) else None
        clean = {}
        if not isinstance(block, dict) or set(block) - {'prices'} or not isinstance(prices, dict):
            invalid.append('Genjutsu: неверные настройки цен')
        else:
            for operation, rates in prices.items():
                if operation not in GENJUTSU_QUALITIES or not isinstance(rates, dict):
                    invalid.append('Genjutsu: неизвестная операция')
                    continue
                clean[operation] = {}
                for quality, rate in rates.items():
                    if quality not in GENJUTSU_QUALITIES[operation] or (rate is not None and (type(rate) is not int or not 1 <= rate <= 10000)):
                        invalid.append(f'Genjutsu/{operation}/{quality}: нужна целая цена от 1 до 10000')
                    else:
                        clean[operation][quality] = rate
        normalized['genjutsu'] = {'prices': clean}
    return normalized, missing, invalid


def validate_creator_tariff_config(raw: Any) -> dict[str, Any]:
    normalized, missing, invalid = _parse_config(raw)
    if invalid or (normalized['enabled'] and missing):
        raise ValueError('; '.join(invalid + (missing if normalized['enabled'] else [])))
    return deepcopy(normalized)


def creator_tariff_status() -> dict[str, Any]:
    raw = preset_manager.get_price_config().get('creator_tariff', {})
    normalized, missing, invalid = _parse_config(raw)
    return {
        **normalized,
        'configured': not missing and not invalid,
        'required_qualities': _required_qualities(raw if isinstance(raw, dict) else {}),
        'image_qualities': {
            model: list(qualities)
            for model, qualities in CREATOR_IMAGE_QUALITIES.items()
        },
        'errors': invalid + missing,
    }


async def get_actor_tariff(telegram_id: int | None, *, db: Any = None) -> str:
    """Resolve only from authenticated actor identity and server membership."""
    if telegram_id is None:
        return 'standard'
    if config.is_admin(int(telegram_id)):
        return 'admin'
    status = creator_tariff_status()
    if not status['enabled'] or not status['configured']:
        return 'standard'
    if db is not None:
        from bot import db as db_backend
        suffix = ' FOR UPDATE' if db_backend.is_postgres() else ''
        await (await db.execute('SELECT id FROM users WHERE telegram_id = ?' + suffix, (int(telegram_id),))).fetchone()
        row = await (await db.execute('SELECT enabled FROM creator_tariff_memberships WHERE telegram_id = ?', (int(telegram_id),))).fetchone()
        return 'creator' if row and row[0] == 1 else 'standard'
    from bot.creator_tariff_membership import get_creator_tariff_membership
    return 'creator' if await get_creator_tariff_membership(int(telegram_id)) else 'standard'


def _normalize_creator_image_model(model: str) -> str:
    key = str(model or "").strip().lower()
    return CREATOR_IMAGE_ALIASES.get(key, key)


def _ordinary_image_quality_rates(model: str) -> dict[str, float]:
    from bot.quality_pricing import QUALITY_COSTS, SEEDREAM_5_PRO_QUALITY_COSTS

    normalized = _normalize_creator_image_model(model)
    if normalized in {"nano-banana-pro", "banana_2"}:
        return {
            quality: float(QUALITY_COSTS[quality])
            for quality in CREATOR_IMAGE_QUALITIES[normalized]
        }
    if normalized == "banana_3":
        from bot.services.nano_banana_3_settings import quality_prices

        return quality_prices()
    if normalized == "seedream_5_pro":
        return {
            quality: float(SEEDREAM_5_PRO_QUALITY_COSTS[quality])
            for quality in CREATOR_IMAGE_QUALITIES[normalized]
        }
    if normalized == "seedream_55":
        from bot.services.seedream55_pricing import quality_prices

        return quality_prices()
    return {}


def image_quality_rates(model: str, *, tariff: str = "standard") -> dict[str, float]:
    normalized = _normalize_creator_image_model(model)
    ordinary = _ordinary_image_quality_rates(normalized)
    if not ordinary or tariff != "creator":
        return ordinary
    status = creator_tariff_status()
    if not status["enabled"] or not status["configured"]:
        return ordinary
    configured = (
        status.get("image_models", {})
        .get(normalized, {})
        .get("quality_costs", {})
    )
    return {
        quality: float(configured.get(quality, ordinary[quality]))
        for quality in ordinary
    }


def image_reference_unit_rate(model: str, *, tariff: str = "standard") -> float:
    """Per-reference price for Seedream 5.5; absent creator override uses public rate."""
    normalized = _normalize_creator_image_model(model)
    if normalized != "seedream_55":
        raise ValueError("No reference-unit pricing for model")
    from bot.services.seedream55_pricing import input_image_price

    ordinary = input_image_price()
    if tariff != "creator":
        return ordinary
    status = creator_tariff_status()
    if not status["enabled"] or not status["configured"]:
        return ordinary
    configured = status.get("image_models", {}).get("seedream_55", {})
    return float(configured.get("reference_unit_cost", ordinary))


def resolve_image_unit_cost(
    model: str,
    quality: str | None = None,
    *,
    tariff: str = "standard",
    reference_count: int = 0,
    max_images: int = 30,
) -> float:
    normalized = _normalize_creator_image_model(model)
    if normalized == "seedream_55":
        from bot.services.seedream55_pricing import image_generation_cost

        return image_generation_cost(
            model, str(quality or "2K"),
            reference_count=reference_count, max_images=max_images,
            tariff=tariff,
        )
    rates = image_quality_rates(normalized, tariff=tariff)
    if normalized == "banana_3":
        requested = str(quality or "2K").strip().upper()
        if requested not in rates:
            raise ValueError("Неподдерживаемое качество Nano Banana 3")
        return rates[requested]
    if rates:
        requested = str(quality or "").strip()
        if normalized in {"nano-banana-pro", "banana_2"}:
            requested = requested.upper()
            default_quality = "2K"
        else:
            requested = requested.lower()
            default_quality = "basic"
        return float(rates.get(requested, rates[default_quality]))
    return float(preset_manager.get_generation_cost(model))


def video_quality_rates(model: str, *, tariff: str = 'standard') -> dict[str, float]:
    model = preset_manager.normalize_video_model_key(model)
    rates = preset_manager.get_video_quality_costs(model)
    status = creator_tariff_status()
    if tariff == 'creator' and model in CREATOR_MODELS and status['enabled'] and status['configured']:
        rates.update(status['video_models'].get(model, {}).get('quality_costs', {}))
    return rates


def video_rate_snapshot(model: str, quality: str, ordinary_rates: dict, *, tariff: str = 'standard') -> dict:
    """Rate-only contract for measured WAN billing; never applies a multiplier."""
    if tariff not in {'standard', 'creator', 'admin'}:
        raise ValueError('Unknown server price profile')
    model = preset_manager.normalize_video_model_key(model)
    key = str(quality).strip().lower()
    rate = {str(k).strip().lower(): v for k, v in ordinary_rates.items()}.get(key)
    profile = 'admin' if tariff == 'admin' else 'standard'
    status = creator_tariff_status()
    if tariff == 'creator' and status['enabled'] and status['configured']:
        candidate = status['video_models'].get(model, {}).get('quality_costs', {}).get(key)
        if candidate is not None:
            rate, profile = candidate, 'creator'
    snapshot = {'model': model, 'quality': key, 'rate': rate, 'profile': profile}
    snapshot['revision'] = hashlib.sha256(json.dumps(snapshot, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    return snapshot


def genjutsu_pricing_snapshot(ordinary_prices: dict, *, tariff: str = 'standard') -> dict:
    """Overlay only explicitly configured operation/resolution cells."""
    if tariff not in {'standard', 'creator', 'admin'}:
        raise ValueError('Unknown server price profile')
    rates = deepcopy(ordinary_prices)
    status = creator_tariff_status()
    profile = 'standard'
    if tariff == 'creator' and status['enabled'] and status['configured']:
        for operation, overrides in status.get('genjutsu', {}).get('prices', {}).items():
            for quality, rate in overrides.items():
                if rate is not None and operation in rates and quality in rates[operation]:
                    rates[operation][quality] = rate
                    profile = 'creator'
    snapshot = {'prices': rates, 'profile': profile}
    snapshot['revision'] = hashlib.sha256(json.dumps(snapshot, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    return snapshot


def genjutsu_price_rates(ordinary_prices: dict, *, tariff: str = 'standard') -> dict:
    return genjutsu_pricing_snapshot(ordinary_prices, tariff=tariff)['prices']


@dataclass(frozen=True, slots=True)
class VideoQuote:
    model: str
    duration: int
    quality: str | None
    cost: float
    charge_cost: float
    profile: str
    base_cost: float
    reference_multiplier: float
    revision: str
    version: int = 1
    input_video_seconds: float = 0.0
    billable_seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def resolve_video_quote(
    model: str,
    duration: int = 5,
    quality: str | None = None,
    video_references: Iterable[str] | None = None,
    *,
    tariff: str = 'standard',
    reference_video_seconds: float | None = None,
) -> VideoQuote:
    """Pure quote seam. ``tariff`` is supplied only by authenticated server code."""
    if tariff not in {'standard', 'creator', 'admin'}:
        raise ValueError('Unknown server price profile')
    model = preset_manager.normalize_video_model_key(model)
    quality = str(quality).strip().lower() if quality else None
    # Normal Seedance 2 launches send 720p to the provider without a quality
    # selector. Price that same resolution for every quote consumer; otherwise
    # admin edits to its per-second rate lose to legacy duration totals.
    # The pricing manager still falls back to legacy totals when no rate exists.
    if model == 'seedance_2' and not quality:
        quality = '720p'
    duration = (
        5 if int(duration) == -1 and model == 'seedance_2_5'
        else 30 if int(duration) == -1 and model in {'wan_3_prime', 'wan_3'}
        else int(duration)
    )
    prices = preset_manager.get_price_config()
    ordinary_model = prices.get('costs_reference', {}).get('video_models', {}).get(model, {})
    if model in STRICT_QUALITY_PRICED_VIDEO_MODELS:
        quality_key = quality or '1080p'
        quality_lookup = {
            str(key).strip().lower(): value
            for key, value in (ordinary_model.get('quality_costs', {}) if isinstance(ordinary_model, dict) else {}).items()
        }
        if quality_key not in quality_lookup:
            if tariff == 'admin':
                billable_duration = duration if int(duration) == 30 else preset_manager._clamp_video_duration(duration, ordinary_model)
                revision_data = {'profile': 'admin', 'model': model, 'ordinary': ordinary_model, 'creator': None, 'missing_quality': quality_key}
                revision = hashlib.sha256(json.dumps(revision_data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:16]
                return VideoQuote(model, billable_duration, quality, 0.0, 0.0, 'admin', 0.0, 1.0, revision)
            raise ValueError('Generation price is not configured for this model quality')
    billable_duration = preset_manager._clamp_video_duration(duration, ordinary_model)
    profile = 'admin' if tariff == 'admin' else 'standard'
    base_cost = float(preset_manager.get_video_cost_with_quality(model, duration, quality))
    status = creator_tariff_status()
    creator_model = status['video_models'].get(model, {})
    rate = creator_model.get('quality_costs', {}).get(quality or '720p')
    if tariff == 'creator' and model in CREATOR_MODELS and status['enabled'] and status['configured'] and rate is not None:
        candidate = float(preset_manager._format_cost(float(rate) * billable_duration))
        if math.isfinite(candidate) and candidate > 0:
            base_cost = candidate
            profile = 'creator'
    sources = tuple(normalize_reference_urls(video_references, max_count=30))
    input_seconds = float(reference_video_seconds or 0.0)
    # Use the configured unrounded per-second tariff for input seconds; do
    # not extrapolate from an already rounded five-second output subtotal.
    quality_rates = ordinary_model.get('quality_costs', {}) if isinstance(ordinary_model, dict) else {}
    ordinary_rate = {
        str(key).strip().lower(): value for key, value in quality_rates.items()
    }.get((quality or '720p' if model in {'seedance_2', 'seedance_2_5'} else quality or '').lower()) if isinstance(quality_rates, dict) else None
    applied_rate = rate if profile == 'creator' else ordinary_rate
    if sources and applied_rate is not None:
        raw_base = float(applied_rate) * billable_duration
    else:
        raw_base = base_cost
    raw_cost = apply_video_reference_cost(
        model, raw_base, sources, output_seconds=billable_duration,
        reference_seconds=reference_video_seconds,
    )
    cost = float(preset_manager._format_cost(raw_cost)) if sources else base_cost
    if not math.isfinite(cost) or cost <= 0:
        raise ValueError('Generation price must be finite and positive')
    revision_data = {'profile': profile, 'model': model, 'ordinary': ordinary_model, 'creator': creator_model if profile == 'creator' else None}
    revision = hashlib.sha256(json.dumps(revision_data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:16]
    return VideoQuote(
        model, billable_duration, quality, cost,
        0.0 if profile == 'admin' else cost, profile, base_cost,
        1.0, revision, 2 if sources else 1, input_seconds,
        float(billable_duration) + input_seconds,
    )


async def quote_video_for_actor(
    telegram_id: int,
    model: str,
    duration: int = 5,
    quality: str | None = None,
    video_references: Iterable[str] | None = None,
) -> VideoQuote:
    sources = tuple(normalize_reference_urls(video_references, max_count=30))
    measured = await measure_video_reference_seconds(sources) if sources else 0.0
    return resolve_video_quote(
        model, duration, quality, sources,
        tariff=await get_actor_tariff(telegram_id),
        reference_video_seconds=measured,
    )
