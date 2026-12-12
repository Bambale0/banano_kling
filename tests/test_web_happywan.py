from unittest.mock import AsyncMock

import pytest
from aiohttp.test_utils import make_mocked_request

from bot import web_auth, web_generation
from bot.shared_accounts import store
from bot.services.preset_manager import preset_manager


@pytest.fixture
def live_web(monkeypatch):
    cfg = preset_manager.get_price_config()
    cfg.setdefault("costs_reference", {}).setdefault("video_models", {})["happywan"] = {
        "public_enabled": True, "billing_rates": {
            "480P": {"output": "1.5"}, "720P": {"output": "2.5"},
            "1080P": {"output": "4"},
        },
    }
    monkeypatch.setattr(preset_manager, "get_price_config", lambda: cfg)
    monkeypatch.setattr(web_auth, "_session_account", AsyncMock(return_value="web-owner"))
    monkeypatch.setattr(web_auth, "_valid_browser_origin", lambda request: True)
    monkeypatch.setattr(store, "linked_platforms", AsyncMock(return_value=[]))
    monkeypatch.setattr(web_generation, "_enabled", lambda: True)
    return cfg


@pytest.mark.asyncio
async def test_public_web_catalog_lists_happywan_but_not_prime(live_web):
    import json

    response = await web_generation.model_catalog(make_mocked_request("GET", "/models"))
    listing = {entry["id"]: entry for entry in json.loads(response.text)["models"]}
    entry = listing["happywan"]
    assert entry["enabled"]
    assert entry["supported_modes"] == ["reference", "text", "first_frame", "first_last", "edit", "extend"]
    assert {-1, 2, 45} <= set(entry["durations"])
    assert "happywan_prime" not in listing


def _request(payload):
    from types import SimpleNamespace

    return SimpleNamespace(content_length=1000, json=AsyncMock(return_value=payload))


def _payload(**fields):
    return {"model": "happywan", "prompt": "Synthetic video",
            "duration": 5, "quality": "720P", "wan_scenario": "text",
            "request_key": "test-happywan-web-request", **fields}


@pytest.mark.asyncio
async def test_exact_quote_uses_owned_video_seconds_and_rejects_stale_price(live_web, monkeypatch):
    import json
    from types import SimpleNamespace

    from bot import web_references
    from bot.services import happywan_preview

    owned_id = "wr_" + "1" * 32
    reference_url = "https://example.test/owned.mp4"

    async def lookup(account, ids, *, kind, include_path=False):
        assert account == "web-owner" and include_path
        if not ids:
            return []
        assert kind == "video"
        if ids != [owned_id]:
            raise PermissionError("Foreign media")
        return [SimpleNamespace(kind="video", url=reference_url, sha256="d" * 64,
                                path="/fixture/owned.mp4", extension=".mp4", size_bytes=512,
                                width=480, height=640, has_alpha=False, duration_seconds=3.0)]

    new = AsyncMock(return_value=True)
    owned_media = AsyncMock(side_effect=lookup)
    monkeypatch.setattr(happywan_preview, "assert_public_url", new)
    monkeypatch.setattr(web_references, "owned_reference_media", owned_media)
    monkeypatch.setattr(web_references, "owned_reference_urls", AsyncMock(return_value=[]))
    reserve = AsyncMock(return_value=web_auth._json({"ok": True}, 202))
    monkeypatch.setattr(web_generation, "reserve_web_task", reserve)
    body = _payload(wan_scenario="reference", video_reference_ids=[owned_id], happywan_audio=False)
    quote = await web_generation.quote_generation(_request(body))
    assert quote.status == 200 and json.loads(quote.text)["price"] == "20.0000"
    assert (await web_generation.create_generation(_request(body))).status == 400
    assert (await web_generation.create_generation(_request({**body, "expected_price": "19"}))).status == 409
    assert reserve.await_count == 0
    assert (await web_generation.create_generation(_request({**body, "expected_price": "20"}))).status == 202
    reserve.assert_awaited_once()
    (_account, normalized, amount, units), _ = reserve.await_args
    assert normalized["happywan_input"]["reference_video_urls"] == [reference_url]
    assert normalized["happywan_input"]["audio"] is False
    assert amount == "20.0000" and units > 0
    bad = {**body, "video_reference_ids": ["wr_" + "2" * 32], "expected_price": "20"}
    assert (await web_generation.create_generation(_request(bad))).status == 403
    assert reserve.await_count == 1


@pytest.mark.asyncio
async def test_duration_and_flags_are_checked_before_reserve(live_web, monkeypatch):
    import json
    from bot import web_references
    from bot.web_happywan import settle

    monkeypatch.setattr(web_references, "owned_reference_media", AsyncMock(return_value=[]))
    monkeypatch.setattr(web_references, "owned_reference_urls", AsyncMock(return_value=[]))
    for duration, price in ((2, "5.0000"), (45, "112.5000"), (-1, "112.5000")):
        response = await web_generation.quote_generation(_request(_payload(duration=duration)))
        assert response.status == 200 and json.loads(response.text)["price"] == price
    for invalid in (_payload(duration=1), _payload(duration=46), _payload(happywan_audio="off"),
                    _payload(model="happywan_prime"), _payload(reference_urls=["https://other.invalid/ref"])):
        assert (await web_generation.quote_generation(_request(invalid))).status == 400
    from bot.web_happywan import prepare

    auto = web_generation._normalize_request(_payload(duration=-1))
    fixed = web_generation._normalize_request(_payload(duration=5))
    assert await prepare("web-owner", auto) == "112.5000"
    assert await prepare("web-owner", fixed) == "12.5000"
    assert settle(auto, 3.2, "112.5") == "8.0000"
    assert settle(fixed, 3.2, "12.5") == "12.5000"


@pytest.mark.asyncio
async def test_worker_accepts_nested_provider_id_and_checks_status_binding(live_web, monkeypatch):
    import time
    from bot.services import happywan_transport

    payload = web_generation._normalize_request(_payload())
    payload["happywan_input"] = {"prompt": "Frozen owned request"}
    current = [None] * 12
    current[4], current[5], current[11] = "pending", "submitting", int(time.time()) + 20
    monkeypatch.setattr(web_generation, "_task_row", AsyncMock(return_value=current))
    monkeypatch.setattr(web_generation, "_callback_url", lambda _key: None)

    async def submit(model, frozen, *, callback_url, persist_input):
        assert model == "happywan/video" and frozen == payload["happywan_input"]
        await persist_input(frozen)
        return {"code": 200, "data": {"taskId": "provider-1"}}

    transport = AsyncMock(side_effect=submit)
    monkeypatch.setattr(happywan_transport, "submit_happywan", transport)
    assert await web_generation._submit_to_provider("web-fake", payload) == ("provider-1", False)
    transport.assert_awaited_once()

    get = AsyncMock(return_value={"taskId": "other", "state": "success"})
    monkeypatch.setattr(web_generation.kie_market_service, "get_task_status", get)
    assert await web_generation._provider_check("web-fake", "provider-1", "happywan") == ("pending", None)
    get.return_value = {"taskId": "provider-1", "model": "happywan/video-prime", "state": "success"}
    assert await web_generation._provider_check("web-fake", "provider-1", "happywan") == ("pending", None)
