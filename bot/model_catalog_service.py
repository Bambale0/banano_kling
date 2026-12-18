"""One source for native model catalogue and browser-safe capability projection.

Native bootstrap uses native_model_metadata; browser uses its *same* native
metadata and overlays runtime public additions such as Seedance 2.5. No
provider dispatch, billing action, or admin tariff is exposed here.
"""
from __future__ import annotations

from bot.kling4_tariff import kling4_public_enabled
from bot.model_capabilities import video_catalog_options


# Only take fields that match the existing product DTO. Other fields below
# intentionally stay surface-owned (e.g. duration presets and virtual ratios).
def _catalog_fields(model: str, *fields: str) -> dict:
    options = video_catalog_options(model)
    return {field: options[field] for field in fields}


_GEMINI_OMNI_SCENARIO_MODELS = {
    "video": "gemini_omni_video",
    "audio": "gemini_omni_audio",
    "character": "gemini_omni_character",
}
GEMINI_OMNI_INTERNAL_MODELS = frozenset(_GEMINI_OMNI_SCENARIO_MODELS.values())


def resolve_catalog_video_model(model: str, generation_type: str) -> str:
    """Resolve the Omni product card; leave every other route untouched."""
    if model != "gemini_omni":
        return model
    return _GEMINI_OMNI_SCENARIO_MODELS.get(
        generation_type, _GEMINI_OMNI_SCENARIO_MODELS["video"]
    )


