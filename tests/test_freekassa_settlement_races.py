from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import web

from bot import database
from bot.handlers import freekassa_payments as payments
from bot.services.freekassa_service import (
    FreeKassaService,
    build_notification_signature,
)

ORDER = "fixture-paid-race"
TELEGRAM = 900001211
AMOUNT = "100.00"
MERCHANT = "7012"
SECRET = "fixture-notification-word"


class FixtureWebhook:
    remote = "127.0.0.1"

    def __init__(self, payment_id, bot):
        self.headers = {}
        self.app = {"bot": bot}
        self.payment_id = payment_id

    async def post(self):
        return {
            "MERCHANT_ID": MERCHANT, "AMOUNT": AMOUNT, "MERCHANT_ORDER_ID": ORDER,
            "SIGN": build_notification_signature(MERCHANT, AMOUNT, SECRET, ORDER),
            "intid": self.payment_id,
        }


def payment_callback(bot):
    return SimpleNamespace(
        data=f"check_freekassa_{ORDER}", from_user=SimpleNamespace(id=TELEGRAM),
        bot=bot, answer=AsyncMock(), message=SimpleNamespace(edit_text=AsyncMock()),
    )


@pytest.fixture
def local_service(monkeypatch):
    for key, value in {
        "FREEKASSA_MERCHANT_ID": MERCHANT, "FREEKASSA_SECRET_WORD": "fixture-payment-word",
        "FREEKASSA_SECRET_WORD_2": SECRET, "FREEKASSA_ALLOWED_IPS": "127.0.0.1", "FREEKASSA_VERIFY_IP": "1",
        "FREEKASSA_API_KEY": "fixture-not-a-real-key", "FREEKASSA_CURRENCY": "RUB",
    }.items():
        monkeypatch.setenv(key, value)
    service = FreeKassaService()
    monkeypatch.setattr(service, "_api_post", AsyncMock(side_effect=AssertionError("never contact a provider")))
    monkeypatch.setattr(payments, "freekassa_service", service)
    monkeypatch.setattr(payments, "_notify_user", AsyncMock())
    return service


async def fixture_order():
    user = await database.get_or_create_user(TELEGRAM)
    assert await database.create_transaction(ORDER, user.id, ORDER, "freekassa", 10, 100)
    return user


async def wallet_and_notifications(user_id):
    async with database.db_backend.connect(database.DATABASE_PATH) as conn:
        balance = await (await conn.execute("SELECT credits FROM users WHERE id=?", (user_id,))).fetchone()
        notices = await (await conn.execute("SELECT COUNT(*) FROM miniapp_notifications WHERE user_id=?", (user_id,))).fetchone()
    return float(balance[0]), int(notices[0])


@pytest.mark.asyncio
async def test_duplicate_verified_attempt_does_not_replace_receipt_or_recredit(local_service):
    user = await fixture_order()
    initial, _ = await wallet_and_notifications(user.id)
    bot = object()
    first = await payments.handle_freekassa_webhook(FixtureWebhook("121", bot))
    duplicate = await payments.handle_freekassa_webhook(FixtureWebhook("122", bot))
    assert [first.status, duplicate.status] == [200, 200]
    assert [first.text, duplicate.text] == ["YES", "YES"]
    saved = await database.get_transaction_by_order(ORDER)
    assert saved.status == "completed" and saved.payment_id == "121"
    assert await wallet_and_notifications(user.id) == (initial + 10, 1)
    payments._notify_user.assert_awaited_once()


@pytest.mark.asyncio
async def test_failed_manual_lookup_cannot_overwrite_concurrent_verified_completion(monkeypatch, local_service):
    user = await fixture_order()
    initial, _ = await wallet_and_notifications(user.id)
    bot = object()
    callback = payment_callback(bot)
    lookup_reached = asyncio.Event()
    webhook_completed = asyncio.Event()

    async def late_failed_attempt(**_kwargs):
        lookup_reached.set()
        await webhook_completed.wait()
        return {"paid": False, "failed": True, "status": "failed"}

    monkeypatch.setattr(local_service, "get_payment", late_failed_attempt)
    manual = asyncio.create_task(payments.check_freekassa_payment(callback))
    try:
        await asyncio.wait_for(lookup_reached.wait(), timeout=3)
        response = await payments.handle_freekassa_webhook(FixtureWebhook("121", bot))
        assert response.status == 200 and response.text == "YES"
    finally:
        webhook_completed.set()
        await asyncio.wait_for(manual, timeout=3)
    saved = await database.get_transaction_by_order(ORDER)
    assert saved.status == "completed" and saved.payment_id == "121"
    assert await wallet_and_notifications(user.id) == (initial + 10, 1)
    callback.message.edit_text.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "message"),
    [
        (None, "Платёж ещё не подтверждён. KASSA уведомит бот автоматически."),
        ({"paid": False, "failed": False, "status": "new"}, "Платёж ещё в обработке"),
    ],
)
async def test_unknown_and_pending_are_distinct_and_do_not_mutate_wallet(
    monkeypatch, local_service, response, message,
):
    user = await fixture_order()
    initial_balance, initial_notices = await wallet_and_notifications(user.id)
    callback = payment_callback(object())
    monkeypatch.setattr(local_service, "get_payment", AsyncMock(return_value=response))
    await payments.check_freekassa_payment(callback)
    callback.answer.assert_awaited_once_with(message, show_alert=True)
    saved = await database.get_transaction_by_order(ORDER)
    assert saved.status == "pending" and saved.payment_id == ORDER
    assert await wallet_and_notifications(user.id) == (initial_balance, initial_notices)


