"""Policy acceptance against the existing guarded, disposable PostgreSQL CI DB."""
import asyncio
import json
import os
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock
from uuid import uuid4

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from bot import database
from bot import db as db_backend
from bot.partner_commission_settings import set_partner_commission_percent
from bot.partner_policy import (
    init_partner_policy_tables,
    mark_generation_accepted,
    reconcile_pending_invite_bonuses,
)
from tests.test_partner_approval_postgres import (
    _bootstrap_production_like_partner_schema,
)

pytestmark = pytest.mark.skipif(
    os.environ.get('PARTNER_POSTGRES_TEST') != '1',
    reason='requires the dedicated disposable PostgreSQL partner job',
)


async def _bootstrap_policy_schema():
    params = conninfo_to_dict(os.environ['DATABASE_URL'])
    assert params.get('dbname') == 'banano_partner_test'
    assert params.get('host') in {'localhost', '127.0.0.1'}
    assert db_backend.is_postgres()
    await _bootstrap_production_like_partner_schema()
    async with await psycopg.AsyncConnection.connect(os.environ['DATABASE_URL']) as conn:
        for name, definition in (
            ('task_id', 'TEXT'), ('telegram_id', 'BIGINT'), ('type', 'TEXT'),
            ('preset_id', 'TEXT'), ('model', 'TEXT'), ('duration', 'INTEGER'),
            ('aspect_ratio', 'TEXT'), ('prompt', 'TEXT'), ('request_data', 'TEXT'),
            ('result_url', 'TEXT'), ('updated_at', 'TIMESTAMP'), ('completed_at', 'TIMESTAMP'),
            ('source_feed_gen_id', 'BIGINT'), ('parent_generation_id', 'BIGINT'), ('action_type', 'TEXT'),
        ):
            await conn.execute(f'ALTER TABLE generation_tasks ADD COLUMN IF NOT EXISTS {name} {definition}')
        await conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS policy_test_task_id ON generation_tasks(task_id)')
        for name, definition in (
            ('order_id', 'TEXT'), ('payment_id', 'TEXT'), ('provider', 'TEXT'),
            ('credits', 'INTEGER'), ('amount_rub', 'REAL'), ('promo_code_id', 'BIGINT'),
            ('promo_code', 'TEXT'), ('promo_bonus_credits', 'INTEGER DEFAULT 0'),
        ):
            await conn.execute(f'ALTER TABLE transactions ADD COLUMN IF NOT EXISTS {name} {definition}')
        await conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS policy_test_order_id ON transactions(order_id)')
        await conn.commit()
    # Exercise the adapter's native-DDL seam twice, not just schema SQL directly.
    async with db_backend.connect() as conn:
        await init_partner_policy_tables(conn)
        await init_partner_policy_tables(conn)
        await conn.commit()


@pytest.mark.asyncio
async def test_pg_policy_schema_concurrent_invite_and_frozen_payment(monkeypatch):
    await _bootstrap_policy_schema()
    partner = await database.get_or_create_user(98902001)
    buyer = await database.get_or_create_user(98902002)
    assert await database.process_referral(buyer.telegram_id, partner.referral_code)
    assert (await database.get_or_create_user(partner.telegram_id)).referral_earned == 0
    assert await database.deduct_credits(buyer.telegram_id, 5)
    with monkeypatch.context() as temporary:
        temporary.setattr(database, 'mark_generation_accepted', AsyncMock(return_value=False))
        await database.add_generation_task(buyer.id, buyer.telegram_id, 'pg-policy-accepted', 'image', 'test', cost=5, provider_accepted=True)
    awarded = await asyncio.gather(*(mark_generation_accepted('pg-policy-accepted') for _ in range(8)))
    assert awarded.count(True) == 1
    assert (await database.get_or_create_user(partner.telegram_id)).referral_earned == 3
    assert await reconcile_pending_invite_bonuses() == 0
    task = await database.get_task_by_id('pg-policy-accepted')
    assert json.loads(task.request_data)['partner_repeat_reward_rub'] == 5
    await set_partner_commission_percent(999999999, partner.telegram_id, 40, expected_revision=0)
    await database.create_transaction('pg-policy-payment', buyer.id, 'pg-policy-payment', 'test', 25, 1000)
    await set_partner_commission_percent(999999999, partner.telegram_id, 0, expected_revision=1)
    result = await database.complete_payment_atomic('pg-policy-payment')
    assert result['referral_bonus']['value'] == 400
    assert (await database.complete_payment_atomic('pg-policy-payment'))['already_completed'] is True


