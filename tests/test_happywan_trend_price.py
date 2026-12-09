from copy import deepcopy

import pytest

from bot import creator_tariff, creator_tariff_membership, trend_api, trend_catalog_api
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


@pytest.mark.parametrize(("tariff", "expected"), [("standard", 40), ("creator", 16), ("admin", 40)])
def test_happywan_card_uses_authenticated_profile(prices, tariff, expected):
    trend = card()
    priced = with_trend_repeat_cost(trend, tariff=tariff)
    assert priced["repeat_cost"] == expected
    assert estimate_trend_repeat_cost(trend, tariff=tariff) == (0 if tariff == "admin" else expected)
    assert "repeat_price_hint" not in priced
    public = sanitize_prompt_for_public(priced)
    assert public["repeat_cost"] == expected
    assert "billing_rates" not in str(public)
    assert "happywan_rates" not in str(public)


def test_happywan_creator_falls_back_to_configured_standard_not_generic(prices):
    prices["creator_tariff"]["enabled"] = False
    assert with_trend_repeat_cost(card(), tariff="creator")["repeat_cost"] == 40


@pytest.mark.parametrize("role", ["standard", "creator", "admin", "admin:creator"])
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

@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("effective", "membership", "enabled", "expected", "checked"),
    [
        ("standard", True, True, 40, False),
        ("creator", False, True, 16, False),
        ("admin", True, True, 16, True),
        ("admin", False, True, 40, True),
        ("admin", OSError("lookup failed"), True, 40, True),
        ("admin", False, False, 40, False),
    ],
)
async def test_display_underlying_role_is_read_only_and_falls_back(
    prices, monkeypatch, effective, membership, enabled, expected, checked,
):
    calls = []

    async def effective_role(actor):
        return effective

    async def creator_member(actor):
        calls.append(actor)
        if isinstance(membership, Exception):
            raise membership
        return membership

    monkeypatch.setattr(creator_tariff, "get_actor_tariff", effective_role)
    monkeypatch.setattr(creator_tariff, "creator_tariff_status", lambda: {"enabled": enabled, "configured": True})
    monkeypatch.setattr(creator_tariff_membership, "get_creator_tariff_membership", creator_member)
    profile = await trend_api.get_trend_display_tariff(7)
    assert bool(calls) is checked
    assert with_trend_repeat_cost(card(), tariff=profile)["repeat_cost"] == expected
    assert await creator_tariff.get_actor_tariff(7) == effective


@pytest.mark.asyncio
async def test_admin_creator_catalog_cache_does_not_replace_other_viewer_prices(prices, monkeypatch):
    misses = []

    async def list_catalog(*, is_admin, tariff, per_category):
        misses.append((is_admin, tariff))
        return [with_trend_repeat_cost(card(), tariff=tariff)]

    monkeypatch.setattr(trend_catalog_api.trend_catalog, "list_catalog", list_catalog)
    cache = trend_catalog_api.TrendCatalogReadCache(ttl_seconds=60)
    for is_admin, tariff, expected in (
        (True, "admin", 40), (True, "admin:creator", 16),
        (False, "creator", 16), (False, "standard", 40),
        (True, "admin", 40),
    ):
        (price_card,) = await cache.get(is_admin=is_admin, tariff=tariff, limit=6)
        assert price_card["repeat_cost"] == expected
    assert len(misses) == 4


def test_admin_creator_wan_does_not_change_its_existing_floor(prices, monkeypatch):
    monkeypatch.setattr(preset_manager, "get_video_quality_costs", lambda model: {"720p": 3})
    trend = card(model="wan_3", media=("video",))
    assert with_trend_repeat_cost(trend, tariff="admin:creator") == with_trend_repeat_cost(trend, tariff="admin")

@pytest.mark.asyncio
async def test_real_memberships_keep_billing_and_role_separate(prices, monkeypatch):
    from bot import database
    from bot.config import config

    admin, paying_creator, ordinary = 7_000_001, 7_000_002, 7_000_003
    monkeypatch.setattr(config, "is_admin", lambda telegram_id: telegram_id == admin)
    monkeypatch.setattr(creator_tariff, "creator_tariff_status", lambda: {"enabled": True, "configured": True})
    for actor in (admin, paying_creator, ordinary):
        await database.get_or_create_user(actor)

    await creator_tariff_membership.set_creator_tariff_membership(admin, paying_creator, True)
    expected = ((admin, "admin", 40), (paying_creator, "creator", 16), (ordinary, "standard", 40))
    for actor, billing_role, amount in expected:
        assert await creator_tariff.get_actor_tariff(actor) == billing_role
        display = await trend_api.get_trend_display_tariff(actor)
        assert with_trend_repeat_cost(card(), tariff=display)["repeat_cost"] == amount

    await creator_tariff_membership.set_creator_tariff_membership(admin, admin, True)
    assert await creator_tariff.get_actor_tariff(admin) == "admin"
    display = await trend_api.get_trend_display_tariff(admin)
    assert with_trend_repeat_cost(card(), tariff=display)["repeat_cost"] == 16
