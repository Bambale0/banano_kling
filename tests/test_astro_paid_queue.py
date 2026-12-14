"""Paid queue contract using disposable databases; never production users."""
import asyncio

import pytest

from bot import db
from bot.services.astro_report_jobs import (
    AstroInsufficientBalance,
    AstroPurchaseCapacity,
)
from bot.services.astro_report_pipeline import load_report_plan
from tests.test_astro_report_jobs import facts, store


async def create_wallet(jobs):
    async with db.connect(jobs.db_path) as conn:
        await conn.execute("CREATE TABLE users (telegram_id BIGINT PRIMARY KEY, credits REAL NOT NULL, updated_at TIMESTAMP)")
        await conn.execute("INSERT INTO users (telegram_id, credits) VALUES (1, 100), (2, 100)")
        await conn.commit()
    await jobs.initialize()


async def balance(jobs, owner=1):
    async with db.connect(jobs.db_path) as conn:
        row = await (await conn.execute("SELECT credits FROM users WHERE telegram_id=?", (owner,))).fetchone()
        return float(row[0])


async def purchase(jobs, key, owner=1, cents=6025, now=100):
    return await jobs.enqueue(owner_id=owner, plan=load_report_plan("natal"), facts=facts(),
                              consent=True, request_id=key*32, price_cents=cents, now=now)


def test_paid_concurrent_replay_and_insufficient_balance(tmp_path):
    async def run():
        jobs = store(tmp_path)
        await create_wallet(jobs)
        a, b = await asyncio.gather(purchase(jobs, "a"), purchase(jobs, "a"))
        assert a == b and await balance(jobs) == 39.75
        with pytest.raises(AstroInsufficientBalance):
            await purchase(jobs, "b")
        assert len(await jobs.list_owner(owner_id=1, now=101)) == 1
        assert await jobs.status(owner_id=2, job_id=a, now=101) is None
        assert await balance(jobs, 2) == 100
        with pytest.raises(ValueError):
            await purchase(jobs, "a", cents=6000)
        assert await balance(jobs) == 39.75
    asyncio.run(run())


def test_paid_failure_refund_once_and_success_capture(tmp_path):
    async def run():
        jobs = store(tmp_path)
        await create_wallet(jobs)
        a = await purchase(jobs, "a")
        assert (await jobs.claim(worker_id="w", now=101)).job_id == a
        assert await jobs.reschedule(job_id=a, worker_id="w", retry=True, error_code="temporary_provider_failure", now=102)
        assert await balance(jobs) == 39.75
        assert (await jobs.claim(worker_id="w2", now=105)).job_id == a
        assert await jobs.reschedule(job_id=a, worker_id="w2", retry=False, error_code="temporary_provider_failure", now=106)
        assert not await jobs.reschedule(job_id=a, worker_id="w2", retry=False, error_code="temporary_provider_failure", now=107)
        assert await balance(jobs) == 100
        assert await jobs.paid_state(owner_id=1, job_id=a) == "refunded"
        assert not await jobs.retry_failed(owner_id=1, job_id=a, consent=True, now=108)
        assert not (await jobs.status(owner_id=1, job_id=a, now=108))["retry_available"]
        b = await purchase(jobs, "b", now=109)
        assert (await jobs.claim(worker_id="w3", now=110)).job_id == b
        assert await jobs.complete(job_id=b, worker_id="w3", report={"status": "completed"}, now=111)
        assert await balance(jobs) == 39.75
        assert await jobs.paid_state(owner_id=1, job_id=b) == "captured"
        await jobs.delete_owner(owner_id=1)
        assert await balance(jobs) == 39.75
        with pytest.raises(ValueError):
            await purchase(jobs, "b", now=112)
        assert await balance(jobs) == 39.75
    asyncio.run(run())


def test_paid_lease_exhaustion_and_expiry_refund(tmp_path):
    async def run():
        jobs = store(tmp_path)
        await create_wallet(jobs)
        a = await purchase(jobs, "a")
        for idx, now in enumerate((101, 122, 143)):
            assert (await jobs.claim(worker_id=str(idx), now=now)).job_id == a
        assert await jobs.claim(worker_id="last", now=164) is None
        assert await balance(jobs) == 100
        assert await jobs.paid_state(owner_id=1, job_id=a) == "refunded"
        b = await purchase(jobs, "b", now=165)
        await jobs.purge_expired(now=165+86400*jobs.policy.retention_days)
        assert await balance(jobs) == 100
        assert await jobs.paid_state(owner_id=1, job_id=b) == "refunded"
    asyncio.run(run())


def test_paid_capacity_and_distinct_request_race(tmp_path):
    async def run():
        jobs = store(tmp_path)
        await create_wallet(jobs)
        results = await asyncio.gather(purchase(jobs, "a"), purchase(jobs, "b"), return_exceptions=True)
        assert sum(isinstance(r, str) for r in results) == 1
        assert sum(isinstance(r, AstroInsufficientBalance) for r in results) == 1
        await purchase(jobs, "c", cents=100)
        with pytest.raises(AstroPurchaseCapacity):
            await purchase(jobs, "d", cents=100)
        assert await balance(jobs) == 38.75
        await jobs.delete_owner(owner_id=1)
        assert await balance(jobs) == 100
    asyncio.run(run())


def test_paid_deadline_refunds_even_when_provider_circuit_stays_open(tmp_path):
    async def run():
        jobs = store(tmp_path)
        await create_wallet(jobs)
        ident = await purchase(jobs, "a")
        assert await jobs.claim(worker_id="w", now=101)
        await jobs.purge_expired(now=100+86400)
        result = await jobs.status(owner_id=1, job_id=ident, now=100+86400)
        assert result["status"] == "failed" and result["payment_state"] == "refunded"
        assert await balance(jobs) == 100
        assert not await jobs.complete(job_id=ident, worker_id="w", report={"status":"completed"}, now=100+86401)
    asyncio.run(run())