@pytest.mark.asyncio
async def test_pg_manual_rates_serialize_audit_and_invoice_snapshots():
    from bot.partner_commission_settings import (
        PartnerCommissionConflict,
        get_partner_commission_setting,
    )
    await _bootstrap_policy_schema()
    partner = await database.get_or_create_user(98903001)
    buyer = await database.get_or_create_user(98903002)
    assert await database.process_referral(buyer.telegram_id, partner.referral_code)
    assert (await get_partner_commission_setting(partner.telegram_id))['effective_percent'] == 30
    outcomes = await asyncio.gather(
        set_partner_commission_percent(999999999, partner.telegram_id, 40, expected_revision=0),
        set_partner_commission_percent(999999999, partner.telegram_id, 0, expected_revision=0),
        return_exceptions=True,
    )
    assert sum(isinstance(result, PartnerCommissionConflict) for result in outcomes) == 1
    current = await get_partner_commission_setting(partner.telegram_id)
    setting = await set_partner_commission_percent(999999999, partner.telegram_id, 40, expected_revision=current['revision'])
    # A concurrent admin change and invoice capture must resolve to one committed
    # per-recipient rate, never the global default or a later live setting.
    created, zero = await asyncio.gather(
        database.create_transaction('pg-manual-rate', buyer.id, 'pg-manual-rate', 'test', 25, 1000),
        set_partner_commission_percent(999999999, partner.telegram_id, 0, expected_revision=setting['revision']),
    )
    assert created and zero['effective_percent'] == 0
    async with db_backend.connect() as conn:
        terms = await (await conn.execute(
            "SELECT level1_overrides_json FROM partner_payment_terms WHERE order_id = ?", ('pg-manual-rate',),
        )).fetchone()
        frozen = json.loads(terms[0])[str(partner.telegram_id)]
        assert frozen in {0,40}
        audit = await (await conn.execute(
            'SELECT COUNT(*) FROM partner_commission_audit WHERE target_telegram_id = ?', (partner.telegram_id,),
        )).fetchone()
        assert audit[0] == zero['revision']
    await set_partner_commission_percent(999999999, partner.telegram_id, 30, expected_revision=zero['revision'])
    result = await database.complete_payment_atomic('pg-manual-rate')
    assert result['referral_bonus']['value'] == frozen * 10
    assert (await database.complete_payment_atomic('pg-manual-rate'))['already_completed']
    async with db_backend.connect() as conn:
        with pytest.raises(Exception, match='append-only'):
            await conn.execute('DELETE FROM partner_commission_audit WHERE target_telegram_id = ?', (partner.telegram_id,))


@pytest.mark.asyncio
async def test_pg_custom_decimal_roundtrip_noop_and_frozen_json():
    from bot.partner_commission_settings import (
        PartnerCommissionError,
        get_partner_commission_setting,
    )
    await _bootstrap_policy_schema()
    partner = await database.get_or_create_user(98904001)
    payer = await database.get_or_create_user(98904002)
    assert await database.process_referral(payer.telegram_id, partner.referral_code)
    saved = await set_partner_commission_percent(999999999, partner.telegram_id, 33.3, expected_revision=0)
    assert (await get_partner_commission_setting(partner.telegram_id))['effective_percent'] == 33.3
    assert not (await set_partner_commission_percent(999999999, partner.telegram_id, 33.3, expected_revision=saved['revision']))['changed']
    with pytest.raises(PartnerCommissionError):
        await set_partner_commission_percent(999999999, partner.telegram_id, 33.333, expected_revision=saved['revision'])
    assert await database.create_transaction('pg-custom-decimal', payer.id, 'pg-custom-decimal', 'test', 25, 1000)
    async with db_backend.connect() as conn:
        terms = await (await conn.execute('SELECT level1_overrides_json FROM partner_payment_terms WHERE order_id = ?', ('pg-custom-decimal',))).fetchone()
        assert json.loads(terms[0])[str(partner.telegram_id)] == 33.3
        stored = await (await conn.execute('SELECT first_line_basis_points FROM partner_commission_settings WHERE telegram_id = ?', (partner.telegram_id,))).fetchone()
        assert stored[0] == 3330 and isinstance(stored[0], int)
        count = await (await conn.execute('SELECT COUNT(*) FROM partner_commission_audit WHERE target_telegram_id = ?', (partner.telegram_id,))).fetchone()
        assert count[0] == 1


