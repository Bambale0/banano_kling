"""Crash before native image ID binding must not refund accepted work."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio

from bot import database, db
from bot.config import config
from bot.services.neironych_nano_banana_provider import (
    NeironychNanoBanana3Provider,
    NeironychNanoBananaProvider,
)


@pytest_asyncio.fixture
async def task_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setattr(database, "DATABASE_PATH", str(tmp_path / "tasks.db"))
    monkeypatch.setattr(config, "is_admin", lambda _: False)
    async with db.connect(database.DATABASE_PATH) as conn:
        await conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, credits REAL, updated_at TEXT)")
        await conn.execute("INSERT INTO users VALUES (1, 90, NULL), (2, 80, NULL)")
        await conn.execute("""CREATE TABLE generation_tasks (id INTEGER PRIMARY KEY, user_id INTEGER,
            telegram_id INTEGER, task_id TEXT UNIQUE, model TEXT, type TEXT, cost REAL,
            request_data TEXT, status TEXT, result_url TEXT, created_at TEXT,
            updated_at TEXT, completed_at TEXT)""")
        await conn.commit()
    return database.DATABASE_PATH


async def add_task(path, local, model, metadata, *, row_id=1, user_id=1, status="pending"):
    created = (datetime.now(UTC) - timedelta(hours=1)).replace(tzinfo=None).isoformat(sep=" ")
    async with db.connect(path) as conn:
        await conn.execute("""INSERT INTO generation_tasks VALUES
            (?,?,123,?,?, 'image',10,?,?,NULL,?,NULL,NULL)""",
            (row_id, user_id, local, model, metadata, status, created))
        await conn.commit()


async def task_and_balance(path):
    async with db.connect(path) as conn:
        task = await (await conn.execute("SELECT task_id,status,request_data FROM generation_tasks WHERE id=1")).fetchone()
        balance = await (await conn.execute("SELECT credits FROM users WHERE id=1")).fetchone()
    return tuple(task), balance[0]


def intent(local, provider, *, native=None):
    native = native or provider.task_id(local)
    return json.dumps({"provider": "neironych", "provider_model": provider.model,
                       "provider_task_id": native, "task_id_aliases": [local, native]})


@pytest.mark.asyncio
@pytest.mark.parametrize("model,provider", [
    ("banana_2", NeironychNanoBananaProvider),
    ("banana_3", NeironychNanoBanana3Provider),
])
async def test_stale_local_native_intent_is_rebound_without_refund(task_db, model, provider):
    """The actual pre-submit metadata survives a crash before normal binding."""
    local = "img_1234abcd5678"
    native = provider.task_id(local)
    metadata = intent(local, provider)
    await add_task(task_db, local, model, metadata)
    result = await database.cleanup_stale_local_generation_tasks(max_age_seconds=60)
    assert await task_and_balance(task_db) == ((native, "pending", metadata), 90)
    assert result["failed_count"] == 0
    assert result["refunded_credits"] == 0
    # Subsequent cleanup cycles see the bound ID; no additional charge or refund.
    await database.cleanup_stale_local_generation_tasks(max_age_seconds=60)
    assert await task_and_balance(task_db) == ((native, "pending", metadata), 90)


@pytest.mark.asyncio
async def test_no_native_intent_keeps_ordinary_orphan_refund(task_db):
    await add_task(task_db, "img_1234abcd5678", "banana_2", "{}")
    result = await database.cleanup_stale_local_generation_tasks(max_age_seconds=60)
    assert await task_and_balance(task_db) == (("img_1234abcd5678", "failed", "{}"), 100)
    assert result["failed_count"] == 1
    assert result["refunded_credits"] == 10
    await database.cleanup_stale_local_generation_tasks(max_age_seconds=60)
    assert (await task_and_balance(task_db))[1] == 100


@pytest.mark.asyncio
async def test_native_intent_with_mismatched_uuid_never_binds_another_task(task_db):
    local = "img_1234abcd5678"
    metadata = intent(local, NeironychNanoBananaProvider,
                      native=NeironychNanoBananaProvider.task_id("img_zzzz"))
    await add_task(task_db, local, "banana_2", metadata)
    await database.cleanup_stale_local_generation_tasks(max_age_seconds=60)
    assert await task_and_balance(task_db) == ((local, "pending", metadata), 90)


@pytest.mark.asyncio
async def test_native_intent_collision_never_steals_other_owner_or_refunds(task_db):
    local = "img_1234abcd5678"
    native = NeironychNanoBananaProvider.task_id(local)
    metadata = intent(local, NeironychNanoBananaProvider)
    await add_task(task_db, local, "banana_2", metadata)
    await add_task(task_db, native, "banana_2", "{}", row_id=2, user_id=2)
    await database.cleanup_stale_local_generation_tasks(max_age_seconds=60)
    assert await task_and_balance(task_db) == ((local, "pending", metadata), 90)
    async with db.connect(task_db) as conn:
        row = await (await conn.execute("SELECT task_id,user_id,status FROM generation_tasks WHERE id=2")).fetchone()
    assert tuple(row) == (native, 2, "pending")


@pytest.mark.asyncio
async def test_native_intent_already_terminal_stays_untouched(task_db):
    local = "img_1234abcd5678"
    metadata = intent(local, NeironychNanoBanana3Provider)
    await add_task(task_db, local, "banana_3", metadata, status="failed")
    await database.cleanup_stale_local_generation_tasks(max_age_seconds=60)
    assert await task_and_balance(task_db) == ((local, "failed", metadata), 90)


@pytest.mark.asyncio
async def test_native_intent_with_refund_marker_is_not_resurrected(task_db):
    local = "img_1234abcd5678"
    metadata = json.loads(intent(local, NeironychNanoBanana3Provider))
    metadata.update(refund_claimed=True, refund_state="refunded")
    raw = json.dumps(metadata)
    await add_task(task_db, local, "banana_3", raw)
    await database.cleanup_stale_local_generation_tasks(max_age_seconds=60)
    assert await task_and_balance(task_db) == ((local, "pending", raw), 90)
