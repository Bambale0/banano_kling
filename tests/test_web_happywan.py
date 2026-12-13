from unittest.mock import AsyncMock

import pytest
from aiohttp.test_utils import make_mocked_request

from bot import web_auth, web_generation
from bot.services.preset_manager import preset_manager
from bot.shared_accounts import store


@pytest.fixture
def configured_happywan(monkeypatch):
    cfg = preset_manager.get_price_config()
    cfg.setdefault("costs_reference", {}).setdefault("video_models", {})["happywan"] = {
        "public_enabled": True, "billing_rates": {
            "480P": {"output": "1.5"}, "720P": {"output": "2.5"},
            "1080P": {"output": "4"},
        },
    }
    monkeypatch.setattr(preset_manager, "get_price_config", lambda: cfg)
    return cfg


@pytest.fixture
def live_web(monkeypatch, configured_happywan):
    monkeypatch.setattr(web_auth, "_session_account", AsyncMock(return_value="web-owner"))
    monkeypatch.setattr(web_auth, "_valid_browser_origin", lambda request: True)
    monkeypatch.setattr(store, "linked_platforms", AsyncMock(return_value=[]))
    monkeypatch.setattr(web_generation, "_enabled", lambda: True)
    return configured_happywan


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

    async def submit(model, frozen, *, callback_url, persist_input, local_task_id=None):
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


@pytest.mark.asyncio
async def test_same_owned_file_can_fill_both_frame_positions(live_web, monkeypatch):
    from types import SimpleNamespace

    from bot import web_references
    from bot.services import happywan_preview

    asset = "wr_" + "e" * 32
    url = "https://example.test/owned.png"
    item = SimpleNamespace(kind="image", url=url, sha256="d" * 64, path="/test.png",
                           extension=".png", size_bytes=512, width=480, height=640, has_alpha=False)

    async def lookup(account, ids, *, kind, include_path=False):
        assert account == "web-owner" and include_path
        if not ids:
            return []
        assert ids == [asset] and kind == "image"
        return [item]

    monkeypatch.setattr(happywan_preview, "assert_public_url", AsyncMock())
    monkeypatch.setattr(web_references, "owned_reference_media", AsyncMock(side_effect=lookup))
    reserve = AsyncMock(return_value=web_auth._json({"ok": True}, 202))
    monkeypatch.setattr(web_generation, "reserve_web_task", reserve)
    body = _payload(wan_scenario="first_last", prompt="", reference_ids=[asset, asset], expected_price="12.5")
    # Do not mock the legacy owner-URL boundary: it rejects duplicates.
    # HappyWan quote and create both use the same verified ordered recipe.
    quote = await web_generation.quote_generation(_request(body))
    assert quote.status == 200 and '"price": "12.5000"' in quote.text
    reserve.assert_not_awaited()
    assert (await web_generation.create_generation(_request(body))).status == 202
    reserve.assert_awaited_once()
    wire = reserve.await_args.args[1]["happywan_input"]
    assert wire["first_frame_url"] == wire["last_frame_url"] == url
    assert "reference_image_urls" not in wire


