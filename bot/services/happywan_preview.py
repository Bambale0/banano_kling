"""HappyWan over the existing durable video lifecycle.

HappyWan uses independent provider identities, request validation and tariffs.
Public rollout requires a complete, explicitly enabled tariff.
Only owned, server-probed media enters the provider compiler.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from bot.services.happywan_billing import measured_seconds
from bot.services.happywan_contract import (
    DURATION_OPTIONS,
    MAX_AUDIO_REFERENCES,
    MAX_IMAGE_REFERENCES,
    MAX_VIDEO_REFERENCES,
    RATIO_OPTIONS,
    RESOLUTION_OPTIONS,
    build_request,
)
from bot.services.happywan_settings import (
    MODEL_KEYS,
    is_public_enabled,
    read_model_config,
)
from bot.services.wan3_models import HAPPYWAN_MODELS
from bot.services.wan3_prime_media import (
    AUDIO_EXTENSIONS,
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    Wan3PrimeRecipe,
    assert_public_url,
)


def is_happywan_model(model):
    return isinstance(model, str) and model.strip() in (*MODEL_KEYS, *MODEL_KEYS.values())


def require_preview_admin(model, is_admin):
    if is_happywan_model(model) and not is_admin:
        raise PermissionError("HappyWan preview is restricted to administrators")


def model_key(model):
    if model in MODEL_KEYS:
        return model
    for key, provider in MODEL_KEYS.items():
        if provider == model:
            return key
    raise ValueError("Unknown HappyWan model")


def can_use_happywan(model, is_admin, price_config):
    try:
        key = model_key(model)
    except ValueError:
        return False
    return bool(is_admin or is_public_enabled(price_config, key))


def require_happywan_access(model, is_admin, price_config):
    if is_happywan_model(model) and not can_use_happywan(model, is_admin, price_config):
        raise PermissionError("HappyWan is not available")


def happywan_catalog_entries(price_config, *, is_admin):
    entries = []
    for key in MODEL_KEYS:
        if not can_use_happywan(key, is_admin, price_config):
            continue
        try:
            settings = read_model_config(price_config, key)
        except (TypeError, ValueError, AttributeError):
            continue
        entries.append({
            "id": key,
            "label": HAPPYWAN_MODELS[key].label,
            "description": "Видео по референсам" if settings["public_enabled"] else "Закрытый тест · видео по референсам",
            "happywan_public_enabled": settings["public_enabled"],
            "durations": list(DURATION_OPTIONS),
            "ratios": list(RATIO_OPTIONS),
            "supports": ["video", "text", "imgtxt", "first_last", "edit"],
            "costs": {},
            "qualities": list(RESOLUTION_OPTIONS),
            "max_image_references": MAX_IMAGE_REFERENCES,
            "max_video_references": MAX_VIDEO_REFERENCES,
            "max_audio_references": MAX_AUDIO_REFERENCES,
            "happywan_defaults": settings["defaults"],
        })
    return entries


def admin_catalog_entries(price_config):
    return happywan_catalog_entries(price_config, is_admin=True)


@dataclass(frozen=True)
class HappyWanRecipe(Wan3PrimeRecipe):
    output_format: str = "mp4"
    return_last_frame: bool = False
    prepared_input: dict = field(default_factory=dict, repr=False)

    def raw_provider_args(self):
        args = super().raw_provider_args()
        for key in ("seed", "reference_file_urls", "reference_link_urls"):
            args.pop(key, None)
        return {
            **args,
            "output_format": self.output_format,
            "return_last_frame": self.return_last_frame,
        }


async def validate_preview_recipe(body, *, probe, price_config):
    """Compile only owned media. The shared uploader currently caps clips at 15s.

    The provider accepts longer clips, but that storage limit is preserved
    during the closed preview; no unrelated WAN3 limits are relaxed here.
    """
    key = model_key(body.get("model"))
    settings = read_model_config(price_config, key)
    data = {**settings["defaults"], **body}
    if any(data.get(field) for field in (
        "source_feed_gen_id", "trend_id", "repeat_plan_hash",
        "repeat_replacements", "repeat_user_values",
        "reference_file_urls", "reference_link_urls",
    )) or data.get("seed") is not None:
        raise ValueError("HappyWan preview requires a new owned-media recipe")
    # Keep the first preview within the tested single-video result pipeline.
    if data.get("output_format") != "mp4" or data.get("return_last_frame") is not False:
        raise ValueError("Only MP4 video output is available in this closed preview")
    payload = build_request(
        model=MODEL_KEYS[key], scenario=data["scenario"],
        prompt=data.get("prompt", ""), images=data.get("reference_image_urls"),
        videos=data.get("reference_video_urls"), audio_refs=data.get("reference_audio_urls"),
        first_frame=data.get("first_frame_url") or None,
        last_frame=data.get("last_frame_url") or None,
        resolution=data["resolution"], aspect_ratio=data["aspect_ratio"],
        duration=data["duration"], audio=data["audio"], nsfw_checker=True,
        output_format="mp4", return_last_frame=False,
    )
    wire = payload["input"]
    media = {}
    formats = {"image": IMAGE_EXTENSIONS, "video": VIDEO_EXTENSIONS, "audio": AUDIO_EXTENSIONS}
    size_limits = {"image": 20 * 1024**2, "video": 100 * 1024**2, "audio": 15 * 1024**2}
    for name, kind in (
        ("first_frame_url", "image"), ("last_frame_url", "image"),
        ("reference_image_urls", "image"), ("reference_video_urls", "video"),
        ("reference_audio_urls", "audio"),
    ):
        values = wire.get(name, [])
        if isinstance(values, str):
            values = [values]
        if not values:
            continue
        media[name] = []
        for url in values:
            await assert_public_url(url)
            info = await probe.probe_url(url, kind=kind)
            if info.kind != kind or info.url != url or not info.sha256 or not info.path:
                raise ValueError("HappyWan requires verified owned media")
            if info.extension not in formats[kind] or not info.size_bytes or not 0 < info.size_bytes <= size_limits[kind]:
                raise ValueError("Invalid HappyWan media format or size")
            if kind in {"image", "video"}:
                maximum = 8000 if kind == "image" else 4096
                if not info.width or not info.height or not (
                    240 <= info.width <= maximum and 240 <= info.height <= maximum
                    and max(info.width, info.height) / min(info.width, info.height) <= 8
                ):
                    raise ValueError("Invalid HappyWan media dimensions")
                if info.has_alpha:
                    raise ValueError("Transparent reference images are not supported")
            media[name].append(info)
    video_seconds = measured_seconds([item.duration_seconds for item in media.get("reference_video_urls", [])])
    audio_seconds = measured_seconds([item.duration_seconds for item in media.get("reference_audio_urls", [])])
    return HappyWanRecipe(
        model=key, scenario=data["scenario"], prompt=wire["prompt"],
        first_frame_url=wire.get("first_frame_url"), last_frame_url=wire.get("last_frame_url"),
        reference_image_urls=wire.get("reference_image_urls", []),
        reference_video_urls=wire.get("reference_video_urls", []),
        reference_audio_urls=wire.get("reference_audio_urls", []),
        resolution=wire["resolution"], aspect_ratio=wire["aspect_ratio"],
        duration=wire["duration"], audio=wire["audio"], nsfw_checker=True,
        media=media, input_video_seconds=float(video_seconds),
        input_audio_seconds=float(audio_seconds), prepared_input=wire,
        client_request=dict(body),
    )
