"""Provider contract and browser checkout against an isolated database."""

import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from bot import db as db_backend
from bot import web_auth, web_commerce, web_iteropay
from bot.config import config
from bot.services.iteropay import IteroPay, IteroPayError, signature
from bot.services.lava_service import lava_service
from bot.shared_accounts.wallet import WalletService


async def account(subject, provider="yandex"):
    if provider == "telegram":
        async with db_backend.connect() as db:
            await db.execute("INSERT INTO users(telegram_id) VALUES (?)", (int(subject),))
            await db.commit()
    session = await web_auth._complete_identity(
        SimpleNamespace(), provider, subject,
        {"mode": "login", "source": None, "destination": "/login"},
    )
    cookie = session.cookies["nm_web_session"].value
    owner = await web_auth._session_account(SimpleNamespace(cookies={"nm_web_session": cookie}))
    return owner, cookie


def auth(cookie):
    return {"Cookie": f"nm_web_session={cookie}", "Origin": "https://neuromixbot.com"}


def test_published_hmac_signature():
    actual = signature(
        "dpsk_test_vector_secret_do_not_use", "POST", "/v1/payins", "",
        "1717750000000", "3f0c1a8e-5b6d-4c1e-9e2f-0a1b2c3d4e5f",
        b'{"external_id":"order-1001","amount":"1500.00","currency":"CNY"}',
    )
    assert actual == "RqU+8uoTN7ZVqCokPKSNMBv1ho3uTjIAPEBCZMDmb7Q="


