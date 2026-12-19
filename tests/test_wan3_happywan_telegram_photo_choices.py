import pytest

from bot.handlers.wan3_prime import (
    _draft_from_repeat_plan,
    build_wan3_payload,
    dashboard_keyboard,
    validate_wan3_draft,
)


def plan():
    return {
        "recipe": {"model": "happywan", "scenario": "reference", "duration": 8},
        "trend_id": 25,
        "repeat_plan_hash": "published-catalog",
        "slots": [
            {"key": "image:0", "index": 0, "kind": "image", "role": "reference", "binding": "upload"},
            {"key": "image:1", "index": 1, "kind": "image", "role": "reference", "binding": "choice",
             "choice_key": "clothes"},
        ],
        "repeat_user_fields": [{"key": "clothes", "label": "Одежда", "allow_custom_image": True,
                                "image_choices": [{"id": "coat", "label": "Пальто", "image_url": "https://test/coat"}]}],
    }


def test_dashboard_opens_the_published_photo_group_in_exact_slot_and_requires_selection():
    draft = _draft_from_repeat_plan(plan())
    texts = [button.text for row in dashboard_keyboard(draft).inline_keyboard for button in row]
    assert any("Фото 2" in text and "Одежда" in text for text in texts)
    draft.repeat_replacements["image:0"] = "https://test/person"
    with pytest.raises(ValueError, match="Выберите фото"):
        validate_wan3_draft(draft)
    restored = _draft_from_repeat_plan(plan(), {
        "repeat_replacements": {"image:0": "https://test/person"},
        "repeat_user_values": {"clothes": "coat"},
    })
    validate_wan3_draft(restored)
    assert build_wan3_payload(restored)["repeat_user_values"] == {"clothes": "coat"}
    assert build_wan3_payload(restored)["repeat_replacements"] == {"image:0": "https://test/person"}
    assert build_wan3_payload(restored)["reference_image_urls"] == []


