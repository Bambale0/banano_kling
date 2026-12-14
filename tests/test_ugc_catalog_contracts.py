"""Pinned user contracts. Do not derive expected cases from the live registry."""

import pytest

from bot import miniapp, web_generation
from bot.model_catalog_service import native_model_metadata, public_browser_catalog

IMAGE_OPTIONS = {
    "banana_2_classic": (False, 8),
    "flux_pro": (False, 9),
    "grok_imagine_i2i": (True, 9),
    "nano-banana-2-lite": (False, 8),
    "seedream_5_pro": (False, 5),
    "seedream_edit": (True, 9),
    "wan_27": (False, 9),
}
WAN_MODES = ["text", "imgtxt", "first_last", "video", "edit", "file", "link"]
VIDEO_OPTIONS = {
    "gemini_omni": ([4, 6, 8, 10], ["text", "imgtxt", "video", "audio", "character"]),
    "v26_pro": ([5, 10], ["text", "imgtxt"]),
    "wan_3": ([-1, *range(2, 31)], WAN_MODES),
    "wan_3_prime": ([-1, *range(2, 31)], WAN_MODES),
}


def unique_entry(catalog, model, kind):
    matches = [
        (media, item) for media in ("image", "video")
        for item in catalog[f"{media}_models"] if item["id"] == model
    ]
    assert len(matches) == 1
    assert matches[0][0] == kind
    return matches[0][1]


@pytest.mark.parametrize("model", [*IMAGE_OPTIONS, *VIDEO_OPTIONS])
def test_native_catalog_options(model):
    catalog = native_model_metadata(tariff="standard", is_admin=False)
    if model in IMAGE_OPTIONS:
        item = unique_entry(catalog, model, "image")
        required, limit = IMAGE_OPTIONS[model]
        assert item["requires_reference"] is required
        assert item["max_references"] == limit
        assert "1:1" in item["ratios"]
    else:
        item = unique_entry(catalog, model, "video")
        durations, modes = VIDEO_OPTIONS[model]
        assert item["durations"] == durations
        assert item["supports"] == modes
        assert {"16:9", "9:16"} <= set(item["ratios"])


@pytest.mark.parametrize("model", [*IMAGE_OPTIONS, *VIDEO_OPTIONS])
def test_browser_catalog_projection(model):
    kind = "image" if model in IMAGE_OPTIONS else "video"
    native = native_model_metadata(tariff="standard", is_admin=False)
    source = unique_entry(native, model, kind)
    catalog = public_browser_catalog()
    item = unique_entry(catalog, model, kind)
    assert catalog["catalog_scope"] == "read_only"
    assert catalog["web_generate_enabled"] is False
    assert item["web_generate_enabled"] is False
    assert item["available_in_telegram"] is True
    assert item["kind"] == kind
    assert not {"cost", "costs", "quality_costs", "omni_audio_cost", "omni_character_cost", "telegram_id"}.intersection(item)
    options = ("requires_reference", "max_references") if kind == "image" else ("supports", "durations")
    for key in ("label", "ratios", *options):
        assert item[key] == source[key]


@pytest.mark.parametrize("model", ["gemini_omni_character", "gemini_omni_video"])
def test_omni_mode_round_trip(model):
    mode = model.removeprefix("gemini_omni_")
    catalog = native_model_metadata(tariff="standard", is_admin=False)
    menu = unique_entry(catalog, "gemini_omni", "video")
    assert mode in menu["omni_modes"]
    assert model not in {entry["id"] for entry in catalog["video_models"]}
    assert miniapp._resolve_gemini_omni_model(menu["id"], mode) == model
    assert miniapp._find_video_model_meta(model)["id"] == menu["id"]


@pytest.mark.parametrize("model", ["glow", "seedance_2_fast", "seedance_2_mini", "veo3", "nano_banana_pro"])
def test_non_web_identifier_cannot_start_paid_task(model):
    assert model not in {entry["id"] for entry in web_generation._models()}
    with pytest.raises(ValueError, match="Unknown model in the current Mini App catalog"):
        web_generation._normalize_request({
            "model": model,
            "request_key": "ugc-model-boundary-20261213",
            "prompt": "Synthetic catalog check",
        })