@pytest.mark.asyncio
@pytest.mark.parametrize("lose_response", [False, True])
async def test_iteropay_checkout_and_recovery_credit_only_verified_owner(
    monkeypatch, lose_response,
):
    from bot.handlers.miniapp_regression_safety import install_miniapp_regression_safety

    install_miniapp_regression_safety()
    mode = "test"
    monkeypatch.setattr(config, "ADMIN_IDS_STR", "77101")
    monkeypatch.setenv("WEB_AUTH_PUBLIC_ORIGIN", "https://neuromixbot.com")
    monkeypatch.setenv("WEB_ITEROPAY_MODE", mode)
    monkeypatch.setenv(f"ITEROPAY_{mode.upper()}_KEY_ID", f"dp_{mode}_fake")
    monkeypatch.setenv(f"ITEROPAY_{mode.upper()}_SIGNING_SECRET", "dpsk_fake")
    monkeypatch.setenv(f"ITEROPAY_{mode.upper()}_WEBHOOK_SECRET", "whsec_fake")
    monkeypatch.setattr(web_commerce, "_enabled", lambda: True)
    monkeypatch.setattr(web_commerce.preset_manager, "get_package", lambda _: {
        "id": "p100", "name": "Пакет", "price_rub": "1500.01", "credits": 110,
    })
    monkeypatch.setattr(web_commerce.preset_manager, "get_packages", lambda: [{"id": "p100"}])
    monkeypatch.setattr(web_commerce, "_package", lambda _: (150001, "110", "lava-offer", "Пакет"))
    monkeypatch.setattr(lava_service, "api_key", "test-lava-key")
    lava_create = AsyncMock(return_value={
        "ok": True, "id": "lava-demo-invoice", "contractId": "lava-demo-contract",
        "paymentUrl": "https://gate.lava.top/payment/demo",
    })
    monkeypatch.setattr(lava_service, "create_invoice", lava_create)
    monkeypatch.setattr(lava_service, "get_invoice", AsyncMock(return_value={
        "id": "lava-demo-invoice", "contractId": "lava-demo-contract",
        "amount": "1500.01", "currency": "RUB",
    }))
    remote = {
        "id": "pin_fake", "type": "payin", "currency": "RUB", "method": "sbp",
        "amount": "1500.01", "status": "processing", "livemode": False,
        "pay_url": "https://pay.iteropay.com/pay/pin_fake",
    }

    async def create(method, path, *, body, idempotency_key):
        assert method == "POST" and path == "/v1/payins"
        remote["external_id"] = idempotency_key
        assert json.loads(body) == {
            "external_id": idempotency_key, "amount": "1500.01", "currency": "RUB", "method": "sbp",
        }
        if lose_response:
            raise IteroPayError(503)
        return remote.copy()

    create_mock = AsyncMock(side_effect=create)
    monkeypatch.setattr(IteroPay, "request", create_mock)
    find_mock = AsyncMock(side_effect=lambda order_id: (
        remote.copy() if order_id == remote.get("external_id") else {}
    ))
    monkeypatch.setattr(IteroPay, "find_order", find_mock)
    owner, cookie = await account("77101", "telegram")
    stranger, other = await account("iteropay-test-stranger")
    _, linked_other = await account("77102", "telegram")
    app = web.Application()
    web_auth.setup_web_auth_routes(app, "/mini-app")
    prefix = "/mini-app/api/web-auth/web-payments"
    sandbox = prefix + "/iteropay/test"
    payload = {"request_key": "iteropay-test-checkout-1", "package_id": "p100"}
    async with TestClient(TestServer(app)) as client:
        catalog = await client.get(prefix + "/packages", headers=auth(cookie))
        data = await catalog.json()
        assert data["provider"] == "lava" and not data["available"]
        assert "iteropay_sandbox" not in data
        sandbox_catalog = await client.get(sandbox + "/packages", headers=auth(cookie))
        assert (await sandbox_catalog.json())["packages"][0]["id"] == "p100"
        for ordinary in (other, linked_other):
            ordinary_catalog = await client.get(sandbox + "/packages", headers=auth(ordinary))
            assert ordinary_catalog.status == 404
            forbidden = await client.post(sandbox + "/create", json=payload, headers=auth(ordinary))
            assert forbidden.status == 403
        lava = await client.post(prefix + "/create", headers=auth(other), json={
            "request_key": "lava-existing-checkout-1", "package_id": "p100", "email": "buyer@example.com",
        })
        assert (await lava.json())["payment_url"] == "https://gate.lava.top/payment/demo"
        assert lava_create.await_count == 1
        assert create_mock.await_count == 0
        rejected = await client.post(sandbox + "/create", json={**payload, "iteropay_mode": "live"},
                                     headers=auth(cookie))
        assert rejected.status == 409
        response = await client.post(sandbox + "/create", json=payload, headers=auth(cookie))
        assert response.status == (503 if lose_response else 200)
        order = await response.json()
        assert order["order_id"] == remote["external_id"]
        status_url = prefix + "/status?order_id=" + order["order_id"]
        if not lose_response:
            assert order["payment_url"] is None
            repeat = await client.post(sandbox + "/create", json=payload, headers=auth(cookie))
            assert (await repeat.json())["order_id"] == order["order_id"]
            async with db_backend.connect() as db:
                await db.execute("UPDATE web_payment_orders SET updated_at_epoch=0 WHERE order_id=?",
                                 (order["order_id"],))
                await db.commit()
            remote["status"] = "pending"
            ready = await client.get(status_url, headers=auth(cookie))
            assert (await ready.json())["payment_url"] == remote["pay_url"]
        assert create_mock.await_count == 1
        assert lava_create.await_count == 1
        assert (await client.get(status_url, headers=auth(other))).status == 404
        monkeypatch.setattr(config, "ADMIN_IDS_STR", "")
        assert (await client.get(status_url, headers=auth(cookie))).status == 404
        monkeypatch.setattr(config, "ADMIN_IDS_STR", "77101")

        # A valid provider signature on a callback is insufficient if the
        # current provider-side amount no longer matches the original order.
        remote.update(status="succeeded", amount="1500.00")
        raw = json.dumps({
            "id": "evt_test_1", "type": "payin.succeeded", "livemode": False,
            "data": {"id": remote["id"], "external_id": order["order_id"]},
        }).encode()
        stamp = str(int(time.time()))
        mac = hmac.new(b"whsec_fake", stamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
        headers = {"X-DP-Mode": mode, "X-DP-Event-Id": "evt_test_1",
                   "X-DP-Event-Type": "payin.succeeded", "X-DP-Signature": f"t={stamp},v1={mac}"}
        callback_url = prefix + "/iteropay/" + mode
        assert (await client.post(callback_url, data=raw + b" ", headers=headers)).status == 401
        assert (await client.post(callback_url, data=raw, headers=headers)).status == 409
        remote.update(amount="1500.01", livemode=True)
        assert (await client.post(callback_url, data=raw, headers=headers)).status == 409
        scope = "sandbox"
        assert (await WalletService(scope).snapshot(owner))["balance"]["available"] == "0.0000"

        remote["livemode"] = False
        monkeypatch.delenv("WEB_ITEROPAY_MODE")  # Existing orders survive checkout shutdown.
        if lose_response:
            outcomes = await web_iteropay.reconcile_pending()
            assert {"order_id": order["order_id"], "action": "checked"} in outcomes
        assert (await client.post(callback_url, data=raw, headers=headers)).status == 204
        calls = find_mock.await_count
        assert (await client.post(callback_url, data=raw, headers=headers)).status == 204
        assert find_mock.await_count == calls
        status = await client.get(status_url, headers=auth(cookie))
        assert (await status.json())["status"] == "credited"
        assert (await WalletService(scope).snapshot(owner))["balance"]["available"] == "110.0000"
        assert (await WalletService("live").snapshot(owner))["balance"]["available"] == "0.0000"
        assert (await WalletService(scope).snapshot(stranger))["balance"]["available"] == "0.0000"


@pytest.mark.asyncio
async def test_sandbox_without_webhook_uses_polling_and_live_remains_disabled(monkeypatch):
    from bot.services.iteropay import verify_callback

    monkeypatch.setattr(config, "ADMIN_IDS_STR", "77103")
    monkeypatch.setenv("WEB_AUTH_PUBLIC_ORIGIN", "https://neuromixbot.com")
    monkeypatch.setenv("WEB_ITEROPAY_MODE", "test")
    monkeypatch.setenv("ITEROPAY_TEST_KEY_ID", "dp_test_fake")
    monkeypatch.setenv("ITEROPAY_TEST_SIGNING_SECRET", "dpsk_fake")
    monkeypatch.delenv("ITEROPAY_TEST_WEBHOOK_SECRET", raising=False)
    monkeypatch.setattr(web_commerce.preset_manager, "get_package", lambda _: {
        "id": "p100", "name": "Пакет", "price_rub": "1500.01", "credits": 110,
    })
    monkeypatch.setattr(web_commerce.preset_manager, "get_packages", lambda: [{"id": "p100"}])
    remote = {"id": "pin_polling_only", "type": "payin", "currency": "RUB",
              "method": "sbp", "amount": "1500.01", "status": "pending", "livemode": False,
              "pay_url": "https://pay.iteropay.com/pay/pin_polling_only"}

    async def create(method, path, *, body, idempotency_key):
        assert (method, path) == ("POST", "/v1/payins")
        remote["external_id"] = idempotency_key
        return remote.copy()

    outbound = AsyncMock(side_effect=create)
    lookup = AsyncMock(side_effect=lambda _: remote.copy())
    monkeypatch.setattr(IteroPay, "request", outbound)
    monkeypatch.setattr(IteroPay, "find_order", lookup)
    owner, cookie = await account("77103", "telegram")
    app = web.Application()
    web_auth.setup_web_auth_routes(app, "/mini-app")
    prefix = "/mini-app/api/web-auth/web-payments"
    sandbox = prefix + "/iteropay/test"
    async with TestClient(TestServer(app)) as client:
        assert (await client.get(sandbox + "/packages")).status == 401
        response = await client.get(sandbox + "/packages", headers=auth(cookie))
        catalog = await response.json()
        assert catalog["enabled"] and not catalog["missing_settings"]
        assert catalog["packages"][0]["id"] == "p100"
        payload = {"request_key": "iteropay-test-checkout-1", "package_id": "p100"}
        response = await client.post(sandbox + "/create", headers=auth(cookie), json=payload)
        assert response.status == 200
        order = await response.json()
        order_id = order["order_id"]
        assert order["payment_url"] == remote["pay_url"]
        assert outbound.await_count == 1

        # No secret must never mean an empty HMAC key can authenticate a callback.
        remote["status"] = "succeeded"
        raw = json.dumps({"id": "evt_forged", "type": "payin.succeeded", "livemode": False,
                          "data": {"id": remote["id"], "external_id": order_id}}).encode()
        stamp = str(int(time.time()))
        mac = hmac.new(b"", stamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
        headers = {"X-DP-Mode": "test", "X-DP-Event-Id": "evt_forged",
                   "X-DP-Event-Type": "payin.succeeded", "X-DP-Signature": f"t={stamp},v1={mac}"}
        assert not verify_callback("", headers["X-DP-Signature"], raw)
        assert (await client.post(sandbox, data=raw, headers=headers)).status == 401
        lookup.assert_not_awaited()
        assert (await WalletService("sandbox").snapshot(owner))["balance"]["available"] == "0.0000"

        # A forged or mismatched provider result cannot credit even during polling.
        remote["amount"] = "1500.00"
        assert (await web_iteropay.reconcile_pending())[0]["action"] == "mismatch"
        assert (await WalletService("sandbox").snapshot(owner))["balance"]["available"] == "0.0000"
        remote["amount"] = "1500.01"
        assert (await web_iteropay.reconcile_pending())[0]["action"] == "checked"
        assert not await web_iteropay.reconcile_pending()
        assert (await WalletService("sandbox").snapshot(owner))["balance"]["available"] == "110.0000"
        assert (await WalletService("live").snapshot(owner))["balance"]["available"] == "0.0000"
        assert (await client.post(prefix + "/iteropay/live")).status == 404

        # Invalid optional secret cannot enable callbacks and must not block API auth.
        monkeypatch.setenv("ITEROPAY_TEST_WEBHOOK_SECRET", "dpsk_fake")
        assert IteroPay.configured() is not None
        assert (await client.post(sandbox, data=raw, headers=headers)).status == 401
        monkeypatch.setenv("WEB_ITEROPAY_MODE", "live")
        response = await client.get(sandbox + "/packages", headers=auth(cookie))
        assert (await response.json()) == {
            "ok": True, "enabled": False, "missing_settings": [], "packages": [],
        }
        assert (await client.post(sandbox + "/create", headers=auth(cookie), json=payload)).status == 503
        assert outbound.await_count == 1


@pytest.mark.asyncio
async def test_telegram_iteropay_menu_is_admin_only(monkeypatch):
    from bot.handlers import lava_checkout

    monkeypatch.setattr(config, "ADMIN_IDS_STR", "77111")
    monkeypatch.setattr(lava_checkout.preset_manager, "get_package", lambda _: {
        "id": "p100", "name": "Пакет", "price_rub": 500, "credits": 50,
    })
    monkeypatch.setattr(lava_checkout, "_get_selected_promo", AsyncMock(return_value=None))
    monkeypatch.setattr(lava_checkout, "_package_lava_offer_config", lambda _: ("", "RUB"))
    monkeypatch.setattr(lava_checkout, "_package_lava_foreign_offer_config", lambda _: ("", ""))
    monkeypatch.setattr(config, "TELEGRAM_STARS_ENABLED", True)
    for telegram_id, chat_type, expected in ((77111, "private", True),
                                             (77112, "private", False),
                                             (77111, "group", False)):
        callback = SimpleNamespace(
            data="choose_pay_p100", from_user=SimpleNamespace(id=telegram_id),
            message=SimpleNamespace(chat=SimpleNamespace(type=chat_type), edit_text=AsyncMock()),
            answer=AsyncMock(),
        )
        await lava_checkout.show_direct_payment_methods(callback, SimpleNamespace())
        markup = callback.message.edit_text.await_args.kwargs["reply_markup"]
        buttons = [button.callback_data for row in markup.inline_keyboard for button in row]
        assert ("it_test_menu_p100" in buttons) is expected
        assert ("it_test_card_menu_p100" in buttons) is expected
        assert "buy_stars_p100" in buttons


@pytest.mark.asyncio
async def test_telegram_iteropay_uses_shared_sandbox_order_and_rejects_nonadmins(monkeypatch):
    from bot.handlers import iteropay_checkout

    monkeypatch.setattr(config, "ADMIN_IDS_STR", "77111,77113")
    monkeypatch.setenv("WEB_ITEROPAY_MODE", "test")
    monkeypatch.setenv("ITEROPAY_TEST_KEY_ID", "dp_test_fake")
    monkeypatch.setenv("ITEROPAY_TEST_SIGNING_SECRET", "dpsk_fake")
    monkeypatch.delenv("ITEROPAY_TEST_WEBHOOK_SECRET", raising=False)
    monkeypatch.setattr(web_commerce.preset_manager, "get_package", lambda _: {
        "id": "p100", "name": "Пакет", "price_rub": 500, "credits": 50,
    })
    remote = {"id": "pin_telegram_fake", "type": "payin", "currency": "RUB",
              "method": "sbp", "amount": "500.00", "status": "pending", "livemode": False,
              "pay_url": "https://pay.iteropay.com/pay/pin_telegram_fake"}

    async def create(method, path, *, body, idempotency_key):
        assert (method, path) == ("POST", "/v1/payins")
        remote["external_id"] = idempotency_key
        return remote.copy()

    create_mock = AsyncMock(side_effect=create)
    monkeypatch.setattr(IteroPay, "request", create_mock)
    monkeypatch.setattr(IteroPay, "find_order", AsyncMock(side_effect=lambda _: remote.copy()))
    owner, _ = await account("77111", "telegram")
    await account("77112", "telegram")
    await account("77113", "telegram")
    key = "tg-test-checkout-001"
    assert (await web_commerce.create_telegram_sandbox_payment(77112, "p100", key)).status == 403
    assert create_mock.await_count == 0
    denied = SimpleNamespace(data="it_test_menu_p100", from_user=SimpleNamespace(id=77112),
                             message=SimpleNamespace(chat=SimpleNamespace(type="private"),
                                                     edit_text=AsyncMock()), answer=AsyncMock())
    await iteropay_checkout.show_sandbox_checkout(denied)
    assert denied.message.edit_text.await_count == 0
    assert denied.answer.await_args.kwargs["show_alert"] is True

    response = await web_commerce.create_telegram_sandbox_payment(77111, "p100", key)
    assert response.status == 200
    order = json.loads(response.body)
    assert order["sandbox"] is True
    assert order["payment_url"] == remote["pay_url"]
    repeat = await web_commerce.create_telegram_sandbox_payment(77111, "p100", key)
    assert json.loads(repeat.body)["order_id"] == order["order_id"]
    assert create_mock.await_count == 1
    assert (await web_commerce.telegram_sandbox_payment_status(77112, order["order_id"])).status == 403
    assert (await web_commerce.telegram_sandbox_payment_status(77113, order["order_id"])).status == 404
    assert (await web_commerce.telegram_sandbox_payment_status(77111, "web_" + "a"*32)).status == 404
    async with db_backend.connect() as db:
        await db.execute("UPDATE web_payment_orders SET updated_at_epoch=0 WHERE order_id=?",
                         (order["order_id"],))
        await db.commit()
    remote["status"] = "succeeded"
    status = await web_commerce.telegram_sandbox_payment_status(77111, order["order_id"])
    assert json.loads(status.body)["status"] == "credited"
    assert (await WalletService("sandbox").snapshot(owner))["balance"]["available"] == "50.0000"
    assert (await WalletService("live").snapshot(owner))["balance"]["available"] == "0.0000"


@pytest.mark.asyncio
async def test_telegram_iteropay_compact_package_and_payment_url(monkeypatch):
    from bot.handlers import iteropay_checkout

    monkeypatch.setattr(config, "ADMIN_IDS_STR", "77111")
    monkeypatch.setenv("WEB_ITEROPAY_MODE", "test")
    monkeypatch.setenv("ITEROPAY_TEST_KEY_ID", "dp_test_fake")
    monkeypatch.setenv("ITEROPAY_TEST_SIGNING_SECRET", "dpsk_fake")
    monkeypatch.delenv("ITEROPAY_TEST_WEBHOOK_SECRET", raising=False)
    monkeypatch.setattr(web_commerce.preset_manager, "get_package", lambda _: {
        "id": "p100", "name": "Про", "price_rub": 1000, "credits": 100,
    })
    callback = SimpleNamespace(data="it_test_menu_p100", from_user=SimpleNamespace(id=77111),
                               message=SimpleNamespace(chat=SimpleNamespace(type="private"),
                                                       edit_text=AsyncMock()), answer=AsyncMock())
    await iteropay_checkout.show_sandbox_checkout(callback)
    args = callback.message.edit_text.await_args
    assert args.args[0] == "🧪 <b>Тестовый пакет</b>\\n\\nПакет: Про\\nСумма: 1000.00 ₽\\nБананы: 100".replace("\\n", "\n")
    buttons = [button for row in args.kwargs["reply_markup"].inline_keyboard for button in row]
    assert buttons[0].text == "💳 Оплатить (TEST)"
    assert buttons[0].callback_data.startswith(iteropay_checkout.CREATE_PREFIX)
    callback.data = buttons[0].callback_data
    url = "https://pay.iteropay.com/pay/pin_example"
    order_id = "web_it_test_" + "a" * 32
    create = AsyncMock(return_value=web.json_response({
        "ok": True, "status": "pending", "payment_url": url, "order_id": order_id,
        "package_id": "p100", "amount_rub": "1000.00",
    }))
    monkeypatch.setattr(web_commerce, "create_telegram_sandbox_payment", create)
    await iteropay_checkout.create_sandbox_checkout(callback)
    args = callback.message.edit_text.await_args
    buttons = [button for row in args.kwargs["reply_markup"].inline_keyboard for button in row]
    assert buttons[0].text == "💳 Перейти к оплате (TEST)"
    assert buttons[0].url == url
    assert any(button.callback_data == iteropay_checkout.STATUS_PREFIX + order_id for button in buttons)
    assert order_id not in args.args[0]
    assert "Реальный баланс" not in args.args[0]


@pytest.mark.asyncio
async def test_iteropay_polling_worker_notifies_credited_owner_once(monkeypatch):
    from bot import iteropay_worker

    assert iteropay_worker.poll_interval() == 15
    monkeypatch.setattr(config, "ADMIN_IDS_STR", "77111")
    monkeypatch.setenv("WEB_ITEROPAY_MODE", "test")
    monkeypatch.setenv("ITEROPAY_TEST_KEY_ID", "dp_test_fake")
    monkeypatch.setenv("ITEROPAY_TEST_SIGNING_SECRET", "dpsk_fake")
    monkeypatch.delenv("ITEROPAY_TEST_WEBHOOK_SECRET", raising=False)
    monkeypatch.setattr(web_commerce.preset_manager, "get_package", lambda _: {
        "id": "p100", "name": "Про", "price_rub": 1000, "credits": 100,
    })
    owner, _ = await account("77111", "telegram")
    remote = {"id": "pin_notify_demo", "type": "payin", "currency": "RUB",
              "method": "sbp", "amount": "1000.00", "status": "pending", "livemode": False,
              "pay_url": "https://pay.iteropay.com/pay/pin_notify_demo"}

    async def create(method, path, *, body, idempotency_key):
        remote["external_id"] = idempotency_key
        return remote.copy()

    monkeypatch.setattr(IteroPay, "request", AsyncMock(side_effect=create))
    lookup = AsyncMock(side_effect=lambda _: remote.copy())
    monkeypatch.setattr(IteroPay, "find_order", lookup)
    response = await web_commerce.create_telegram_sandbox_payment(77111, "p100", "tg-iteropay-demo1234")
    order_id = json.loads(response.body)["order_id"]
    bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=123)))
    await iteropay_worker.tick(bot)
    bot.send_message.assert_not_awaited()
    remote["status"] = "succeeded"
    async with db_backend.connect() as db:
        await db.execute("UPDATE web_payment_orders SET updated_at_epoch=0 WHERE order_id=?", (order_id,))
        await db.commit()
    await iteropay_worker.tick(bot)
    assert (await WalletService("sandbox").snapshot(owner))["balance"]["available"] == "100.0000"
    assert (await WalletService("live").snapshot(owner))["balance"]["available"] == "0.0000"
    assert bot.send_message.await_count == 1
    assert bot.send_message.await_args.args[0] == 77111
    assert "TEST" in bot.send_message.await_args.args[1]
    await iteropay_worker.tick(bot)
    assert bot.send_message.await_count == 1
    assert lookup.await_count == 1