@pytest.mark.asyncio
async def test_telegram_can_switch_catalog_choice_to_own_photo_without_launch(monkeypatch):
    from unittest.mock import AsyncMock

    from bot.handlers import generation
    from bot.handlers import wan3_prime as wan
    from bot.services import media_input_utils
    from tests.test_wan3_prime_telegram_fsm import (
        FakeCallback,
        FakeFile,
        FakeMessage,
        FakeState,
    )

    draft = _draft_from_repeat_plan(plan())
    draft.repeat_replacements["image:0"] = "https://owned.test/person"
    draft.quote_hash = "old-quote"
    state = FakeState()
    message = FakeMessage()
    await wan._show_dashboard(message, state, draft)
    group = next(
        b.callback_data for row in message.edits[-1][1]["reply_markup"].inline_keyboard
        for b in row if "Одежда" in b.text
    )
    open_group = FakeCallback(group)
    await wan.router.callback_query.trigger(open_group, state=state, raw_state=await state.get_state())
    menu = {b.text: b.callback_data for row in open_group.message.edits[-1][1]["reply_markup"].inline_keyboard for b in row}
    await wan.router.callback_query.trigger(FakeCallback(menu["Пальто"]), state=state, raw_state=await state.get_state())
    saved = wan.draft_from_state(await state.get_data())
    assert saved.quote_hash is None and saved.repeat_user_values == {"clothes": "coat"}
    assert all("https://test/coat" not in repr(value) for value in (saved.repeat_photo_fields, menu))

    await wan.router.callback_query.trigger(FakeCallback(menu["Загрузить своё фото"]), state=state, raw_state=await state.get_state())
    owned = "https://owned.test/uploads/refs/image/101/local.jpg"
    monkeypatch.setattr(media_input_utils, "_static_upload_hosts", lambda: {"owned.test"})
    save = AsyncMock(side_effect=[("https://owned.test/uploads/refs/image/99/foreign.jpg", None), (owned, None)])
    monkeypatch.setattr(generation, "_save_reference_image_from_message", save)
    bad = FakeMessage(photo=[FakeFile("foreign")])
    await wan.router.message.trigger(bad, state=state, raw_state=await state.get_state())
    assert "Не удалось сохранить своё фото" in bad.answers[-1][0]
    assert wan.draft_from_state(await state.get_data()).repeat_user_values == {"clothes": "coat"}
    good = FakeMessage(photo=[FakeFile("own")])
    await wan.router.message.trigger(good, state=state, raw_state=await state.get_state())
    saved = wan.draft_from_state(await state.get_data())
    assert saved.repeat_user_values == {"clothes": f"upload:{owned}"}
    assert saved.repeat_replacements == {"image:0": "https://owned.test/person"}
    assert saved.quote_hash is None and good.answers
    assert "своё фото" in good.answers[-1][0]

    await wan._show_dashboard(message, state, _draft_from_repeat_plan(plan()))
    stale = FakeCallback(menu["Пальто"])
    await wan.router.callback_query.trigger(stale, state=state, raw_state=await state.get_state())
    assert stale.answers[-1][1]["show_alert"]
    assert wan.draft_from_state(await state.get_data()).repeat_user_values == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("model,expected_cost", [
    pytest.param("happywan", 15, id="happywan"),
    pytest.param("happywan_prime", 20, id="happywan_prime"),
])
async def test_curated_happywan_choice_and_own_photo_pass_real_quote_and_launch_capture(monkeypatch, tmp_path, model, expected_cost):
    import io

    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    from PIL import Image

    from bot import database
    from bot import wan3_prime_api as api
    from bot.services import happywan_repeat_choices as choices
    from bot.services import media_input_utils
    from bot.services.wan3_prime_lifecycle import Wan3PrimeLifecycle
    from bot.services.wan3_prime_repeat import public_plan
    from bot.services.wan3_prime_storage import wan3_prime_storage
    from bot.services.wan3_prime_trends import get_trend_plan, publish_manual_trend
    from tests.test_wan3_http_flow import signed_user
    from tests.test_wan3_manual_trends import setup_publication
    from tests.test_wan3_prime_lifecycle import Provider, balance, user_actor

    admin, kwargs = await setup_publication(monkeypatch, tmp_path, model)
    monkeypatch.setenv("REPEAT_PERSONALIZATION_PUBLIC_ENABLED", "true")
    monkeypatch.setattr(choices, "_ROOT", tmp_path / "private-options")
    monkeypatch.setattr(media_input_utils, "_static_upload_hosts", lambda: {"owned.test"})
    viewer = await user_actor(100, telegram_id=818181)
    first = tmp_path / "portrait.jpg"
    Image.new("RGB", (320, 320), "blue").save(first)
    portrait = (await wan3_prime_storage.save_owned_file(viewer, kind="image", filename=first.name, path=first))["url"]
    own_path = tmp_path / "static/uploads/refs/image/818181/local.jpg"
    own_path.parent.mkdir(parents=True)
    Image.new("RGB", (320, 320), "cyan").save(own_path)
    own = "https://owned.test/uploads/refs/image/818181/local.jpg"
    thumbnail = io.BytesIO()
    Image.new("RGB", (320, 320), "red").save(thumbnail, "PNG")
    draft = await choices.stage_choice(thumbnail.getvalue(), actor_telegram_id=admin.telegram_id)
    kwargs["settings"].update(wan3_replacement_keys=["image:0", "image:1"], happywan_repeat_fields=[{
        "key": "clothes", "label": "Одежда", "image_slot_index": 1,
        "image_choices": [{"id": "coat", "label": "Пальто", "image_url": draft}],
    }])
    trend = await publish_manual_trend(admin, **kwargs)
    cells = {"output": 4, "input": 1} if model == "happywan_prime" else {"output": 3}
    rates = {quality: dict(cells) for quality in ("480P", "720P", "1080P")}
    price = {"costs_reference": {"video_models": {model: {"public_enabled": True, "billing_rates": rates}}}}
    prices = type("PublicPrices", (), {"get_price_config": lambda self: price})()
    from bot.services.preset_manager import preset_manager
    monkeypatch.setattr(preset_manager, "get_price_config", prices.get_price_config)

    public = public_plan(await get_trend_plan(viewer, trend["trend_id"]))
    assert public["recipe"]["model"] == model
    assert public["slots"][1]["choice_key"] == "clothes"
    assert public["repeat_user_fields"][0]["allow_custom_image"] is True
    assert "PRIVATE" not in repr(public)
    choice_url = public["repeat_user_fields"][0]["image_choices"][0]["image_url"]
    provider = Provider()
    lifecycle = Wan3PrimeLifecycle(preset_manager=prices, transport=provider)
    app = web.Application()
    from bot import miniapp

    monkeypatch.setattr(miniapp, "DATABASE_PATH", database.DATABASE_PATH)
    app.router.add_post("/detail", miniapp.miniapp_task_detail)
    app["wan3_prime_lifecycle"] = lifecycle
    for route, handler in [("quote", api._quote_route), ("generate", api._launch_route)]:
        app.router.add_post("/" + route, api._http_boundary(handler))
    auth = {"init_data": signed_user(viewer.telegram_id)}
    request = {
        **public["recipe"], "trend_id": public["trend_id"], "repeat_plan_hash": public["repeat_plan_hash"],
        "repeat_replacements": {"image:0": portrait}, "repeat_user_values": {"clothes": "coat"},
    }
    async with TestClient(TestServer(app)) as client:
        for rejected, code in [
            ({**request, "model": "wan_3"}, 400),
            ({**request, "repeat_plan_hash": "stale"}, 409),
            ({**request, "repeat_user_values": {"clothes": "unknown"}}, 400),
            ({**request, "repeat_user_values": {"clothes": "upload:https://owned.test/uploads/refs/image/717171/foreign.jpg"}}, 400),
        ]:
            response = await client.post("/quote", json={**auth, "recipe": rejected})
            assert response.status == code, await response.text()
            assert await balance(viewer.user_id) == 100 and provider.creates == 0
        for number, (selection, expected) in enumerate([("coat", choice_url), (f"upload:{own}", own)]):
            provider.create_result = {"success": True, "task_id": f"capture_{number}"}
            body = {**request, "repeat_user_values": {"clothes": selection}}
            quote = await client.post("/quote", json={**auth, "recipe": body})
            assert quote.status == 200, await quote.text()
            assert (await quote.json())["reserve_cost"] == expected_cost
            assert await balance(viewer.user_id) == 100 - expected_cost * number
            payload = {**auth, "recipe": body, "idempotency_key": f"catalog-{number}", "quote_hash": (await quote.json())["quote_hash"]}
            accepted = await client.post("/generate", json=payload)
            assert accepted.status == 200, await accepted.text()
            assert provider.recipe.prepared_input["reference_image_urls"] == [portrait, expected]
            task_id = (await accepted.json())["internal_task_id"]
            detail = await client.post("/detail", json={**auth, "task_id": task_id})
            assert detail.status == 200, await detail.text()
            task = (await detail.json())["task"]
            hint = {"index": 1, "label": "Одежда"}
            if selection == "coat":
                hint["preview"] = choice_url
                catalog_task_id = task_id
            assert task["repeat_photo_targets"] == [hint]
            assert portrait not in repr(task) and own not in repr(task) and "PRIVATE" not in repr(task)
        await database.deactivate_prompt(trend["trend_id"], author_id=admin.user_id)
        detail = await client.post("/detail", json={**auth, "task_id": catalog_task_id})
        assert "repeat_photo_targets" not in (await detail.json())["task"]
        revoked = await client.post("/generate", json={**payload, "idempotency_key": "new-after-revocation"})
        assert revoked.status == 404, await revoked.text()
        replay = await client.post("/generate", json=payload)
        assert replay.status == 200 and (await replay.json())["status"] == "accepted"
        assert provider.creates == 2 and await balance(viewer.user_id) == 100 - 2 * expected_cost


