from copy import deepcopy

import pytest

from bot.services.preset_manager import preset_manager
from bot.trend_api import estimate_trend_repeat_cost, with_trend_repeat_cost
from bot.trend_visibility import sanitize_prompt_for_public


@pytest.fixture
def prices(monkeypatch):
    cfg = {
        "costs_reference": {
            "video_models": {
                "happywan": {
                    "public_enabled": True,
                    "billing_rates": {k: {"output": "5"} for k in ("480P", "720P", "1080P")},
                },
                "happywan_prime": {
                    "public_enabled": False,
                    "billing_rates": {"720P": {"output": "8", "input": "3"}},
                },
            },
        },
        "creator_tariff": {
            "enabled": True,
            "happywan_rates": {"happywan": {"720P": {"output": "2"}}},
        },
    }
    monkeypatch.setattr(preset_manager, "get_price_config", lambda: deepcopy(cfg))
    return cfg


def card(model="happywan", duration=8, resolution="720P", media=("image",)):
    return {
        "id": 2907,
        "title": "Цветок",
        "model": model,
        "generation_settings": {
            "kind": "video",
            "model": model,
            "wan3_recipe_version": 1,
            "resolution": resolution,
            "duration": duration,
            "reference_slots": [{"media_type": item} for item in media],
        },
    }


@pytest.mark.parametrize(("tariff", "expected"), [("standard", 40), ("creator", 16), ("admin", 0)])
def test_happywan_card_uses_authenticated_profile(prices, tariff, expected):
    trend = card()
    priced = with_trend_repeat_cost(trend, tariff=tariff)
    assert priced["repeat_cost"] == expected
    assert estimate_trend_repeat_cost(trend, tariff=tariff) == expected
    assert "repeat_price_hint" not in priced
    public = sanitize_prompt_for_public(priced)
    assert public["repeat_cost"] == expected
    assert "billing_rates" not in str(public)
    assert "happywan_rates" not in str(public)


def test_happywan_creator_falls_back_to_configured_standard_not_generic(prices):
    prices["creator_tariff"]["enabled"] = False
    assert with_trend_repeat_cost(card(), tariff="creator")["repeat_cost"] == 40


@pytest.mark.parametrize("role", ["standard", "creator"])
def test_happywan_prime_preview_does_not_show_public_price(prices, role):
    trend = card(model="happywan_prime")
    trend["repeat_cost"] = 8
    trend["repeat_price_hint"] = {"kind": "from", "amount": 8}
    priced = with_trend_repeat_cost(trend, tariff=role)
    assert priced["repeat_cost"] is None
    assert "repeat_price_hint" not in priced


@pytest.mark.parametrize("media", [("video",), ("image", "video"), ("audio", "video")])
def test_video_ref_fixed_output_shows_a_floor_for_happywan(prices, media):
    priced = with_trend_repeat_cost(card(media=media), tariff="creator")
    assert priced["repeat_cost"] is None
    assert priced["repeat_price_hint"] == {"amount": 16, "kind": "from"}


def test_price_without_video_is_exact_even_with_audio(prices):
    assert with_trend_repeat_cost(card(media=("audio",)))["repeat_cost"] == 40


def test_auto_output_reserve_distinguishes_unmeasured_video(prices):
    exact = with_trend_repeat_cost(card(duration=-1))
    pending = with_trend_repeat_cost(card(duration=-1, media=("video",)))
    assert exact["repeat_cost"] is None
    assert exact["repeat_price_hint"] == {"amount": 225, "kind": "reserve"}
    assert pending["repeat_cost"] is None
    assert "repeat_price_hint" not in pending


@pytest.mark.parametrize("field", ["reference_slots", "wan3_recipe_version", "resolution", "duration"])
def test_missing_curated_metadata_never_falls_back_to_generic_price(prices, field):
    trend = card()
    trend["generation_settings"].pop(field)
    priced = with_trend_repeat_cost(trend)
    assert priced["repeat_cost"] is None
    assert "repeat_price_hint" not in priced


def test_active_prime_fixed_output_price_does_not_guess_video_input(prices):
    config = prices["costs_reference"]["video_models"]["happywan_prime"]
    config["public_enabled"] = True
    config["billing_rates"] = {k: {"output": "8", "input": "3"} for k in ("480P", "720P", "1080P")}
    priced = with_trend_repeat_cost(card(model="happywan_prime", media=("video",)))
    assert priced["repeat_cost"] is None
    assert priced["repeat_price_hint"] == {"amount": 64, "kind": "from"}


def test_unrelated_wan_still_uses_its_own_floor(prices, monkeypatch):
    monkeypatch.setattr(preset_manager, "get_video_quality_costs", lambda model: {"720p": 3})
    priced = with_trend_repeat_cost(card(model="wan_3", media=("video",)))
    assert priced["repeat_cost"] is None
    assert priced["repeat_price_hint"] == {"amount": 24, "kind": "from"}