@pytest.mark.asyncio
@pytest.mark.parametrize("provider_outcome", ["success", "timeout"])
async def test_real_web_wallet_worker_settles_or_releases_once(
    configured_happywan, monkeypatch, provider_outcome,
):
    import json
    from types import SimpleNamespace

    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    from bot import db as db_backend
    from bot import web_media_delivery, web_wan3
    from bot.services import happywan_transport
    from bot.shared_accounts.wallet import WalletService

    monkeypatch.setenv("WEB_AUTH_PUBLIC_ORIGIN", "https://neuromixbot.com")
    monkeypatch.setattr(web_generation, "_enabled", lambda: True)
    monkeypatch.setattr(web_generation.config, "KIE_AI_API_KEY", "synthetic-token")
    monkeypatch.setattr(web_generation, "_callback_url", lambda key: None)
    normalized_prompts = []

    async def submit(model, frozen, *, callback_url, persist_input, local_task_id=None):
        assert model == "happywan/video" and callback_url is None
        await persist_input(frozen)
        assert frozen["resolution"] == "720P" and frozen["duration"] == -1
        normalized_prompts.append(frozen["prompt"])
        if provider_outcome == "timeout":
            raise TimeoutError("synthetic transport timeout")
        return {"code": 200, "data": {"taskId": "kie-happywan-web-1"}}

    transport = AsyncMock(side_effect=submit)
    monkeypatch.setattr(happywan_transport, "submit_happywan", transport)
    poll = AsyncMock(return_value={"taskId": "kie-happywan-web-1",
                                  "model": "happywan/video", "state": "success",
                                  "resultJson": json.dumps({"resultUrls": ["https://cdn.kie.ai/output.mp4"]})})
    monkeypatch.setattr(web_generation.kie_market_service, "get_task_status", poll)
    archive = AsyncMock(return_value="https://neuromixbot.com/uploads/web_results/test-output.mp4")
    monkeypatch.setattr(web_media_delivery, "archive_web_result", archive)
    inspector = AsyncMock(return_value=3.2)
    monkeypatch.setattr(web_wan3, "inspect_web_wan_output", inspector)

    identity = await web_auth._complete_identity(
        SimpleNamespace(), "yandex", "happywan-worker-" + provider_outcome,
        {"mode": "login", "source": None, "destination": "/login"},
    )
    cookie = identity.cookies["nm_web_session"].value
    owner = await web_auth._session_account(SimpleNamespace(cookies={"nm_web_session": cookie}))
    wallet = WalletService("live")
    await wallet.apply(owner, "credit", "130", "happywan-worker-fixture-credit")
    app = web.Application()
    web_auth.setup_web_auth_routes(app, "/mini-app")
    headers = {"Origin": "https://neuromixbot.com", "Cookie": "nm_web_session=" + cookie}
    root = "/mini-app/api/web-auth/web-generation"
    prompt = "Длинное описание " * 900
    async with TestClient(TestServer(app)) as client:
        body = _payload(duration=-1, prompt=prompt)
        quote = await client.post(root + "/quote", json=body, headers=headers)
        assert quote.status == 200 and (await quote.json())["price"] == "112.5000"
        body["expected_price"] = "112.5000"
        created = await client.post(root + "/create", json=body, headers=headers)
        assert created.status == 202, await created.text()
        task_id = (await created.json())["task_id"]
        repeated = await client.post(root + "/create", json=body, headers=headers)
        assert repeated.status == 200 and (await repeated.json())["task_id"] == task_id
        assert (await wallet.snapshot(owner))["balance"]["reserved"] == "112.5000"

        assert await web_generation.run_worker_tick() == [task_id]
        async with db_backend.connect() as db:
            await db.execute("UPDATE web_generation_tasks SET lease_until_epoch=0 WHERE task_id=?", (task_id,))
            await db.commit()
        assert await web_generation.run_worker_tick() == [task_id]
        assert await web_generation.run_worker_tick() == []
        transport.assert_awaited_once()
        assert normalized_prompts == [prompt.strip()]
        snapshot = await wallet.snapshot(owner)
        assert snapshot["balance"]["reserved"] == "0.0000"
        task_response = await client.get(root + "/task/" + task_id, headers=headers)
        task = (await task_response.json())["task"]
        history = await client.get(root + "/history", headers=headers)
        assert (await history.json())["recent_tasks"][0]["task_id"] == task_id
        if provider_outcome == "success":
            poll.assert_awaited_once()
            archive.assert_awaited_once()
            inspector.assert_awaited_once()
            assert task["status"] == "completed" and task["cost"] == "8.0000"
            assert snapshot["balance"]["available"] == "122.0000"
            assert sum(row["kind"] == "capture" for row in snapshot["entries"]) == 1
        else:
            poll.assert_not_awaited()
            archive.assert_not_awaited()
            inspector.assert_not_awaited()
            assert task["status"] == "failed"
            assert snapshot["balance"]["available"] == "130.0000"
            assert not any(row["kind"] == "capture" for row in snapshot["entries"])
        assert sum(row["kind"] == "release" for row in snapshot["entries"]) == 1


