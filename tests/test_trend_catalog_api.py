"""HTTP regression checks for the editorial trends catalog."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from bot import database
from bot.browser_auth import trend_prompt_privacy_middleware
from bot.trend_catalog_api import setup_trend_catalog_routes
from tests.test_trend_referral_links import signed_init_data


@pytest.fixture
async def catalog_client():
    app = web.Application(middlewares=[trend_prompt_privacy_middleware])
    app["trend_prompt_privacy_root"] = "/mini-app"
    app["bot"] = SimpleNamespace(
        get_me=AsyncMock(return_value=SimpleNamespace(username="test_bot"))
    )
    setup_trend_catalog_routes(app, "/mini-app")
    async with TestClient(TestServer(app)) as client:
        yield client


async def make_trend(*, kind="image", model="banana_pro"):
    user = await database.get_or_create_user(999999999)
    obj = await database.create_prompt(
        author_id=user.id,
        title="Свечи",
        description="День рождения",
        prompt_text="Private scene of a cake with 37 golden candles",
        model=model,
        category="video" if kind == "video" else "photo",
        is_public=True,
        tags=["trend", "trend-video"] if kind == "video" else ["trend"],
        generation_settings={
            "kind": kind,
            "user_fields": [
                {"key": "Возраст", "label": "Возраст", "original_value": "37"}
            ],
        },
    )
    return await database.approve_prompt(obj["id"])


@pytest.mark.asyncio
async def test_published_trend_is_first_in_selected_folder(catalog_client):
    from bot import trend_catalog

    admin = signed_init_data(999999999)
    viewer = signed_init_data(8311002)
    folder = await trend_catalog.create_category("Видео", "🎬")
    other = await trend_catalog.create_category("Другая папка", "✨")
    a, b = await make_trend(), await make_trend()
    await trend_catalog.set_trend_categories(a["id"], [folder["id"], other["id"]])
    await trend_catalog.set_trend_categories(b["id"], [folder["id"]])
    current = next(cat for cat in await trend_catalog.list_catalog(is_admin=True) if cat["id"] == folder["id"])
    await trend_catalog.replace_category_items(
        folder["id"], [a["id"], b["id"]], revision=current["revision"],
    )
    # The creation flow first saves the trend, then invokes this admin endpoint
    # to place it into the selected folder and refreshes the showcase.
    new = await make_trend(kind="video", model="happywan_prime")
    payload = {
        "init_data": admin, "op": "set_trend_categories",
        "trend_id": new["id"], "category_ids": [folder["id"]],
    }
    # Placement/replay must never alter the source prompt or generation recipe.
    before = await database.get_prompt_by_id(new["id"])
    other_before = next(cat for cat in await trend_catalog.list_catalog(is_admin=True) if cat["id"] == other["id"])
    revision = None
    for _ in range(2):
        assigned = await catalog_client.post(
            "/mini-app/api/admin/trends/categories", json=payload,
        )
        assert assigned.status == 200, await assigned.text()
        refreshed = next(cat for cat in await trend_catalog.list_catalog(is_admin=True) if cat["id"] == folder["id"])
        if revision is not None:
            assert refreshed["revision"] == revision
        revision = refreshed["revision"]
    after = await database.get_prompt_by_id(new["id"])
    assert after == before
    other_after = next(cat for cat in await trend_catalog.list_catalog(is_admin=True) if cat["id"] == other["id"])
    assert other_after == other_before
    response = await catalog_client.post(
        "/mini-app/api/trends/catalog", json={"init_data": viewer},
    )
    assert response.status == 200
    categories = {cat["id"]: cat for cat in (await response.json())["categories"]}
    assert [card["id"] for card in categories[folder["id"]]["items"]] == [
        new["id"], a["id"], b["id"],
    ]
    assert [card["id"] for card in categories[other["id"]]["items"]] == [a["id"]]


@pytest.mark.asyncio
async def test_catalog_viewer_privacy_and_admin_access(catalog_client):
    await make_trend()
    denied = await catalog_client.post("/mini-app/api/trends/catalog", json={})
    assert denied.status in {400, 401, 403}

    user = signed_init_data(8311001)
    denied_admin = await catalog_client.post(
        "/mini-app/api/admin/trends/categories",
        json={"init_data": user, "op": "create", "title": "Secret", "emoji": "🎂"},
    )
    assert denied_admin.status == 403

    visible = await catalog_client.post(
        "/mini-app/api/trends/catalog", json={"init_data": user}
    )
    assert visible.status == 200
    catalog = (await visible.json())["categories"]
    assert catalog[0]["id"] == "unassigned"
    card = catalog[0]["items"][0]
    assert card["prompt_text"] == ""
    assert card["model"] is None
    assert "Private scene" not in str(catalog)
    assert "original_value" not in str(catalog)
    assert visible.headers["Cache-Control"] == "no-store"


@pytest.mark.asyncio
async def test_admin_create_hide_conflict_and_delete_preserves_trend(catalog_client):
    prompt = await make_trend()
    admin = signed_init_data(999999999)
    viewer = signed_init_data(8311002)

    create = await catalog_client.post(
        "/mini-app/api/admin/trends/categories",
        json={
            "init_data": admin,
            "op": "create",
            "title": "День рождения",
            "emoji": "🎂",
        },
    )
    assert create.status == 200, await create.text()
    category = (await create.json())["result"]

    assign = await catalog_client.post(
        "/mini-app/api/admin/trends/categories",
        json={
            "init_data": admin,
            "op": "set_trend_categories",
            "trend_id": prompt["id"],
            "category_ids": [category["id"]],
        },
    )
    assert assign.status == 200
    result = await catalog_client.post(
        "/mini-app/api/trends/catalog", json={"init_data": viewer}
    )
    current = (await result.json())["categories"][0]
    assert current["items"][0]["id"] == prompt["id"]

    hide = await catalog_client.post(
        "/mini-app/api/admin/trends/categories",
        json={
            "init_data": admin,
            "op": "update",
            "category_id": category["id"],
            "revision": current["revision"],
            "is_visible": False,
        },
    )
    assert hide.status == 200, await hide.text()
    hidden = (await hide.json())["result"]
    result = await catalog_client.post(
        "/mini-app/api/trends/catalog", json={"init_data": viewer}
    )
    assert (await result.json())["categories"] == []
    direct = await catalog_client.post(
        "/mini-app/api/trends/category",
        json={"init_data": viewer, "category_id": category["id"]},
    )
    assert direct.status == 404
    stale = await catalog_client.post(
        "/mini-app/api/admin/trends/categories",
        json={
            "init_data": admin,
            "op": "update",
            "category_id": category["id"],
            "revision": category["revision"],
            "is_visible": True,
        },
    )
    assert stale.status == 409

    delete = await catalog_client.post(
        "/mini-app/api/admin/trends/categories",
        json={
            "init_data": admin,
            "op": "delete",
            "category_id": category["id"],
            "revision": hidden["revision"],
        },
    )
    assert delete.status == 200
    result = await catalog_client.post(
        "/mini-app/api/trends/catalog", json={"init_data": viewer}
    )
    assert (await result.json())["categories"][0]["items"][0]["id"] == prompt["id"]


@pytest.mark.asyncio
async def test_legacy_api_sanitizes_viewer_response_even_with_valid_auth():
    item = await make_trend()
    app = web.Application(middlewares=[trend_prompt_privacy_middleware])
    app["trend_prompt_privacy_root"] = "/mini-app"

    async def raw(_request):
        return web.json_response(
            {"ok": True, "prompt": await database.get_prompt_by_id(item["id"])}
        )

    app.router.add_get("/api/v1/prompts/1", raw)
    async with TestClient(TestServer(app)) as client:
        response = await client.get(
            "/api/v1/prompts/1",
            headers={"X-Telegram-Init-Data": signed_init_data(8311003)},
        )
        assert response.status == 200
        data = (await response.json())["prompt"]
        assert data["prompt_text"] == ""
        assert data["model"] is None
        assert "original_value" not in str(data)


@pytest.fixture(autouse=True)
async def isolated_trend_metrics_database(isolated_database, monkeypatch):
    """Avoid frozen legacy metrics DB paths when the whole suite is collected.

    Global handler installers run during collection of other modules; each
    catalog test receives its own SQLite database via isolated_database.
    """
    from bot.handlers import trend_success_compat

    monkeypatch.setattr(trend_success_compat, "DATABASE_PATH", database.DATABASE_PATH)
    monkeypatch.setattr(trend_success_compat, "_SCHEMA_READY", False)


@pytest.mark.asyncio
async def test_required_channel_denial_is_actionable_for_catalog(
    catalog_client, monkeypatch
):
    from bot import trend_catalog_api

    async def no_subscription(request, payload):
        raise PermissionError(
            "Подпишитесь на @fixture_channel, чтобы пользоваться ботом."
        )

    monkeypatch.setattr(trend_catalog_api, "_context", no_subscription)
    response = await catalog_client.post(
        "/mini-app/api/trends/catalog",
        json={"init_data": signed_init_data(8311099)},
    )
    assert response.status == 403
    body = await response.json()
    assert body["code"] == "catalog_auth_error"
    assert "@fixture_channel" in body["error"]


@pytest.mark.asyncio
async def test_legacy_get_preserves_signed_admin_prompt_but_redacts_viewer():
    item = await make_trend()
    app = web.Application(middlewares=[trend_prompt_privacy_middleware])
    app["trend_prompt_privacy_root"] = "/mini-app"

    async def raw(_request):
        from bot.handlers.trend_success_compat import _public_counter_description

        prompt = await database.get_prompt_by_id(item["id"])
        return web.json_response({"ok": True, "prompt": _public_counter_description(prompt, 7)})

    app.router.add_get("/api/v1/prompts/1", raw)
    async with TestClient(TestServer(app)) as client:
        admin = await client.get(
            "/api/v1/prompts/1",
            headers={"X-Telegram-Init-Data": signed_init_data(999999999)},
        )
        assert admin.status == 200
        admin_prompt = (await admin.json())["prompt"]
        assert admin_prompt["prompt_text"].startswith("Private scene")
        assert admin_prompt["successful_runs_count"] == 7
        assert admin_prompt["description"].startswith("✅ Успешных запусков: 7")
        viewer = await client.get(
            "/api/v1/prompts/1",
            headers={"X-Telegram-Init-Data": signed_init_data(8311098)},
        )
        assert viewer.status == 200
        public_prompt = (await viewer.json())["prompt"]
        assert public_prompt["prompt_text"] == ""
        assert "successful_runs_count" not in public_prompt
        assert "uses_count" not in public_prompt
        assert public_prompt["description"] == "День рождения"


@pytest.mark.asyncio
async def test_history_requires_admin_and_records_authenticated_actor(catalog_client):
    administrator = signed_init_data(999999999)
    ordinary = signed_init_data(8311170)
    created = await catalog_client.post(
        "/mini-app/api/admin/trends/categories",
        json={
            "init_data": administrator,
            "op": "create",
            "title": "Фото",
            "emoji": "📸",
        },
    )
    assert created.status == 200
    viewer = await catalog_client.post(
        "/mini-app/api/admin/trends/categories",
        json={"init_data": ordinary, "op": "history"},
    )
    assert viewer.status == 403
    response = await catalog_client.post(
        "/mini-app/api/admin/trends/categories",
        json={"init_data": administrator, "op": "history", "limit": 20},
    )
    assert response.status == 200
    assert response.headers["Cache-Control"] == "no-store"
    events = (await response.json())["result"]
    assert len(events) == 1
    assert events[0]["action"] == "create"
    assert events[0]["actor_telegram_id"] == 999999999
    assert events[0]["before"] is None
    assert events[0]["after"]["title"] == "Фото"


@pytest.mark.asyncio
@pytest.mark.parametrize("actor_id,is_admin", [(999999999, True), (8311004, False)])
async def test_signed_catalog_repeat_counts_require_admin(catalog_client, actor_id, is_admin):
    from bot import db as db_backend
    from bot.handlers import trend_success_compat

    trend = await make_trend()
    owner = await database.get_or_create_user(999999999)
    await trend_success_compat.ensure_trend_generation_run_schema()
    async with db_backend.connect(database.DATABASE_PATH) as db:
        for task_id, status in (("success_signed_test", "completed"), ("failed_signed_test", "failed")):
            await db.execute(
                "INSERT INTO generation_tasks (user_id, telegram_id, task_id, type, preset_id, status) "
                "VALUES (?, ?, ?, 'image', 'banana_pro', ?)",
                (owner.id, owner.telegram_id, task_id, status),
            )
        await db.commit()
    await trend_success_compat.register_trend_generation_run(
        task_id="success_signed_test", trend_id=trend["id"], user_id=owner.id,
    )
    await trend_success_compat.register_trend_generation_run(
        task_id="failed_signed_test", trend_id=trend["id"], user_id=owner.id,
    )
    viewer = signed_init_data(actor_id)
    # A client-provided role never grants administrator statistics.
    response = await catalog_client.post("/mini-app/api/trends/catalog", json={"init_data": viewer, "is_admin": True})
    assert response.status == 200, await response.text()
    item = (await response.json())["categories"][0]["items"][0]
    if is_admin:
        assert item["successful_runs_count"] == 1
    else:
        assert "successful_runs_count" not in item
        assert "uses_count" not in item
    assert "success_signed_test" not in str(item)
    assert "failed_signed_test" not in str(item)
    page = await catalog_client.post(
        "/mini-app/api/trends/category",
        json={"init_data": viewer, "category_id": "unassigned", "is_admin": True},
    )
    assert page.status == 200
    page_item = (await page.json())["items"][0]
    if is_admin:
        assert page_item["successful_runs_count"] == 1
    else:
        assert "successful_runs_count" not in page_item
        assert "uses_count" not in page_item
    assert response.headers["Cache-Control"] == page.headers["Cache-Control"] == "no-store"


@pytest.mark.asyncio
@pytest.mark.parametrize("actor_id,is_admin", [(999999999, True), (8311004, False)])
async def test_shared_prompt_detail_keeps_stats_only_for_signed_admin(actor_id, is_admin):
    from bot.handlers.trend_success_compat import _public_counter_description

    item = await make_trend()
    app = web.Application(middlewares=[trend_prompt_privacy_middleware])
    app["trend_prompt_privacy_root"] = "/mini-app"

    async def raw(_request):
        prompt = await database.get_prompt_by_id(item["id"])
        return web.json_response({"ok": True, "prompt": _public_counter_description(prompt, 7)})

    app.router.add_post("/mini-app/api/prompts/detail", raw)
    async with TestClient(TestServer(app)) as client:
        response = await client.post("/mini-app/api/prompts/detail", json={
            "init_data": signed_init_data(actor_id), "start_param_fallback": f"prompt_{item['id']}",
            "is_admin": True,
        })
        assert response.status == 200
        prompt = (await response.json())["prompt"]
        assert prompt["prompt_text"] == ""  # Shared recipes remain private even for admin.
        if is_admin:
            assert prompt["successful_runs_count"] == 7
        else:
            assert "successful_runs_count" not in prompt
            assert "uses_count" not in prompt
            assert prompt["description"] == "День рождения"


@pytest.mark.asyncio
async def test_catalog_cache_coalesces_concurrent_reads_and_invalidates_after_edit(monkeypatch):
    import asyncio

    from bot import trend_catalog_api

    builds = 0
    async def build(**kwargs):
        nonlocal builds
        builds += 1
        await asyncio.sleep(0.02)
        return [{"id": builds, "items": [], "is_visible": True}]

    monkeypatch.setattr(trend_catalog_api.trend_catalog, "list_catalog", build)
    cache = trend_catalog_api.TrendCatalogReadCache(ttl_seconds=30)
    values = await asyncio.gather(*[
        cache.get(is_admin=False, tariff="standard", limit=6) for _ in range(12)
    ])
    assert builds == 1
    assert all(value[0]["id"] == 1 for value in values)
    cache.invalidate()
    next_value = await cache.get(is_admin=False, tariff="standard", limit=6)
    assert next_value[0]["id"] == 2
    assert builds == 2
    await cache.get(is_admin=True, tariff="standard", limit=6)
    await cache.get(is_admin=False, tariff="creator", limit=6)
    assert builds == 4


@pytest.mark.asyncio
async def test_catalog_cache_disabled_by_zero_ttl(monkeypatch):
    from bot import trend_catalog_api
    builds = 0
    async def build(**kwargs):
        nonlocal builds
        builds += 1
        return [{"id": builds}]

    monkeypatch.setattr(trend_catalog_api.trend_catalog, "list_catalog", build)
    cache = trend_catalog_api.TrendCatalogReadCache(ttl_seconds=0)
    assert (await cache.get(is_admin=False, tariff="standard", limit=6))[0]["id"] == 1
    assert (await cache.get(is_admin=False, tariff="standard", limit=6))[0]["id"] == 2


@pytest.mark.asyncio
async def test_admin_refresh_bypasses_hot_catalog_but_viewer_cannot_invalidate(
    catalog_client, monkeypatch,
):
    from bot import trend_catalog

    calls = 0

    async def catalog(**kwargs):
        nonlocal calls
        calls += 1
        return []

    monkeypatch.setattr(trend_catalog, "list_catalog", catalog)
    admin = signed_init_data(999999999)
    viewer = signed_init_data(8311004)
    path = "/mini-app/api/trends/catalog"
    for _ in range(2):
        response = await catalog_client.post(path, json={"init_data": admin})
        assert response.status == 200
    assert calls == 1

    response = await catalog_client.post(path, json={
        "init_data": admin, "force_refresh": True,
    })
    assert response.status == 200 and calls == 2

    for _ in range(2):
        response = await catalog_client.post(path, json={
            "init_data": viewer, "force_refresh": True,
        })
        assert response.status == 200
    assert calls == 3


@pytest.mark.asyncio
async def test_slow_catalog_variant_does_not_block_another(catalog_client, monkeypatch):
    import asyncio

    from bot import trend_catalog

    admin_started = asyncio.Event()
    release_admin = asyncio.Event()

    async def build(*, is_admin, **kwargs):
        if is_admin:
            admin_started.set()
            await release_admin.wait()
        return []

    monkeypatch.setattr(trend_catalog, "list_catalog", build)
    path = "/mini-app/api/trends/catalog"
    admin = asyncio.create_task(catalog_client.post(
        path, json={"init_data": signed_init_data(999999999)},
    ))
    try:
        await asyncio.wait_for(admin_started.wait(), timeout=2)
        viewer = await asyncio.wait_for(catalog_client.post(
            path, json={"init_data": signed_init_data(8311005)},
        ), timeout=1)
        assert viewer.status == 200
        assert await viewer.json() == {"ok": True, "categories": []}
    finally:
        release_admin.set()
        assert (await asyncio.wait_for(admin, timeout=2)).status == 200