@pytest.mark.asyncio
async def test_pg_second_line_snapshot_zero_branch_and_concurrent_revision(monkeypatch):
    from bot.partner_commission_settings import PartnerCommissionConflict
    from bot.partner_level2_settings import get_level2_setting, set_level2_percent

    monkeypatch.setenv("PARTNER_LEVEL2_PERCENT", "7")
    await _bootstrap_policy_schema()
    root, direct, payer = [
        await database.get_or_create_user(i) for i in (98902701, 98902702, 98902703)
    ]
    assert await database.process_referral(direct.telegram_id, root.referral_code)
    assert await database.process_referral(payer.telegram_id, direct.referral_code)
    await database.create_transaction("pg-l2-original", payer.id, "pg-l2-original", "test", 25, 1000)
    outcomes = await asyncio.gather(
        set_level2_percent(999999999, root.telegram_id, 0, expected_revision=0),
        set_level2_percent(999999999, root.telegram_id, 12.5, expected_revision=0),
        return_exceptions=True,
    )
    assert sum(isinstance(item, PartnerCommissionConflict) for item in outcomes) == 1
    initial = await get_level2_setting(root.telegram_id)
    assert initial["revision"] == 1
    await set_level2_percent(
        999999999, direct.telegram_id, 0, scope="branch", expected_revision=0,
        expected_recipient_telegram_id=root.telegram_id,
    )
    await database.create_transaction("pg-l2-zero", payer.id, "pg-l2-zero", "test", 25, 1000)
    await set_level2_percent(
        999999999, direct.telegram_id, None, scope="branch", expected_revision=1,
        expected_recipient_telegram_id=root.telegram_id,
    )
    original = await database.complete_payment_atomic("pg-l2-original")
    zero = await database.complete_payment_atomic("pg-l2-zero")
    assert original["referral_bonus"]["level2_value"] == 70
    assert zero["referral_bonus"]["level2_value"] == 0
    assert original["referral_bonus"]["value"] == zero["referral_bonus"]["value"] == 300
    assert (await database.complete_payment_atomic("pg-l2-zero"))["already_completed"]


@pytest.mark.asyncio
async def test_concurrent_duplicate_payment_completion_credits_once(monkeypatch):
    concurrency = 8
    telegram_id = 1_000_000_000 + (uuid4().int % 900_000_000)
    order_id = f"pg-concurrent-payment-{uuid4().hex}"
    payment_id = f"pg-lava-invoice-{uuid4().hex}"
    buyer = await database.get_or_create_user(telegram_id)
    credits_before = int(buyer.credits or 0)

    assert await database.create_transaction(
        order_id=order_id,
        user_id=buyer.id,
        payment_id=payment_id,
        provider="lava",
        credits=37,
        amount_rub=370,
        status="pending",
    )

    barrier = asyncio.Event()
    barrier_lock = asyncio.Lock()
    arrived = 0
    original_connect = db_backend.connect

    class BarrierConnection:
        def __init__(self, connection):
            object.__setattr__(self, "_connection", connection)

        def __getattr__(self, name):
            return getattr(self._connection, name)

        def __setattr__(self, name, value):
            if name == "_connection":
                object.__setattr__(self, name, value)
            else:
                setattr(self._connection, name, value)

        async def execute(self, query, *args, **kwargs):
            nonlocal arrived
            cursor = await self._connection.execute(query, *args, **kwargs)
            normalized = " ".join(str(query).lower().split())
            # Reproduce the former PostgreSQL race: all callbacks read
            # pending before any can perform the compare-and-set update.
            if (
                normalized.startswith("select * from transactions where order_id = ?")
                and "for update" not in normalized
            ):
                async with barrier_lock:
                    arrived += 1
                    if arrived == concurrency:
                        barrier.set()
                await asyncio.wait_for(barrier.wait(), timeout=10)
            return cursor

    @asynccontextmanager
    async def connect_with_barrier(*args, **kwargs):
        async with original_connect(*args, **kwargs) as connection:
            yield BarrierConnection(connection)

    with monkeypatch.context() as patch:
        patch.setattr(db_backend, "connect", connect_with_barrier)
        results = await asyncio.gather(
            *(database.complete_payment_atomic(order_id) for _ in range(concurrency))
        )

    buyer_after = await database.get_or_create_user(telegram_id)
    assert int(buyer_after.credits or 0) == credits_before + 37
    assert all(result.get("ok") for result in results)
    assert sum(
        1
        for result in results
        if not result.get("already_completed") and not result.get("already_processing")
    ) == 1


