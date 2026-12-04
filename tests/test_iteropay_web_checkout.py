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
from bot.services.iteropay import IteroPay, IteroPayError, signature
from bot.services.lava_service import lava_service
from bot.shared_accounts.wallet import WalletService


async def account(subject):
    session = await web_auth._complete_identity(
        SimpleNamespace(), "yandex", subject,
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
@pytest.mark.parametrize("mode,lose_response", [("test", False), ("live", True)])
async def test_iteropay_checkout_and_recovery_credit_only_verified_owner(
    monkeypatch, mode, lose_response,
):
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
        "amount": "1500.01", "status": "processing", "livemode": mode == "live",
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
    owner, cookie = await account("iteropay-test-owner")
    stranger, other = await account("iteropay-test-stranger")
    app = web.Application()
    web_auth.setup_web_auth_routes(app, "/mini-app")
    prefix = "/mini-app/api/web-auth/web-payments"
    payload = {"request_key": "iteropay-test-checkout-1", "package_id": "p100",
               "iteropay_mode": mode}
    async with TestClient(TestServer(app)) as client:
        catalog = await client.get(prefix + "/packages", headers=auth(cookie))
        assert [method["provider"] for method in (await catalog.json())["methods"]] == ["lava", "iteropay"]
        lava = await client.post(prefix + "/create", headers=auth(cookie), json={
            "request_key": "lava-existing-checkout-1", "package_id": "p100", "email": "buyer@example.com",
        })
        assert (await lava.json())["payment_url"] == "https://gate.lava.top/payment/demo"
        assert lava_create.await_count == 1
        assert create_mock.await_count == 0
        wrong_mode = "test" if mode == "live" else "live"
        rejected = await client.post(prefix + "/create", json={**payload, "iteropay_mode": wrong_mode},
                                     headers=auth(cookie))
        assert rejected.status == 409
        response = await client.post(prefix + "/create", json=payload, headers=auth(cookie))
        assert response.status == (503 if lose_response else 200)
        order = await response.json()
        assert order["order_id"] == remote["external_id"]
        status_url = prefix + "/status?order_id=" + order["order_id"]
        if not lose_response:
            assert order["payment_url"] is None
            repeat = await client.post(prefix + "/create", json=payload, headers=auth(cookie))
            assert (await repeat.json())["order_id"] == order["order_id"]
            async with db_backend.connect() as db:
                await db.execute("UPDATE web_payment_orders SET updated_at_epoch=0 WHERE order_id=?",
                                 (order["order_id"],))
                await db.commit()
            remote["status"] = "pending"
            ready = await client.get(status_url, headers=auth(cookie))
            assert (await ready.json())["payment_url"] == remote["pay_url"]
        assert create_mock.await_count == 1
        assert (await client.get(status_url, headers=auth(other))).status == 404

        # A valid provider signature on a callback is insufficient if the
        # current provider-side amount no longer matches the original order.
        remote.update(status="succeeded", amount="1500.00")
        raw = json.dumps({
            "id": "evt_test_1", "type": "payin.succeeded", "livemode": mode == "live",
            "data": {"id": remote["id"], "external_id": order["order_id"]},
        }).encode()
        stamp = str(int(time.time()))
        mac = hmac.new(b"whsec_fake", stamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
        headers = {"X-DP-Mode": mode, "X-DP-Event-Id": "evt_test_1",
                   "X-DP-Event-Type": "payin.succeeded", "X-DP-Signature": f"t={stamp},v1={mac}"}
        callback_url = prefix + "/iteropay/" + mode
        assert (await client.post(callback_url, data=raw + b" ", headers=headers)).status == 401
        assert (await client.post(callback_url, data=raw, headers=headers)).status == 409
        scope = "sandbox" if mode == "test" else "live"
        assert (await WalletService(scope).snapshot(owner))["balance"]["available"] == "0.0000"

        remote["amount"] = "1500.01"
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
        other_scope = "live" if scope == "sandbox" else "sandbox"
        assert (await WalletService(other_scope).snapshot(owner))["balance"]["available"] == "0.0000"
        assert (await WalletService(scope).snapshot(stranger))["balance"]["available"] == "0.0000"