@pytest.mark.asyncio
async def test_iteropay_card_hosted_checkout_binding_and_receipt(monkeypatch):
    from bot import iteropay_worker

    monkeypatch.setattr(config, "ADMIN_IDS_STR", "77111")
    monkeypatch.setenv("WEB_ITEROPAY_MODE", "test")
    monkeypatch.setenv("ITEROPAY_TEST_KEY_ID", "dp_test_fake")
    monkeypatch.setenv("ITEROPAY_TEST_SIGNING_SECRET", "dpsk_fake")
    monkeypatch.delenv("ITEROPAY_TEST_WEBHOOK_SECRET", raising=False)
    monkeypatch.setattr(web_commerce.preset_manager, "get_package", lambda _: {
        "id": "p100", "name": "Про", "price_rub": 1000, "credits": 100,
    })
    owner, _ = await account("77111", "telegram")
    remote = {"id": "pin_card_demo", "type": "payin", "currency": "RUB",
              "method": "card", "amount": "1000.00", "status": "pending", "livemode": False,
              "pay_url": "https://pay.iteropay.com/pay/pin_card_demo", "payment_details": {"type": "card"}}

    async def create(method, path, *, body, idempotency_key):
        assert (method, path) == ("POST", "/v1/payins")
        assert json.loads(body) == {
            "external_id": idempotency_key, "amount": "1000.00", "currency": "RUB", "method": "card",
        }
        remote["external_id"] = idempotency_key
        return remote.copy()

    create_mock = AsyncMock(side_effect=create)
    monkeypatch.setattr(IteroPay, "request", create_mock)
    monkeypatch.setattr(IteroPay, "find_order", AsyncMock(side_effect=lambda _: remote.copy()))
    key = "tg-iteropay-card1234"
    assert (await web_commerce.create_telegram_sandbox_payment(77112, "p100", key, method="card")).status == 403
    response = await web_commerce.create_telegram_sandbox_payment(77111, "p100", key, method="card")
    assert response.status == 200
    data = json.loads(response.body)
    assert data["method"] == "card"
    assert data["payment_url"] == remote["pay_url"]
    order_id = data["order_id"]
    assert web_iteropay.is_sandbox_order(order_id)
    assert len(("it_test_status_" + order_id).encode()) <= 64
    assert (await web_commerce.create_telegram_sandbox_payment(77111, "p100", key, method="sbp")).status == 409
    repeat = await web_commerce.create_telegram_sandbox_payment(77111, "p100", key, method="card")
    assert json.loads(repeat.body)["order_id"] == order_id
    assert create_mock.await_count == 1
    assert (await web_commerce.create_telegram_sandbox_payment(77111, "p100", key, method="wallet")).status == 400
    remote["status"] = "succeeded"
    remote["method"] = "sbp"
    async with db_backend.connect() as db:
        await db.execute("UPDATE web_payment_orders SET updated_at_epoch=0 WHERE order_id=?", (order_id,))
        await db.commit()
    assert (await web_iteropay.reconcile_pending())[0]["action"] == "mismatch"
    assert (await WalletService("sandbox").snapshot(owner))["balance"]["available"] == "0.0000"
    remote["method"] = "card"
    async with db_backend.connect() as db:
        await db.execute("UPDATE web_payment_orders SET updated_at_epoch=0 WHERE order_id=?", (order_id,))
        await db.commit()
    bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=321)))
    await iteropay_worker.tick(bot)
    assert (await WalletService("sandbox").snapshot(owner))["balance"]["available"] == "100.0000"
    assert (await WalletService("live").snapshot(owner))["balance"]["available"] == "0.0000"
    assert bot.send_message.await_count == 1
    await iteropay_worker.tick(bot)
    assert bot.send_message.await_count == 1