VIDEO_MODELS = (
    {
        "id": "v3_pro",
        "label": "Kling 3.0",
        "description": "Флагманский видео-режим",
        "durations": [5, 10, 15],
        "supports": ["text", "imgtxt"],
        **_catalog_fields("v3_pro", "ratios", "max_image_references"),
    },
    {
        "id": "v3_std",
        "label": "Kling v3",
        "description": "Быстрее и дешевле для everyday-видео",
        "durations": [5, 10, 15],
        "supports": ["text", "imgtxt"],
        **_catalog_fields("v3_std", "ratios", "max_image_references"),
    },
    {
        "id": "v26_pro",
        "label": "Kling 2.5 Turbo Pro",
        "description": "Хорош для image-to-video",
        "supports": ["text", "imgtxt"],
        "supports_negative_prompt": True,
        "supports_cfg_scale": True,
        "max_image_references": 9,
        **_catalog_fields("v26_pro", "durations", "ratios"),
    },
    {
        "id": "grok_imagine",
        "label": "Grok Imagine",
        "description": "Видео из фото с режимами Normal/Fun/Spicy",
        "durations": [6, 10, 20, 30],
        "supports": ["imgtxt"],
        "grok_modes": ["normal", "fun", "spicy"],
        "max_image_references": 6,
        **_catalog_fields("grok_imagine", "ratios"),
    },
    {
        "id": "grok_imagine_v15",
        "label": "Grok Imagine 1.5 NEW🔥🔥🔥",
        "description": "Видео 1-15 секунд из одного стартового фото",
        "durations": list(range(1, 16)),
        "supports": ["imgtxt"],
        "grok_resolutions": ["480p", "720p"],
        "max_image_references": 0,
        **_catalog_fields("grok_imagine_v15", "ratios"),
    },
    {
        "id": "seedance_2",
        "label": "Seedance 2.0",
        "description": "Мультимодальная видео-модель с текстом, фото и видео-рефами",
        **video_catalog_options("seedance_2"),
        "supports": ["text", "imgtxt", "video"],
    },
    {
        "id": "wan_3_prime",
        "label": "Wan 3.0 Video Prime",
        "description": "Wan 3.0: текст, кадры, референсы, edit, документы и ссылки",
        **video_catalog_options("wan_3_prime"),
        "supports": ["text", "imgtxt", "first_last", "video", "edit", "file", "link"],
        "wan_resolutions": ["480P", "720P", "1080P"],
        "supports_seed": True,
        "supports_wan_audio": True,
        "supports_nsfw_checker": True,
        "requires_quality_pricing": True,
    },
    {
        "id": "wan_3",
        "label": "Wan 3.0 Video",
        "description": "Wan 3.0: текст, кадры, референсы, edit, документы и ссылки",
        **video_catalog_options("wan_3"),
        "supports": ["text", "imgtxt", "first_last", "video", "edit", "file", "link"],
        "wan_resolutions": ["480P", "720P", "1080P"],
        "supports_seed": True,
        "supports_wan_audio": True,
        "supports_nsfw_checker": True,
        "requires_quality_pricing": True,
    },
    {
        "id": "gemini_omni",
        "label": "Gemini Omni",
        "description": "Единое меню для Gemini Omni Video, Audio ID и Character ID",
        "durations": [4, 6, 8, 10],
        "supports": ["text", "imgtxt", "video", "audio", "character"],
        "omni_modes": ["video", "audio", "character"],
        "omni_resolutions": ["720p", "1080p", "4k"],
        "supports_omni_seed": True,
        "supports_omni_audio_ids": True,
        "supports_omni_character_ids": True,
        "supports_omni_character_audio_ids": True,
        "omni_base_voices": [
            "achernar",
            "achird",
            "algenib",
            "algieba",
            "alnilam",
            "aoede",
            "autonoe",
            "callirrhoe",
            "charon",
            "despina",
            "enceladus",
            "erinome",
            "fenrir",
            "gacrux",
            "iapetus",
            "kore",
            "laomedeia",
            "leda",
            "orus",
            "puck",
            "pulcherrima",
            "rasalgethi",
            "sadachbia",
            "sadaltager",
            "schedar",
            "sulafat",
            "umbriel",
            "vindemiatrix",
            "zephyr",
            "zubenelgenubi",
        ],
        "max_audio_references": 1,
        **_catalog_fields("gemini_omni_video", "ratios", "max_image_references", "max_video_references"),
    },
    {
        "id": "veo3_fast",
        "label": "Veo 3.1 Fast",
        "description": "Быстрый кинематографичный рендер",
        "durations": [2, 4, 6, 8, 10],
        "supports": ["text", "imgtxt"],
        "veo_generation_types": [
            "TEXT_2_VIDEO",
            "FIRST_AND_LAST_FRAMES_2_VIDEO",
            "REFERENCE_2_VIDEO",
        ],
        "veo_resolutions": ["720p", "1080p", "4k"],
        "supports_translation": True,
        "supports_seed": True,
        "supports_watermark": True,
        "max_image_references": 9,
        **_catalog_fields("veo3_fast", "ratios"),
    },
    {
        "id": "motion_control_v26",
        "label": "Kling 2.6 Motion Control",
        "description": "Перенос движения по фото персонажа и видео движения",
        "durations": [5],
        "supports": ["motion"],
        "motion_versions": ["2.6"],
        "motion_modes": ["720p", "1080p"],
        "max_image_references": 9,
        **_catalog_fields("motion_control_v26", "ratios", "max_video_references"),
    },
    {
        "id": "motion_control_v30",
        "label": "Kling 3.0 Motion Control",
        "description": "Обновлённая версия Motion Control для фото и видео движения",
        "durations": [5],
        "ratios": ["motion"],
        "supports": ["motion"],
        "motion_versions": ["3.0"],
        "motion_modes": ["720p", "1080p"],
        "max_image_references": 9,
        **_catalog_fields("motion_control_v30", "max_video_references"),
    },
    {
        "id": "avatar_std",
        "label": "Kling Avatar Standard",
        "description": "Говорящий аватар по фото и аудио",
        "durations": [5],
        "ratios": ["avatar"],
        "supports": ["avatar"],
        "requires_audio": True,
        "requires_image": True,
        "max_image_references": 9,
        "max_audio_references": 1,
    },
    {
        "id": "avatar_pro",
        "label": "Kling Avatar Pro",
        "description": "Качественный говорящий аватар по фото и аудио",
        "durations": [5],
        "ratios": ["avatar"],
        "supports": ["avatar"],
        "requires_audio": True,
        "requires_image": True,
        "max_image_references": 9,
        "max_audio_references": 1,
    },
)

