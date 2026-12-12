from __future__ import annotations

import pytest

from bot import database
from bot.services.freekassa_service import FreeKassaService


def service(monkeypatch):
    for key, value in {
        "FREEKASSA_MERCHANT_ID": "7012",
        "FREEKASSA_SECRET_WORD": "test-secret",
        "FREEKASSA_SECRET_WORD_2": "test-secret-2",
        "FREEKASSA_API_KEY": "test-key",
    }.items():
        monkeypatch.setenv(key, value)
    instance = FreeKassaService()

    async def lookup(**_kwargs):
        return None

    monkeypatch.setattr(instance, "get_payment", lookup)
    return instance


async def insert_orders(user_id, start, count, provider="freekassa"):
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        for i in range(start, start + count):
            await db.execute(
                "INSERT INTO transactions (order_id, user_id, provider, credits, "
                "amount_rub, status, created_at) VALUES (?, ?, ?, 1, 100, 'pending', ?)",
                (f"{provider}-{i}", user_id, provider, f"2026-01-01 00:{i // 60:02d}:{i % 60:02d}"),
            )
        await db.commit()


@pytest.mark.asyncio
async def test_history_progresses_even_with_new_orders_and_restart(monkeypatch):
    user = await database.get_or_create_user(12345)
    await insert_orders(user.id, 0, 20)
    await insert_orders(user.id, 0, 3, "lava")
    current = service(monkeypatch)
    historical = []
    for cycle in range(10):
        await insert_orders(user.id, 100 + cycle * 4, 4)
        if cycle == 5:
            current = service(monkeypatch)
        rows = await current.poll_pending_transactions(limit=5)
        ids = [row["order_id"] for row in rows]
        assert len(ids) == len(set(ids)) == 5
        assert f"freekassa-{cycle}" in ids
        assert {f"freekassa-{i}" for i in range(100 + cycle * 4, 104 + cycle * 4)} <= set(ids)
        assert all(row["action"] == "not_found" for row in rows)
        historical.extend(row["order_id"] for row in rows if row.get("scan_lane") == "history")
    assert historical == [f"freekassa-{i}" for i in range(10)]
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        count = await (await db.execute("SELECT COUNT(*) FROM transactions WHERE status='pending'")).fetchone()
    assert count[0] == 63


@pytest.mark.asyncio
async def test_history_wraps_without_duplicate_requests(monkeypatch):
    user = await database.get_or_create_user(12345)
    await insert_orders(user.id, 0, 6)
    current = service(monkeypatch)
    seen = []
    for _ in range(3):
        rows = await current.poll_pending_transactions(limit=5)
        assert len({row["order_id"] for row in rows}) == len(rows) == 5
        seen.extend(row["order_id"] for row in rows if row.get("scan_lane") == "history")
    assert seen == ["freekassa-0", "freekassa-1", "freekassa-0"]
    assert await current.poll_pending_transactions(limit=0) == []


@pytest.mark.asyncio
async def test_unverified_history_never_settles_and_one_off_does_not_move_cursor(monkeypatch):
    user = await database.get_or_create_user(12345)
    await insert_orders(user.id, 0, 6)
    current = service(monkeypatch)

    async def wrong_payment(**kwargs):
        return {"merchant_order_id": kwargs["merchant_order_id"], "paid": True,
                "amount": "99.00", "currency": "RUB", "status": "paid"}

    async def complete(_order_id):
        raise AssertionError("unverified payment must not be settled")

    monkeypatch.setattr(current, "get_payment", wrong_payment)
    first = await current.poll_pending_transactions(limit=5, complete_order=complete)
    assert all(row["action"] == "verification_failed" for row in first)
    await current.poll_pending_transactions(limit=5, rotate_history=False, complete_order=complete)
    second = await current.poll_pending_transactions(limit=5, complete_order=complete)
    assert [r["order_id"] for r in second if r.get("scan_lane") == "history"] == ["freekassa-1"]