@pytest.mark.asyncio
async def test_iteropay_rejects_sbp_details_in_card_invoice_and_settlement(monkeypatch):
    from bot import iteropay_worker

    monkeypatch.setattr(config, "ADMIN_IDS_STR", "77111")
    monkeypatch.setenv("WEB_ITEROPAY_MODE", "test")
    monkeypatch.setenv("ITEROPAY_TEST_KEY_ID", "dp_test_fake")
    monkeypatch.setenv("ITEROPAY_TEST_SIGNING_SECRET", "dpsk_fake")
    monkeypatch.delenv("ITEROPAY_TEST_WEBHOOK_SECRET", raising=False)
    monkeypatch.setattr(web_commerce.preset_manager, "get_package", lambda _: {
        "id": "p100", "name": "Про", "price_rub": 1000, "credits": 100,
    })
    owner, _ = await account("77111", "telegram")
    remote = {"id": "pin_wrong_route", "type": "payin", "currency": "RUB",
              "method": "card", "amount": "1000.00", "status": "pending", "livemode": False,
              "pay_url": "https://pay.iteropay.com/pay/pin_wrong_route",
              "payment_details": {"type": "sbp"}}

    async def create(method, path, *, body, idempotency_key):
        assert json.loads(body)["method"] == "card"
        remote["external_id"] = idempotency_key
        return remote.copy()

    monkeypatch.setattr(IteroPay, "request", AsyncMock(side_effect=create))
    monkeypatch.setattr(IteroPay, "find_order", AsyncMock(side_effect=lambda _: remote.copy()))
    key = "tg-iteropay-route1234"
    response = await web_commerce.create_telegram_sandbox_payment(77111, "p100", key, method="card")
    assert response.status == 409
    data = json.loads(response.body)
    assert data["code"] == "ITEROPAY_ROUTE_MISMATCH"
    assert not data.get("payment_url")
    order_id = data["order_id"]
    assert not (await web_commerce._get_order(order_id))[8]
    bot = SimpleNamespace(send_message=AsyncMock())
    remote["status"] = "succeeded"
    for details in ({"type": "sbp"}, None):
        remote["payment_details"] = details
        async with db_backend.connect() as db:
            await db.execute("UPDATE web_payment_orders SET updated_at_epoch=0 WHERE order_id=?", (order_id,))
            await db.commit()
        await iteropay_worker.tick(bot)
        assert (await web_commerce._get_order(order_id))[5] != "credited"
        assert (await WalletService("sandbox").snapshot(owner))["balance"]["available"] == "0.0000"
        assert (await WalletService("live").snapshot(owner))["balance"]["available"] == "0.0000"
        bot.send_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_iteropay_card_route_drift_clears_previous_url(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_IDS_STR", "77111")
    monkeypatch.setenv("WEB_ITEROPAY_MODE", "test")
    monkeypatch.setenv("ITEROPAY_TEST_KEY_ID", "dp_test_fake")
    monkeypatch.setenv("ITEROPAY_TEST_SIGNING_SECRET", "dpsk_fake")
    monkeypatch.setattr(web_commerce.preset_manager, "get_package", lambda _: {
        "id": "p100", "name": "Про", "price_rub": 1000, "credits": 100,
    })
    await account("77111", "telegram")
    remote = {"id": "pin_route_drift", "type": "payin", "currency": "RUB",
              "method": "card", "amount": "1000.00", "status": "pending", "livemode": False,
              "pay_url": "https://pay.iteropay.com/pay/pin_route_drift",
              "payment_details": {"type": "card"}}

    async def create(method, path, *, body, idempotency_key):
        remote["external_id"] = idempotency_key
        return remote.copy()

    monkeypatch.setattr(IteroPay, "request", AsyncMock(side_effect=create))
    monkeypatch.setattr(IteroPay, "find_order", AsyncMock(side_effect=lambda _: remote.copy()))
    response = await web_commerce.create_telegram_sandbox_payment(77111, "p100", "tg-iteropay-drift1234", method="card")
    data = json.loads(response.body)
    assert data["payment_url"] == remote["pay_url"]
    order_id = data["order_id"]
    remote["payment_details"] = {"type": "sbp"}
    async with db_backend.connect() as db:
        await db.execute("UPDATE web_payment_orders SET updated_at_epoch=0 WHERE order_id=?", (order_id,))
        await db.commit()
    status = await web_commerce.telegram_sandbox_payment_status(77111, order_id)
    assert status.status == 409
    assert not json.loads(status.body).get("payment_url")
    assert not (await web_commerce._get_order(order_id))[8]
