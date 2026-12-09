import asyncio
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import pytest

pytestmark = pytest.mark.skipif(
    os.getenv("PARTNER_POSTGRES_TEST") != "1",
    reason="requires the dedicated PostgreSQL partner-approval CI job",
)


async def _bootstrap_production_like_partner_schema() -> None:
    """Create only the legacy tables required by the partner/referral runtime.

    Production PostgreSQL is an existing schema. The compatibility adapter does
    not support cold-starting the entire SQLite DDL on an empty PostgreSQL DB,
    so this focused CI job recreates the pre-existing contract explicitly and
    then exercises all feature operations through db_backend.connect().
    """

    import psycopg

    dsn = os.environ["DATABASE_URL"]
    async with await psycopg.AsyncConnection.connect(dsn) as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id BIGSERIAL PRIMARY KEY,
                    telegram_id BIGINT UNIQUE NOT NULL,
                    credits DOUBLE PRECISION DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    username TEXT,
                    first_name TEXT,
                    last_name TEXT,
                    referral_code TEXT UNIQUE,
                    referred_by BIGINT REFERENCES users(id),
                    referral_earned DOUBLE PRECISION DEFAULT 0,
                    has_paid BOOLEAN DEFAULT FALSE,
                    partner_agreed_at TIMESTAMP,
                    partner_total_revenue_rub DOUBLE PRECISION DEFAULT 0,
                    partner_balance_rub DOUBLE PRECISION DEFAULT 0,
                    partner_withdrawn_rub DOUBLE PRECISION DEFAULT 0,
                    prompt_repeat_balance_rub DOUBLE PRECISION DEFAULT 0,
                    prompt_repeat_total_rub DOUBLE PRECISION DEFAULT 0,
                    partner_tier TEXT DEFAULT 'basic',
                    channel_url TEXT,
                    photo_url TEXT,
                    is_banned INTEGER DEFAULT 0,
                    banned_at TIMESTAMP,
                    banned_by_telegram_id BIGINT
                )
                """
            )
            await cur.execute(
                """
                CREATE TABLE IF NOT EXISTS transactions (
                    id BIGSERIAL PRIMARY KEY,
                    user_id BIGINT NOT NULL REFERENCES users(id),
                    status TEXT DEFAULT 'pending',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            await cur.execute(
                """
                CREATE TABLE IF NOT EXISTS referrals (
                    id BIGSERIAL PRIMARY KEY,
                    referrer_id BIGINT NOT NULL REFERENCES users(id),
                    referred_id BIGINT NOT NULL REFERENCES users(id),
                    bonus_credits DOUBLE PRECISION DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(referrer_id, referred_id)
                )
                """
            )

            # postgres_aiosqlite's compatibility bootstrap expects these legacy
            # tables to exist before its first connection and normalizes costs.
            await cur.execute(
                """
                CREATE TABLE IF NOT EXISTS generation_tasks (
                    id BIGSERIAL PRIMARY KEY,
                    cost DOUBLE PRECISION DEFAULT 0,
                    user_id BIGINT REFERENCES users(id),
                    is_public_feed BOOLEAN DEFAULT FALSE,
                    status TEXT DEFAULT 'pending',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            await cur.execute(
                """
                CREATE TABLE IF NOT EXISTS generation_history (
                    id BIGSERIAL PRIMARY KEY,
                    cost DOUBLE PRECISION DEFAULT 0
                )
                """
            )
            await cur.execute(
                """
                CREATE TABLE IF NOT EXISTS batch_jobs (
                    id BIGSERIAL PRIMARY KEY,
                    total_cost DOUBLE PRECISION DEFAULT 0
                )
                """
            )
            await cur.execute(
                """
                CREATE TABLE IF NOT EXISTS user_prompts (
                    id BIGSERIAL PRIMARY KEY,
                    preview_url TEXT,
                    status TEXT DEFAULT 'pending'
                )
                """
            )
        from bot.partner_policy import init_partner_policy_tables

        await init_partner_policy_tables(conn)
        await conn.commit()


@pytest.mark.asyncio
async def test_open_partner_eligibility_and_history_on_postgres():
    from bot import database
    from bot import db as db_backend
    from bot.services import partner_approval_service as approval
    from bot.services import referral_service

    assert db_backend.is_postgres() is True
    await _bootstrap_production_like_partner_schema()
    await approval.ensure_partner_approval_schema()
    referrer = await database.get_or_create_user(98100001)
    visitor = await database.get_or_create_user(98100002)

    submissions = await asyncio.gather(
        approval.submit_partner_application(referrer.telegram_id, source="miniapp"),
        approval.submit_partner_application(referrer.telegram_id, source="telegram_bot"),
    )
    assert all(result["is_partner"] and not result["created"] for result in submissions)
    assert all(result["application_id"] is None for result in submissions)
    assert (await database.get_or_create_user(referrer.telegram_id)).partner_agreed_at is None

    # Simulate an untouched application that predates the open-access policy.
    async with db_backend.connect() as db:
        await db.execute(
            """INSERT INTO partner_applications (user_id, status, source)
               VALUES (?, 'rejected', 'legacy')""",
            (referrer.id,),
        )
        await db.commit()
        cursor = await db.execute("SELECT id FROM partner_applications WHERE user_id = ?", (referrer.id,))
        application_id = int((await cursor.fetchone())[0])
    original = await approval.get_partner_application(application_id)
    state = await approval.get_partner_application_state(referrer.telegram_id)
    assert state["is_partner"] is True
    assert state["application_status"] == "rejected"
    results = await asyncio.gather(
        approval.review_partner_application(application_id, approve=True, admin_telegram_id=999999999),
        approval.submit_partner_application(referrer.telegram_id, source="miniapp"),
    )
    assert results[0]["reason"] == "activation_not_required"
    assert results[1]["created"] is False
    assert await approval.get_partner_application(application_id) == original
    assert (await database.get_or_create_user(referrer.telegram_id)).partner_agreed_at is None

    approval.install_partner_referral_approval_guard()
    attached = await referral_service.process_referral_click(
        visitor.telegram_id, referrer.referral_code, source="postgres-test",
    )
    assert attached.attached is True
    assert attached.reason == "attached"


@pytest.mark.asyncio
async def test_legacy_partner_is_grandfathered_on_postgres():
    from bot import database
    from bot import db as db_backend
    from bot.services import partner_approval_service as approval

    assert db_backend.is_postgres() is True
    await _bootstrap_production_like_partner_schema()
    await approval.ensure_partner_approval_schema()

    user = await database.get_or_create_user(98100003)
    assert await database.accept_partner_agreement(user.telegram_id) is True

    state = await approval.get_partner_application_state(user.telegram_id)
    submit = await approval.submit_partner_application(user.telegram_id, source="postgres-test")

    assert state["status"] == approval.PARTNER_APPLICATION_APPROVED
    assert state["is_partner"] is True
    assert state["application_id"] is None
    assert submit["created"] is False
    assert submit["status"] == approval.PARTNER_APPLICATION_APPROVED


@pytest.mark.asyncio
async def test_dashboard_projection_on_postgres(monkeypatch):
    import psycopg

    from bot import database
    from bot import db as db_backend
    from bot.partner_dashboard import get_partner_dashboard

    await _bootstrap_production_like_partner_schema()
    async with await psycopg.AsyncConnection.connect(os.environ["DATABASE_URL"]) as conn:
        await conn.execute("ALTER TABLE transactions ADD COLUMN IF NOT EXISTS amount_rub REAL")
        await conn.execute("ALTER TABLE transactions ADD COLUMN IF NOT EXISTS order_id TEXT")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS prompt_repeat_events (
                id BIGSERIAL PRIMARY KEY, author_id BIGINT NOT NULL REFERENCES users(id),
                repeater_id BIGINT NOT NULL REFERENCES users(id), source_type TEXT NOT NULL,
                source_id BIGINT NOT NULL, repeat_task_id TEXT, credits_spent INTEGER DEFAULT 0,
                amount_rub REAL NOT NULL DEFAULT 10, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS partner_withdrawals (
                id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(id),
                amount_rub REAL NOT NULL, method TEXT NOT NULL, requisites TEXT,
                status TEXT DEFAULT 'requested', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await conn.commit()
    owner = await database.get_or_create_user(98100071)
    payer = await database.get_or_create_user(98100072)
    async with await psycopg.AsyncConnection.connect(os.environ["DATABASE_URL"]) as conn:
        await conn.execute("UPDATE users SET referred_by=%s,username='test_ref' WHERE id=%s", (owner.id, payer.id))
        await conn.execute("UPDATE users SET partner_balance_rub=25,partner_total_revenue_rub=100 WHERE id=%s", (owner.id,))
        cur = await conn.execute("INSERT INTO transactions(user_id,order_id,status,amount_rub,created_at) VALUES (%s,'pg-dashboard-payment','completed',100,'2026-12-07 21:05:00') RETURNING id", (payer.id,))
        txn_id = (await cur.fetchone())[0]
        await conn.execute("""
            INSERT INTO partner_commissions(transaction_id,order_id,referrer_id,referred_id,level,base_amount_rub,percent,amount_rub,created_at)
            VALUES (%s,'pg-dashboard-payment',%s,%s,1,100,25,25,'2026-12-07 21:05:00')
        """, (txn_id, owner.id, payer.id))
        await conn.commit()
    now = datetime(2026, 12, 8, 12, tzinfo=UTC)
    data = await get_partner_dashboard(owner.id, now=now, search="@test_ref")
    assert data["periods"]["today"]["income_rub"] == 25
    assert data["team_counts"]["level1"] == 1
    assert data["entries"][0]["id"] == str(payer.id)
    assert data["available_rub"] == 25
    assert data["history_coverage"]["status"] == "matched"
    connect = db_backend.connect

    @asynccontextmanager
    async def connect_after_probe(*args, **kwargs):
        async with connect(*args, **kwargs) as conn:
            await conn.execute("SELECT 1")
            yield conn

    with monkeypatch.context() as patched:
        patched.setattr(db_backend, "connect", connect_after_probe)
        details = await get_partner_dashboard(owner.id, now=now, detail="payments", period="today")
    assert details["entries"][0]["percent"] == 25
    assert details["available_rub"] == 25

    assert data["periods"]["today"]["purchase_count"] == 1
    async with await psycopg.AsyncConnection.connect(os.environ["DATABASE_URL"]) as conn:
        await conn.execute(
            """INSERT INTO prompt_repeat_events(author_id,repeater_id,source_type,source_id,credits_spent,amount_rub,created_at)
               VALUES (%s,%s,'test',1,5,7,'2026-12-07 21:05:00')""",
            (owner.id, payer.id),
        )
        await conn.commit()
    repeats = await get_partner_dashboard(owner.id, detail="repeats", period="today", now=now)
    assert repeats["periods"]["today"]["repeat_count"] == 1
    assert repeats["periods"]["today"]["income_rub"] == 32
    assert repeats["entries"][0]["amount_rub"] == 7
    assert repeats["available_rub"] == 25
