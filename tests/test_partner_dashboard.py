from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from bot import database
from bot import db as db_backend
from bot.partner_dashboard import _iso, _search_pattern, get_partner_dashboard


@pytest.mark.asyncio
async def test_dashboard_scopes_two_lines_and_uses_ledger_not_current_rates():
    owner = await database.get_or_create_user(910001)
    direct = await database.get_or_create_user(910002)
    indirect = await database.get_or_create_user(910003)
    outsider = await database.get_or_create_user(910004)
    async with db_backend.connect() as conn:
        await conn.execute("UPDATE users SET referred_by=? WHERE id=?", (owner.id, direct.id))
        await conn.execute("UPDATE users SET referred_by=? WHERE id=?", (direct.id, indirect.id))
        await conn.commit()
    for user, order in [(direct, "cabinet-l1"), (indirect, "cabinet-l2"), (outsider, "cabinet-outsider")]:
        await database.create_transaction(order, user.id, order, "test", 25, 1000)
        assert (await database.complete_payment_atomic(order))["ok"]
    async with db_backend.connect() as conn:
        await conn.execute("UPDATE partner_commissions SET created_at='2026-12-07 21:05:00', amount_rub=123.45, percent=12.345 WHERE order_id='cabinet-l1' AND referrer_id=?", (owner.id,))
        await conn.execute("UPDATE partner_commissions SET created_at='2026-12-06 10:00:00' WHERE order_id='cabinet-l2' AND referrer_id=?", (owner.id,))
        await conn.commit()
    now = datetime(2026, 12, 8, 12, tzinfo=UTC)
    result = await get_partner_dashboard(owner.id, now=now)
    assert result["team_counts"] == {"level1": 1, "level2": 1}
    assert result["periods"]["today"]["level1"]["commission_rub"] == 123.45
    assert result["periods"]["today"]["level2"]["payments"] == 0
    assert result["periods"]["week"]["turnover_rub"] == 2000
    assert result["periods"]["all"]["level2"]["payments"] == 1
    assert result["entries"][0]["id"] == str(direct.id)
    assert "telegram_id" not in result["entries"][0]
    second = await get_partner_dashboard(owner.id, now=now, detail="payments", level=2)
    assert len(second["entries"]) == 1
    assert second["entries"][0]["member_id"] == str(indirect.id)
    unrelated = await get_partner_dashboard(outsider.id, now=now, detail="payments")
    assert unrelated["entries"] == []


@pytest.mark.asyncio
async def test_dashboard_preserves_balance_and_flags_missing_history():
    user = await database.get_or_create_user(910010)
    async with db_backend.connect() as conn:
        await conn.execute("UPDATE users SET partner_balance_rub=300, partner_total_revenue_rub=1000 WHERE id=?", (user.id,))
        await conn.execute("INSERT INTO partner_withdrawals(user_id, amount_rub, method, requisites, status) VALUES (?, 100, 'test', 'private', 'requested')", (user.id,))
        await conn.commit()
    result = await get_partner_dashboard(user.id, detail="withdrawals")
    assert result["available_rub"] == 200
    assert result["pending_rub"] == 100
    assert not result["ledger_totals_match"]
    assert result["periods"]["all"]["income_rub"] == 0
    assert result["entries"][0]["amount_rub"] == 100
    assert "requisites" not in result["entries"][0]


def test_legacy_postgres_local_timestamp_is_converted_using_source_timezone():
    assert _iso("2026-07-01 21:30:00", ZoneInfo("Europe/London")) == "2026-07-01T20:30:00+00:00"
    assert _iso("bad legacy value", UTC) is None


def test_search_pattern_escapes_wildcards():
    assert _search_pattern("@A_B%!") == "%a!_b!%!!%"


@pytest.mark.asyncio
async def test_history_gap_is_not_added_to_earnings_or_balance():
    owner = await database.get_or_create_user(910020)
    payer = await database.get_or_create_user(910021)
    async with db_backend.connect() as conn:
        await conn.execute("UPDATE users SET referred_by=? WHERE id=?", (owner.id, payer.id))
        await conn.execute(
            "INSERT INTO referrals(referrer_id,referred_id,created_at) VALUES (?,?,'2026-07-01 10:00:00')",
            (owner.id, payer.id),
        )
        await conn.execute(
            """INSERT INTO transactions(order_id,user_id,payment_id,provider,credits,amount_rub,status,created_at)
               VALUES ('historic-gap', ?, 'historic-gap', 'test', 25, 1000, 'completed', '2026-07-02 10:00:00')""",
            (payer.id,),
        )
        await conn.commit()
    data = await get_partner_dashboard(owner.id, now=datetime(2026, 12, 8, 12, tzinfo=UTC))
    assert data["ledger_totals_match"]
    assert data["history_coverage"]["status"] == "incomplete"
    assert data["history_coverage"]["unmatched_direct_payments"] == 1
    assert data["history_coverage"]["unmatched_direct_turnover_rub"] == 1000
    assert data["periods"]["all"]["income_rub"] == 0
    assert data["available_rub"] == 0


