"""Exercise paid Astro on an isolated CI PostgreSQL with real concurrent transactions."""
from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager

import psycopg

from bot import db
from bot.postgres_aiosqlite import PostgresConnection
from bot.services.astro_report_jobs import AstroInsufficientBalance
from tests.test_astro_paid_queue import balance, purchase
from tests.test_astro_report_jobs import store

DSN = os.environ.get("DATABASE_URL", "")
_ALLOWED_DSNS = {f"postgresql://astro_ci:astro_ci@127.0.0.1:{port}/astro_paid_ci" for port in (5432, 55432)}


async def main():
    if DSN not in _ALLOWED_DSNS or os.environ.get("ASTRO_PAID_PG_TEST") != "1":
        raise RuntimeError("Isolated Astro CI database required")
    async with await psycopg.AsyncConnection.connect(DSN) as raw:
        row = await (await raw.execute("SELECT current_database(), current_user, to_regclass('public.users')")).fetchone()
        if row != ("astro_paid_ci", "astro_ci", None):
            raise RuntimeError("Refusing nonempty or non-test database")
        await raw.execute("""
            CREATE TABLE users (telegram_id BIGINT PRIMARY KEY, credits NUMERIC(12,4) NOT NULL,
                                updated_at TIMESTAMP)
        """)
        await raw.execute("INSERT INTO users (telegram_id, credits) VALUES (1,100),(2,100)")
        await raw.commit()

    @asynccontextmanager
    async def isolated_connection(_unused=None):
        raw = await psycopg.AsyncConnection.connect(DSN)
        try:
            yield PostgresConnection(raw)
        finally:
            await raw.close()

    db.connect = isolated_connection
    from pathlib import Path

    jobs = store(Path("/unused"))
    await jobs.initialize()
    replay = await asyncio.gather(*[purchase(jobs, "a") for _ in range(8)])
    assert len(set(replay)) == 1 and await balance(jobs) == 39.75
    ident = replay[0]
    attempts = await asyncio.gather(purchase(jobs, "b"), purchase(jobs, "c"), return_exceptions=True)
    assert all(isinstance(a, AstroInsufficientBalance) for a in attempts)
    assert len(await jobs.list_owner(owner_id=1, now=101)) == 1
    assert await jobs.claim(worker_id="w", now=101)
    refunded = await asyncio.gather(*[
        jobs.reschedule(job_id=ident, worker_id="w", retry=False, error_code="temporary_provider_failure", now=102)
        for _ in range(6)
    ])
    assert sum(refunded) == 1 and await balance(jobs) == 100
    assert await jobs.paid_state(owner_id=1, job_id=ident) == "refunded"
    results = await asyncio.gather(purchase(jobs, "d"), purchase(jobs, "e"), return_exceptions=True)
    assert sum(isinstance(r, str) for r in results) == 1
    assert sum(isinstance(r, AstroInsufficientBalance) for r in results) == 1
    claim = await jobs.claim(worker_id="w2", now=103)
    assert claim and await jobs.complete(job_id=claim.job_id, worker_id="w2",
                                          report={"status": "completed"}, now=104)
    assert await balance(jobs) == 39.75
    assert await jobs.paid_state(owner_id=1, job_id=claim.job_id) == "captured"
    assert await balance(jobs, 2) == 100
    print("ASTRO_PAID_PG_OK replay=8/8 refund=1/6 race=1/2 capture=1")


if __name__ == "__main__":
    asyncio.run(main())