# Never serialize pricing/internal fields on the independent-browser read
# surface. The authoritative quote still belongs to the relevant paid service.
_BROWSER_PUBLIC_FIELDS = frozenset({
    "id", "label", "description", "ratios", "durations", "qualities",
    "requires_reference", "supports", "max_references",
    "max_image_references", "max_video_references", "max_audio_references",
    "seedance25_resolutions", "seedance25_output_formats",
    "seedance25_scenarios", "supports_generate_audio",
    "supports_return_last_frame", "supports_web_search",
    "supports_nsfw_checker", "supports_auto_duration",
    "camera_control_via_prompt", "supports_layers",
    "supports_output_format", "supports_background",
})


def native_model_metadata(
    *, tariff: str, is_admin: bool, kling4_public=None, kling4_entry=None,
) -> dict:
    """Build original Telegram Mini App catalogue with live configured rates."""
    from bot import miniapp

    creator_tariff_display = miniapp.creator_tariff_display
    preset_manager = miniapp.preset_manager
    _runtime_image_model_metadata = miniapp._runtime_image_model_metadata
    IMAGE_MODELS = miniapp.available_image_models()
    from bot.kling4_api import catalog_entry as official_kling4_catalog
    kling4_catalog_entry = kling4_entry or official_kling4_catalog
    public_flag = kling4_public or miniapp.kling4_public_enabled
    happywan_entries = []
    from bot.services.happywan_preview import happywan_catalog_entries

    # A malformed optional configuration must not break the existing catalogue.
    try:
        happywan_entries = happywan_catalog_entries(preset_manager.get_price_config(), is_admin=is_admin)
    except (TypeError, ValueError):
        happywan_entries = []
    return {
            "image_models": [
                creator_tariff_display.price_image_model_metadata(
                    item,
                    tariff=tariff,
                )
                for item in (_runtime_image_model_metadata(model) for model in IMAGE_MODELS)
            ],
            "video_models": [
                creator_tariff_display.price_video_model_metadata({
                    **item,
                    "costs": {
                        str(duration): preset_manager.get_video_cost(
                            item["id"], duration
                        )
                        for duration in item["durations"]
                    },
                    "quality_costs": preset_manager.get_video_quality_costs(
                        item["id"]
                    ),
                    **(
                        {
                            "omni_audio_cost": preset_manager.get_video_cost(
                                resolve_catalog_video_model(item["id"], "audio"), 6
                            ),
                            "omni_character_cost": preset_manager.get_video_cost(
                                resolve_catalog_video_model(item["id"], "character"), 6
                            ),
                        }
                        if item["id"] == "gemini_omni"
                        else {}
                    ),
                }, tariff=tariff)
                for item in VIDEO_MODELS
            ] + (
                [kling4_catalog_entry()]
                if is_admin or public_flag()
                else []
            ) + happywan_entries
    }


def _browser_public_model(item: dict, *, kind: str) -> dict:
    return {
        key: value for key, value in item.items()
        if key in _BROWSER_PUBLIC_FIELDS
    } | {
        "kind": kind,
        "available_in_telegram": True,
        # This is a read-only inventory. Web billing needs a completed
        # shared-account wallet and task cutover, not a forged TG identity.
        "web_generate_enabled": False,
    }


def public_browser_catalog() -> dict:
    """Return public native model options to signed independent browser users.

    Runtime-installed extensions are included from their existing native
    registration. Admin-only Kling4 is not exposed when rollout is disabled.
    Model availability is not authorization to initiate a paid web task.
    """
    from bot.handlers import generation as generation_module
    from bot.handlers import seedance_25_public_release as seedance_public

    native = native_model_metadata(
        tariff="standard", is_admin=False, kling4_public=kling4_public_enabled,
    )
    images = [
        _browser_public_model(entry, kind="image")
        for entry in native["image_models"]
    ]
    videos = [
        _browser_public_model(entry, kind="video")
        for entry in native["video_models"]
    ]
    if getattr(generation_module, "_seedance_25_public_release_installed", False):
        public_entry = seedance_public._public_model_meta(tariff="standard")
        videos = [entry for entry in videos if entry["id"] != public_entry["id"]]
        videos.append(_browser_public_model(public_entry, kind="video"))
    return {
        "catalog_scope": "read_only",
        "web_generate_enabled": False,
        "image_models": images,
        "video_models": videos,
    }