@pytest.mark.asyncio
async def test_freekassa_verified_attempt_wins_wallet_and_blocks_late_checkout_writer():
    await _bootstrap_policy_schema()
    buyer = await database.get_or_create_user(98100091)
    before = float(buyer.credits or 0)
    order_id = "pg-freekassa-receipt-cas"
    assert await database.create_transaction(
        order_id, buyer.id, order_id, "freekassa", 37, 370,
    )

    # No provider calls; two application writers settle the same synthetic order
    # on the real PostgreSQL adapter, with the winning receipt persisted once.
    results = await asyncio.gather(*(
        database.complete_payment_atomic(order_id, freekassa_payment_id=payment_id)
        for payment_id in ("verified-1", "verified-2")
    ))
    assert all(result["ok"] for result in results)
    winners = [result for result in results if not result.get("already_completed")]
    assert len(winners) == 1
    winner = winners[0]["transaction"].payment_id
    assert winner in {"verified-1", "verified-2"}
    assert all(result["transaction"].payment_id == winner for result in results)

    assert not await database.remember_freekassa_pending_attempt(order_id, "late-unpaid-checkout")
    assert not await database.mark_freekassa_failed_if_pending(order_id, expected_payment_id=None)
    row = await database.get_transaction_by_order(order_id)
    assert row.status == "completed" and row.payment_id == winner
    assert float((await database.get_or_create_user(buyer.telegram_id)).credits) == before + 37

@pytest.mark.asyncio
async def test_photo_repeat_links_upgrade_existing_postgres_schema():
    from psycopg import sql

    from bot.postgres_aiosqlite import PostgresConnection
    from bot.services.telegram_photo_repeat_links import init_photo_repeat_links

    dsn = os.environ["DATABASE_URL"]
    params = conninfo_to_dict(dsn)
    assert params.get("dbname") == "banano_partner_test"
    assert params.get("host") in {"localhost", "127.0.0.1"}
    schema = sql.Identifier(f"photo_repeat_upgrade_{uuid4().hex}")
    async with await psycopg.AsyncConnection.connect(dsn) as conn:
        try:
            await conn.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
            await conn.execute(sql.SQL("SET LOCAL search_path TO {}").format(schema))
            await conn.execute("CREATE TABLE users (id BIGINT PRIMARY KEY)")
            await conn.execute("CREATE TABLE generation_tasks (id BIGINT PRIMARY KEY)")
            before = await conn.execute("SELECT to_regclass('telegram_photo_repeat_links')")
            assert await before.fetchone() == (None,)

            adapter = PostgresConnection(conn)
            await init_photo_repeat_links(adapter)
            await init_photo_repeat_links(adapter)

            indexes = await conn.execute(
                "SELECT indexname FROM pg_indexes "
                "WHERE schemaname = current_schema() AND tablename = 'telegram_photo_repeat_links'"
            )
            assert {row[0] for row in await indexes.fetchall()} == {
                "telegram_photo_repeat_links_pkey",
                "idx_photo_repeat_generation",
                "idx_photo_repeat_owner",
            }
            await conn.execute("INSERT INTO users VALUES (1)")
            await conn.execute("INSERT INTO generation_tasks VALUES (2)")
            await adapter.execute("INSERT INTO telegram_photo_repeat_links VALUES (?, ?, ?)", ("test", 2, 1))
            await conn.execute("DELETE FROM generation_tasks WHERE id = 2")
            cursor = await adapter.execute("SELECT count(*) FROM telegram_photo_repeat_links")
            assert (await cursor.fetchone())[0] == 0
        finally:
            await conn.rollback()