@pytest.mark.asyncio
async def test_repeat_history_is_owner_scoped_and_counted_by_credit_date():
    author = await database.get_or_create_user(910030)
    repeater = await database.get_or_create_user(910031)
    outsider = await database.get_or_create_user(910032)
    async with db_backend.connect() as conn:
        for actor, date, reward in [
            (author.id, "2026-12-07 21:05:00", 5),
            (author.id, "2026-11-20 10:00:00", 10),
            (outsider.id, "2026-12-08 10:00:00", 99),
        ]:
            await conn.execute(
                """INSERT INTO prompt_repeat_events(author_id,repeater_id,source_type,source_id,credits_spent,amount_rub,created_at)
                   VALUES (?,?,'test',1,5,?,?)""",
                (actor, repeater.id, reward, date),
            )
        await conn.commit()
    now = datetime(2026, 12, 8, 12, tzinfo=UTC)
    result = await get_partner_dashboard(author.id, detail="repeats", period="today", now=now)
    assert result["periods"]["today"]["repeat_count"] == 1
    assert result["periods"]["today"]["income_rub"] == 5
    assert result["periods"]["all"]["repeat_count"] == 2
    assert result["periods"]["all"]["repeat_rub"] == 15
    assert result["periods"]["all"]["purchase_count"] == 0
    assert len(result["entries"]) == 1
    assert result["entries"][0]["amount_rub"] == 5
    assert result["entries"][0]["credits_spent"] == 5
    assert "repeater_id" not in result["entries"][0]
    assert "telegram_id" not in result["entries"][0]
    assert result["available_rub"] == 0
    async with db_backend.connect() as conn:
        await conn.execute("UPDATE prompt_repeat_events SET credits_spent=NULL WHERE author_id=?", (author.id,))
        await conn.commit()
    missing = await get_partner_dashboard(author.id, detail="repeats", period="today", now=now)
    assert missing["entries"][0]["credits_spent"] is None
    assert missing["entries"][0]["amount_rub"] == 5

@pytest.mark.asyncio
async def test_dashboard_lists_historical_purchases_without_fabricating_income():
    owner = await database.get_or_create_user(910040)
    direct = await database.get_or_create_user(910041)
    indirect = await database.get_or_create_user(910042)
    outsider = await database.get_or_create_user(910043)
    async with db_backend.connect() as conn:
        for parent, child in [(owner, direct), (direct, indirect)]:
            await conn.execute("UPDATE users SET referred_by=? WHERE id=?", (parent.id, child.id))
            await conn.execute(
                "INSERT INTO referrals(referrer_id,referred_id,created_at) VALUES (?,?,'2026-07-01 10:00:00')",
                (parent.id, child.id),
            )
        for payer, order, amount, status, date in [
            (direct, "old-direct", 100, "completed", "2026-07-02 10:00:00"),
            (indirect, "old-indirect", 200, "completed", "2026-07-03 10:00:00"),
            (direct, "before-attachment", 400, "completed", "2026-06-30 10:00:00"),
            (direct, "failed-invoice", 800, "failed", "2026-07-02 10:00:00"),
            (outsider, "other-account", 1600, "completed", "2026-07-02 10:00:00"),
        ]:
            await conn.execute(
                """INSERT INTO transactions(order_id,user_id,payment_id,provider,credits,amount_rub,status,created_at)
                   VALUES (?, ?, ?, 'test', 25, ?, ?, ?)""",
                (order, payer.id, order, amount, status, date),
            )
        await conn.commit()
    now = datetime(2026, 12, 9, 12, tzinfo=UTC)
    data = await get_partner_dashboard(owner.id, now=now)
    assert data["periods"]["all"]["purchase_count"] == 2
    assert data["periods"]["all"]["turnover_rub"] == 300
    assert data["periods"]["all"]["income_rub"] == 0
    assert data["available_rub"] == 0
    assert data["recorded_turnover_rub"] == 0
    assert data["entries"][0]["payments"] == 1
    assert data["entries"][0]["turnover_rub"] == 100
    for level, amount in [(1, 100), (2, 200)]:
        page = await get_partner_dashboard(owner.id, now=now, detail="payments", level=level)
        assert len(page["entries"]) == 1
        entry = page["entries"][0]
        assert entry["turnover_rub"] == amount
        assert entry["commission_recorded"] is False
        assert entry["commission_rub"] is None
        assert entry["percent"] is None
    # A conflicting historical beneficiary must not be reattributed to this owner.
    async with db_backend.connect() as conn:
        await conn.execute(
            """INSERT INTO partner_commissions(transaction_id,order_id,referrer_id,referred_id,level,
                   base_amount_rub,percent,amount_rub,created_at)
               SELECT id,order_id,?,?,1,amount_rub,10,10,created_at
               FROM transactions WHERE order_id='old-direct'""",
            (outsider.id, direct.id),
        )
        await conn.commit()
    scoped = await get_partner_dashboard(owner.id, now=now, detail="payments", level=1)
    assert scoped["entries"] == []
    assert scoped["periods"]["all"]["purchase_count"] == 1
    assert scoped["available_rub"] == 0
    recent = await get_partner_dashboard(owner.id, now=now, detail="payments", period="today")
    assert recent["entries"] == []
