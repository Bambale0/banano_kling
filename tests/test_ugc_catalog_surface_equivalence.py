"""Preserve existing product options when using canonical technical bounds."""

import json
from pathlib import Path

import pytest

from bot.model_catalog_service import (
    VIDEO_MODELS,
    public_browser_catalog,
    resolve_catalog_video_model,
)


def test_native_video_cards_match_deployed_baseline():
    fixture = Path(__file__).with_name("ugc_video_catalog_396f1df8.json")
    assert list(VIDEO_MODELS) == json.loads(fixture.read_text(encoding="utf-8"))


def test_browser_catalog_does_not_export_native_prices_or_paid_access():
    catalog = public_browser_catalog()
    assert catalog["web_generate_enabled"] is False
    public = {card["id"]: card for card in catalog["video_models"]}
    for native in VIDEO_MODELS:
        card = public[native["id"]]
        for key in ("durations", "ratios", "supports"):
            assert card[key] == native[key]
        for key in ("costs", "quality_costs", "omni_audio_cost", "omni_character_cost"):
            assert key not in card
        assert card["web_generate_enabled"] is False


@pytest.mark.parametrize(
    ("model", "scenario", "expected"),
    [
        ("gemini_omni", "audio", "gemini_omni_audio"),
        ("gemini_omni", "character", "gemini_omni_character"),
        ("gemini_omni", "imgtxt", "gemini_omni_video"),
        ("gemini_omni_audio", "video", "gemini_omni_audio"),
        ("grok_imagine", "audio", "grok_imagine"),
    ],
)
def test_product_card_resolution_preserves_existing_routes(model, scenario, expected):
    assert resolve_catalog_video_model(model, scenario) == expected