@pytest.mark.asyncio
async def test_simultaneous_verified_notifications_bind_the_attempt_that_won_credit(local_service):
    user = await fixture_order()
    initial, _ = await wallet_and_notifications(user.id)
    bot = object()
    events = await asyncio.gather(
        payments.handle_freekassa_webhook(FixtureWebhook("121", bot)),
        payments.handle_freekassa_webhook(FixtureWebhook("122", bot)),
    )
    assert all(event.status == 200 and event.text == "YES" for event in events)
    saved = await database.get_transaction_by_order(ORDER)
    assert saved.status == "completed" and saved.payment_id in {"121", "122"}
    assert await wallet_and_notifications(user.id) == (initial + 10, 1)
    payments._notify_user.assert_awaited_once()


def checkout_request():
    method_id = payments.FREEKASSA_CARD_RUB_METHOD_ID
    return SimpleNamespace(
        method="POST",
        remote="127.0.0.1",
        headers={},
        post=AsyncMock(return_value={
            "o": ORDER, "i": str(method_id), "s": payments._checkout_signature(ORDER, method_id),
            "email": "fixture@example.test",
        }),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("checkout_ok", [True, False])
async def test_late_checkout_response_does_not_replace_verified_receipt(monkeypatch, local_service, checkout_ok):
    user = await fixture_order()
    initial, _ = await wallet_and_notifications(user.id)
    checkout_started = asyncio.Event()
    release_checkout = asyncio.Event()

    async def create_checkout(**_kwargs):
        checkout_started.set()
        await release_checkout.wait()
        return {"ok": checkout_ok, "payment_id": "unpaid-2", "payment_url": "https://example.test/unpaid-2"}

    create_payment = AsyncMock(side_effect=create_checkout)
    monkeypatch.setattr(local_service, "create_payment", create_payment)
    checkout = asyncio.create_task(payments.handle_freekassa_checkout(checkout_request()))
    try:
        await asyncio.wait_for(checkout_started.wait(), timeout=3)
        confirmed = await payments.handle_freekassa_webhook(FixtureWebhook("paid-1", object()))
        assert confirmed.status == 200 and confirmed.text == "YES"
    finally:
        release_checkout.set()
    response = await asyncio.wait_for(checkout, timeout=3)
    assert response.status == 200
    assert "Оплата уже подтверждена" in response.text
    assert "Location" not in response.headers and "https://example.test/unpaid-2" not in response.text
    create_payment.assert_awaited_once()
    local_service._api_post.assert_not_awaited()
    saved = await database.get_transaction_by_order(ORDER)
    assert saved.status == "completed" and saved.payment_id == "paid-1"
    assert await wallet_and_notifications(user.id) == (initial + 10, 1)
    payments._notify_user.assert_awaited_once()


@pytest.mark.asyncio
async def test_pending_checkout_keeps_normal_redirect_without_adding_credits(monkeypatch, local_service):
    user = await fixture_order()
    initial, notices = await wallet_and_notifications(user.id)
    create_payment = AsyncMock(return_value={
        "ok": True, "payment_id": "unpaid-1", "payment_url": "https://example.test/unpaid-1",
    })
    monkeypatch.setattr(local_service, "create_payment", create_payment)
    with pytest.raises(web.HTTPSeeOther) as response:
        await payments.handle_freekassa_checkout(checkout_request())
    assert response.value.location == "https://example.test/unpaid-1"
    create_payment.assert_awaited_once()
    saved = await database.get_transaction_by_order(ORDER)
    assert saved.status == "pending" and saved.payment_id == "unpaid-1"
    assert await wallet_and_notifications(user.id) == (initial, notices)



@pytest.mark.asyncio
async def test_failed_latest_attempt_keeps_order_open_for_older_paid_webhook(monkeypatch, local_service):
    user = await fixture_order()
    initial, _ = await wallet_and_notifications(user.id)
    bot = object()
    async with database.db_backend.connect(database.DATABASE_PATH) as conn:
        await conn.execute(
            "UPDATE transactions SET payment_id=? WHERE order_id=?", ("222", ORDER)
        )
        await conn.commit()

    monkeypatch.setattr(
        local_service,
        "get_payment",
        AsyncMock(return_value={
            "paid": False, "failed": True, "status": "cancelled",
            "merchant_order_id": ORDER, "other_attempts_open": True,
        }),
    )
    callback = payment_callback(bot)
    await payments.check_freekassa_payment(callback)
    callback.answer.assert_awaited_once_with("Платёж ещё в обработке", show_alert=True)
    saved = await database.get_transaction_by_order(ORDER)
    assert saved.status == "pending" and saved.payment_id == "222"

    response = await payments.handle_freekassa_webhook(FixtureWebhook("111", bot))
    assert response.status == 200 and response.text == "YES"
    saved = await database.get_transaction_by_order(ORDER)
    assert saved.status == "completed" and saved.payment_id == "111"
    assert await wallet_and_notifications(user.id) == (initial + 10, 1)
    payments._notify_user.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("lookup", ["manual", "reconciler"])
@pytest.mark.parametrize("old_attempt", [None, ORDER, "attempt-A"])
async def test_failed_old_attempt_does_not_close_new_checkout(monkeypatch, local_service, lookup, old_attempt):
    user = await fixture_order()
    initial, _ = await wallet_and_notifications(user.id)
    async with database.db_backend.connect(database.DATABASE_PATH) as conn:
        await conn.execute("UPDATE transactions SET payment_id=? WHERE order_id=?", (old_attempt, ORDER))
        await conn.commit()

    lookup_started = asyncio.Event()
    new_attempt_bound = asyncio.Event()

    async def lookup_old_attempt(*, merchant_order_id, provider_order_id):
        assert merchant_order_id == ORDER and provider_order_id == old_attempt
        lookup_started.set()
        await new_attempt_bound.wait()
        return {"failed": True, "status": "failed", "merchant_order_id": ORDER}

    monkeypatch.setattr(local_service, "get_payment", AsyncMock(side_effect=lookup_old_attempt))
    create_payment = AsyncMock(return_value={
        "ok": True, "payment_id": "attempt-B", "payment_url": "https://example.test/attempt-B",
    })
    monkeypatch.setattr(local_service, "create_payment", create_payment)
    callback = payment_callback(object())
    run_lookup = (
        payments.check_freekassa_payment(callback) if lookup == "manual"
        else local_service.poll_pending_transactions(rotate_history=False)
    )
    pending = asyncio.create_task(run_lookup)
    try:
        await asyncio.wait_for(lookup_started.wait(), timeout=3)
        with pytest.raises(web.HTTPSeeOther) as response:
            await payments.handle_freekassa_checkout(checkout_request())
        assert response.value.location == "https://example.test/attempt-B"
    finally:
        new_attempt_bound.set()
    status = await asyncio.wait_for(pending, timeout=3)
    if lookup == "manual":
        callback.answer.assert_awaited_once_with("Платёж ещё в обработке", show_alert=True)
    else:
        assert status[0]["action"] == "already_updated"
    row = await database.get_transaction_by_order(ORDER)
    assert row.status == "pending" and row.payment_id == "attempt-B"

    for _ in range(2):
        notification = await payments.handle_freekassa_webhook(FixtureWebhook("attempt-B", object()))
        assert notification.status == 200 and notification.text == "YES"
    row = await database.get_transaction_by_order(ORDER)
    assert row.status == "completed" and row.payment_id == "attempt-B"
    assert await wallet_and_notifications(user.id) == (initial + 10, 1)
    create_payment.assert_awaited_once()
    local_service.get_payment.assert_awaited_once()
    local_service._api_post.assert_not_awaited()
    payments._notify_user.assert_awaited_once()


@pytest.mark.asyncio
async def test_null_pending_attempt_is_failed_only_by_null_expected_id():
    await fixture_order()
    async with database.db_backend.connect(database.DATABASE_PATH) as conn:
        await conn.execute("UPDATE transactions SET payment_id=NULL WHERE order_id=?", (ORDER,))
        await conn.commit()
    assert not await database.mark_freekassa_failed_if_pending(ORDER, expected_payment_id=ORDER)
    assert await database.mark_freekassa_failed_if_pending(ORDER, expected_payment_id=None)
    row = await database.get_transaction_by_order(ORDER)
    assert row.status == "failed" and row.payment_id is None