@pytest.mark.asyncio
async def test_telegram_can_fill_scalar_fields_without_losing_photo_selection():
    from bot.handlers import wan3_prime as wan
    from tests.test_wan3_prime_telegram_fsm import FakeCallback, FakeMessage, FakeState

    source = plan()
    source["repeat_user_fields"].extend([
        {"key": "name", "label": "Имя", "type": "text", "required": True},
        {"key": "amount", "label": "Табличка", "type": "number", "required": True},
    ])
    draft = _draft_from_repeat_plan(source, {
        "repeat_replacements": {"image:0": "https://test/person"},
        "repeat_user_values": {"clothes": "coat"},
    })
    state = FakeState()
    message = FakeMessage()
    await wan._show_dashboard(message, state, draft)
    with pytest.raises(ValueError, match="Имя"):
        validate_wan3_draft(draft)
    buttons = {b.text: b.callback_data for row in message.edits[-1][1]["reply_markup"].inline_keyboard for b in row}
    await wan.router.callback_query.trigger(FakeCallback(buttons["➕ Имя"]), state=state, raw_state=await state.get_state())
    await wan.router.message.trigger(FakeMessage(text="Анна"), state=state, raw_state=await state.get_state())
    await wan.router.callback_query.trigger(FakeCallback(buttons["➕ Табличка"]), state=state, raw_state=await state.get_state())
    invalid = FakeMessage(text="много")
    await wan.router.message.trigger(invalid, state=state, raw_state=await state.get_state())
    assert "числом" in invalid.answers[-1][0]
    await wan.router.message.trigger(FakeMessage(text="0"), state=state, raw_state=await state.get_state())
    saved = wan.draft_from_state(await state.get_data())
    validate_wan3_draft(saved)
    assert build_wan3_payload(saved)["repeat_user_values"] == {"clothes": "coat", "name": "Анна", "amount": "0"}


@pytest.mark.parametrize("model", ["wan_3", "wan_3_prime"])
def test_wan_scalar_repeat_restores_and_validates_the_same_fields(model):
    source = plan()
    source["recipe"]["model"] = model
    source["slots"] = []
    source["repeat_user_fields"] = [{"key": "amount", "label": "Число", "type": "number"}]
    draft = _draft_from_repeat_plan(source)
    with pytest.raises(ValueError, match="Число"):
        validate_wan3_draft(draft)
    restored = _draft_from_repeat_plan(source, {"repeat_user_values": {"amount": "0"}})
    validate_wan3_draft(restored)
    assert build_wan3_payload(restored)["repeat_user_values"] == {"amount": "0"}
