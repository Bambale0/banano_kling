"""Standalone browser adapter for the public HappyWan model."""
from __future__ import annotations

import re
from dataclasses import asdict
from decimal import Decimal

from bot.services.happywan_billing import HappyWanQuote
from bot.services.happywan_contract import HAPPYWAN_MAX_PROMPT_LENGTH, build_request
from bot.services.happywan_preview import (
    happywan_catalog_entries,
    validate_preview_recipe,
)
from bot.services.happywan_settings import MODEL_KEYS, quote_from_config
from bot.services.preset_manager import preset_manager
from bot.shared_accounts.wallet import amount_units, format_units

MODEL = "happywan"
SCENARIOS = ("reference", "text", "first_frame", "first_last", "edit", "extend")


def catalog_entry():
    from bot.web_references import _max_references

    cfg = preset_manager.get_price_config()
    entry = next((e for e in happywan_catalog_entries(cfg, is_admin=False) if e["id"] == MODEL), None)
    if entry is None:
        return None
    # Respect the existing account upload policy as well as model limits.
    limit = _max_references()
    defaults = entry["happywan_defaults"]
    return {
        "id": MODEL, "label": entry["label"], "description": entry["description"],
        "type": "video", "enabled": True, "ratios": entry["ratios"],
        "durations": [-1, *entry["durations"]], "qualities": entry["qualities"],
        "supported_modes": list(SCENARIOS),
        "max_references": min(limit, entry["max_image_references"]),
        "max_video_references": min(limit, entry["max_video_references"]),
        "max_audio_references": min(limit, entry["max_audio_references"]),
        "max_prompt_length": HAPPYWAN_MAX_PROMPT_LENGTH,
        "happywan_defaults": {"aspect_ratio": defaults["aspect_ratio"], "duration": defaults["duration"],
                              "resolution": defaults["resolution"], "audio": defaults["audio"]},
    }


def _provider_args(payload, images, videos, audios):
    scenario = payload["wan_scenario"]
    is_frames = scenario in {"first_frame", "first_last"}
    return {
        "scenario": "frames" if is_frames else scenario,
        "prompt": payload["prompt"],
        "images": [] if is_frames else images,
        "videos": videos,
        "audio_refs": audios,
        "first_frame": images[0] if is_frames else None,
        "last_frame": images[1] if scenario == "first_last" else None,
        "resolution": payload["quality"], "aspect_ratio": payload["aspect_ratio"],
        "duration": payload["duration"], "audio": payload["happywan_audio"],
    }


def normalize(body, request_key):
    supported = {
        "model", "request_key", "prompt", "aspect_ratio", "duration", "quality",
        "reference_ids", "video_reference_ids", "audio_reference_ids",
        "wan_scenario", "happywan_audio", "expected_price",
    }
    entry = catalog_entry()
    if entry is None or set(body) - supported:
        raise ValueError("HappyWan is unavailable or has unsupported request fields")
    prompt = body.get("prompt")
    if (not isinstance(prompt, str) or len(prompt) > HAPPYWAN_MAX_PROMPT_LENGTH
            or any(ord(char) < 32 and char not in "\r\n\t" for char in prompt)):
        raise ValueError("Invalid HappyWan description")
    defaults = entry["happywan_defaults"]
    scenario = body.get("wan_scenario", "reference")
    if scenario not in SCENARIOS:
        raise ValueError("Unsupported HappyWan mode")
    lists = []
    for field, cap in (("reference_ids", "max_references"), ("video_reference_ids", "max_video_references"),
                       ("audio_reference_ids", "max_audio_references")):
        values = body.get(field, [])
        if (not isinstance(values, list) or len(values) > entry[cap]
                or any(not isinstance(value, str) or not re.fullmatch(r"wr_[a-f0-9]{32}", value)
                       for value in values)):
            raise ValueError("Invalid HappyWan reference IDs")
        lists.append(values)
    images, videos, audios = lists
    if scenario in {"first_frame", "first_last"} and (
        len(images) != (2 if scenario == "first_last" else 1) or videos or audios
    ):
        raise ValueError("Upload the requested number of first/last frames")
    if scenario in {"edit", "extend"} and len(videos) != 1:
        raise ValueError("HappyWan editing requires one source video")
    expected = body.get("expected_price")
    if expected is not None:
        if not isinstance(expected, str) or amount_units(expected) <= 0:
            raise ValueError("Invalid expected HappyWan price")
    normalized = {
        "model": MODEL, "media_type": "video", "request_key": request_key,
        "prompt": prompt.strip(),
        "aspect_ratio": body.get("aspect_ratio", "adaptive" if scenario in {"edit", "extend"} else defaults["aspect_ratio"]),
        "duration": body.get("duration", -1 if scenario == "edit" else defaults["duration"]),
        "quality": body.get("quality", defaults["resolution"]),
        "reference_ids": images, "video_reference_ids": videos, "audio_reference_ids": audios,
        "wan_scenario": scenario, "happywan_audio": body.get("happywan_audio", defaults["audio"]),
        "expected_price": expected,
        # Shared web task bookkeeping (unsupported here, kept neutral).
        "file_reference_ids": [], "link_reference_ids": [], "max_images": 30,
        "text_recognition": False, "output_format": "mp4", "background": "auto",
        "nsfw_checker": True, "omni_audio_asset_ids": [], "omni_character_asset_ids": [], "omni_seed": None,
    }
    # The canonical compiler checks scenario, settings and numbered prompt tags
    # before any storage work. Verified first-party URLs replace IDs below.
    build_request(model=MODEL_KEYS[MODEL], **_provider_args(normalized, images, videos, audios))
    return normalized