@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sibling_orders", "expected_action", "expected_status"),
    [
        ([
            {"merchant_order_id": "freekassa-0", "fk_order_id": "111", "status": 0},
            {"merchant_order_id": "freekassa-0", "fk_order_id": "222", "status": 9},
        ], "still_pending", "pending"),
        ([
            {"merchant_order_id": "freekassa-0", "fk_order_id": "111", "status": 1},
            {"merchant_order_id": "freekassa-0", "fk_order_id": "222", "status": 9},
        ], "still_pending", "pending"),
        ([
            {"merchant_order_id": "freekassa-0", "fk_order_id": "111", "status": 8},
            {"merchant_order_id": "freekassa-0", "fk_order_id": "222", "status": 9},
        ], "failed", "failed"),
        (None, "still_pending", "pending"),
    ],
)
async def test_failed_latest_attempt_does_not_close_order_with_payable_or_unverified_sibling(
    monkeypatch, sibling_orders, expected_action, expected_status
):
    user = await database.get_or_create_user(12345)
    await insert_orders(user.id, 0, 1)
    assert await database.remember_freekassa_pending_attempt("freekassa-0", "222")
    current = FreeKassaService()
    current.api_enabled = True

    async def api_post(endpoint, payload):
        assert endpoint == "orders"
        if payload == {"orderId": 222}:
            return {"orders": [{
                "merchant_order_id": "freekassa-0", "fk_order_id": "222",
                "status": 9, "amount": "100.00", "currency": "RUB",
            }]}
        assert payload == {"paymentId": "freekassa-0"}
        return {"orders": sibling_orders} if sibling_orders is not None else None

    monkeypatch.setattr(current, "_api_post", api_post)
    rows = await current.poll_pending_transactions(rotate_history=False)
    assert rows[0]["action"] == expected_action
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        row = await (await db.execute(
            "SELECT status FROM transactions WHERE order_id = ?", ("freekassa-0",)
        )).fetchone()
    assert row[0] == expected_status


@pytest.mark.asyncio
async def test_cursor_schema_uses_native_ddl_on_postgres(monkeypatch):
    from unittest.mock import AsyncMock

    class PgConnection:
        def __init__(self):
            self.execute = AsyncMock(side_effect=AssertionError("generic CREATE is skipped"))
            self.execute_native_ddl = AsyncMock()

    monkeypatch.setattr(database.db_backend, "is_postgres", lambda: True)
    connection = PgConnection()
    await database._ensure_freekassa_reconcile_schema(connection)
    connection.execute.assert_not_awaited()
    connection.execute_native_ddl.assert_awaited_once()
    statement = connection.execute_native_ddl.await_args.args[0]
    assert "CREATE TABLE IF NOT EXISTS freekassa_reconcile_cursor" in statement



@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("statuses", "expected"),
    [([0, "0"], "still_pending"), ([0, 1], "not_found"), ([0, None], "not_found")],
)
async def test_multiple_provider_attempts_keep_order_pending(monkeypatch, statuses, expected):
    from unittest.mock import AsyncMock

    user = await database.get_or_create_user(12345)
    await insert_orders(user.id, 0, 1)
    current = FreeKassaService()
    current.api_enabled = True
    orders = [
        {"merchant_order_id": "freekassa-0", "fk_order_id": i, "status": status}
        for i, status in enumerate(statuses, start=1)
    ]
    monkeypatch.setattr(current, "_api_post", AsyncMock(return_value={"orders": orders}))
    complete = AsyncMock()
    rows = await current.poll_pending_transactions(rotate_history=False, complete_order=complete)
    assert rows[0]["action"] == expected
    complete.assert_not_awaited()


@pytest.mark.asyncio
async def test_empty_lookups_separate_merchant_and_provider_ids(monkeypatch):
    from unittest.mock import AsyncMock

    user = await database.get_or_create_user(12345)
    await insert_orders(user.id, 0, 2)
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        await db.execute("UPDATE transactions SET payment_id = order_id")
        await db.execute("UPDATE transactions SET payment_id = '992' WHERE order_id = 'freekassa-1'")
        await db.commit()
    monkeypatch.setenv("FREEKASSA_MERCHANT_ID", "7012")
    monkeypatch.setenv("FREEKASSA_API_KEY", "fixture")
    monkeypatch.setenv("FREEKASSA_SECRET_WORD", "fixture")
    monkeypatch.setenv("FREEKASSA_SECRET_WORD_2", "fixture")
    client = FreeKassaService()
    monkeypatch.setattr(client, "_api_post", AsyncMock(return_value={"orders": []}))
    complete = AsyncMock()
    rows = await client.poll_pending_transactions(limit=2, complete_verified_order=complete)
    assert {(row["lookup_key"], row["lookup_reason"]) for row in rows} == {
        ("orderId", "empty_orders"), ("paymentId", "empty_orders"),
    }
    complete.assert_not_awaited()


def test_manual_review_reports_only_opaque_order_references():
    from bot.handlers.freekassa_payments import _manual_review_refs

    rows = [
        {"order_id": "private-order", "lookup_reason": "ambiguous_identity"},
        {"order_id": "other-order", "lookup_reason": "empty_orders"},
        {"order_id": "paid-order", "action": "verification_failed"},
    ]
    refs = _manual_review_refs(rows)
    assert len(refs) == 2
    assert all(len(ref) == 12 and "order" not in ref for ref in refs)
    assert refs == _manual_review_refs(rows)