@pytest.mark.asyncio
async def test_native_web_wallet_recovers_timeout_and_captures_once(configured_happywan, monkeypatch):
    from types import SimpleNamespace

    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    from bot import db as db_backend
    from bot import web_wan3
    from bot.services import happywan_neironych as native
    from bot.shared_accounts.wallet import WalletService

    monkeypatch.setenv("NEIRONYCH_API_KEY", "synthetic-token")
    monkeypatch.setenv("WEB_AUTH_PUBLIC_ORIGIN", "https://neuromixbot.com")
    monkeypatch.setattr(web_generation, "_enabled", lambda: True)
    monkeypatch.setattr(web_generation.config, "KIE_AI_API_KEY", "synthetic-token")
    monkeypatch.setattr(web_generation, "_callback_url", lambda key: None)
    monkeypatch.setattr(native, "available", AsyncMock(return_value=True))
    calls = []

    async def request(method, origin, path, **kwargs):
        calls.append(method)
        if method == "POST":
            raise TimeoutError()
        if path.startswith("/api/v1/generations/by-client-request-id/"):
            return 200, {"id": "native-video-1", "client_request_id": path.rsplit("/", 1)[-1],
                         "model_slug": "happywan"}
        assert path == "/v1/videos/native-video-1"
        return 200, {"request_id": "native-video-1", "client_request_id": key, "status": "done"}

    monkeypatch.setattr(native, "_request_json", request)
    kie = AsyncMock()
    monkeypatch.setattr(web_generation.kie_market_service, "_post_json", kie)
    monkeypatch.setattr(web_generation.kie_market_service, "get_task_status", kie)
    archive = AsyncMock(return_value="https://neuromixbot.com/uploads/web_results/native-test.mp4")
    monkeypatch.setattr(native, "archive_web_content", archive)
    monkeypatch.setattr(web_wan3, "inspect_web_wan_output", AsyncMock(return_value=4.0))
    identity = await web_auth._complete_identity(
        SimpleNamespace(), "yandex", "happywan-native-worker",
        {"mode": "login", "source": None, "destination": "/login"},
    )
    cookie = identity.cookies["nm_web_session"].value
    owner = await web_auth._session_account(SimpleNamespace(cookies={"nm_web_session": cookie}))
    wallet = WalletService("live")
    await wallet.apply(owner, "credit", "130", "happywan-native-fixture-credit")
    app = web.Application()
    web_auth.setup_web_auth_routes(app, "/mini-app")
    headers = {"Origin": "https://neuromixbot.com", "Cookie": "nm_web_session=" + cookie}
    root = "/mini-app/api/web-auth/web-generation"
    async with TestClient(TestServer(app)) as client:
        created = await client.post(root + "/create", json=_payload(expected_price="12.5"), headers=headers)
        assert created.status == 202, await created.text()
        task_id = (await created.json())["task_id"]
        key = native.native_id(task_id).removeprefix(native.PREFIX)
        assert await web_generation.run_worker_tick() == [task_id]
        assert (await wallet.snapshot(owner))["balance"]["reserved"] == "12.5000"
        for _ in range(2):
            async with db_backend.connect() as db:
                await db.execute("UPDATE web_generation_tasks SET lease_until_epoch=0 WHERE task_id=?", (task_id,))
                await db.execute("UPDATE happywan_native_operations SET next_attempt_epoch=0 WHERE local_task_id=?", (task_id,))
                await db.commit()
            assert await web_generation.run_worker_tick() == [task_id]
        assert await web_generation.run_worker_tick() == []
        assert calls == ["POST", "GET", "GET"]
        kie.assert_not_awaited()
        archive.assert_awaited_once()
        snapshot = await wallet.snapshot(owner)
        assert snapshot["balance"]["reserved"] == "0.0000"
        assert snapshot["balance"]["available"] == "117.5000"
        assert sum(row["kind"] == "capture" for row in snapshot["entries"]) == 1
        response = await client.get(root + "/task/" + task_id, headers=headers)
        assert (await response.json())["task"]["status"] == "completed"