async def prepare(account, payload):
    from bot.web_references import owned_reference_media

    media = {}
    urls = []
    for kind, field in (("image", "reference_ids"), ("video", "video_reference_ids"),
                        ("audio", "audio_reference_ids")):
        ids = payload[field]
        unique = list(dict.fromkeys(ids))
        items = await owned_reference_media(account, unique, kind=kind, include_path=True)
        # Storage deduplicates identical files. Their positions in a recipe
        # are independent: the same owned file may be both frame endpoints.
        by_id = dict(zip(unique, items, strict=True))
        urls.append([by_id[ident].url for ident in ids])
        media.update({(kind, item.url): item for item in items})

    class OwnedProbe:
        async def probe_url(self, url, *, kind):
            return media[(kind, url)]

    args = _provider_args(payload, *urls)
    cfg = preset_manager.get_price_config()
    recipe = await validate_preview_recipe({
        "model": MODEL, "scenario": args["scenario"], "prompt": args["prompt"],
        "reference_image_urls": args["images"], "reference_video_urls": args["videos"],
        "reference_audio_urls": args["audio_refs"], "first_frame_url": args["first_frame"],
        "last_frame_url": args["last_frame"], "resolution": args["resolution"],
        "aspect_ratio": args["aspect_ratio"], "duration": args["duration"], "audio": args["audio"],
    }, probe=OwnedProbe(), price_config=cfg)
    # This endpoint serves unlinked web wallets only. No Telegram Creator
    # membership can be inferred or trusted on this account type.
    from bot.services.happywan_settings import is_public_enabled

    if not is_public_enabled(cfg, MODEL):
        raise ValueError("HappyWan is no longer available")
    quote = quote_from_config(
        cfg, key=MODEL, resolution=recipe.resolution, duration=recipe.duration,
        video_durations=[item.duration_seconds for item in recipe.media.get("reference_video_urls", [])],
    )
    payload["happywan_input"] = recipe.prepared_input
    payload["happywan_quote"] = {
        key: str(value) if isinstance(value, Decimal) else value for key, value in asdict(quote).items()
    }
    return format_units(amount_units(quote.reserve))


def settle(payload, output_seconds, reserved):
    frozen = dict(payload["happywan_quote"])
    for key in ("input_seconds", "output_cap", "input_rate", "output_rate", "reserve"):
        frozen[key] = Decimal(frozen[key])
    quote = HappyWanQuote(**frozen)
    if quote.reserve != Decimal(reserved):
        raise ValueError("HappyWan reserve snapshot mismatch")
    charge, _refund = quote.settle_success(output_seconds)
    return format_units(amount_units(charge))
