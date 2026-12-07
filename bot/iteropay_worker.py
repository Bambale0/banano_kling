"""Independent IteroPay sandbox polling and durable Telegram receipts."""
from __future__ import annotations

import asyncio
import logging
import os
import time
from uuid import uuid4

from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)

from bot import db as db_backend
from bot import web_iteropay
from bot.config import config
from bot.shared_accounts.store import linked_telegram_id

log = logging.getLogger(__name__)
_WORKER: asyncio.Task | None = None
_RECEIPT_SCHEMA = """CREATE TABLE IF NOT EXISTS web_iteropay_receipts (
    order_id TEXT PRIMARY KEY REFERENCES web_payment_orders(order_id),
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK(status IN ('queued','sending','sent','terminal','uncertain')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at BIGINT NOT NULL DEFAULT 0,
    lease_until BIGINT,
    claim_token TEXT,
    telegram_message_id BIGINT
)"""


def poll_interval() -> int:
    try:
        seconds = int(os.getenv("ITEROPAY_POLL_INTERVAL_SECONDS", "15"))
    except ValueError:
        return 15
    return seconds if 5 <= seconds <= 60 else 15


async def _prepare_receipts():
    # Probe-only before the first payment; do not create an unrelated order table.
    from bot.web_commerce import has_existing_web_orders

    if not await has_existing_web_orders():
        return False
    async with db_backend.connect() as db:
        if db_backend.is_postgres():
            exists = await (await db.execute("SELECT to_regclass('web_iteropay_receipts') IS NOT NULL")).fetchone()
            exists = bool(exists and exists[0])
        else:
            exists = await (await db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='web_iteropay_receipts'"
            )).fetchone()
        if not exists:
            if db_backend.is_postgres():
                await db.execute("SELECT pg_advisory_xact_lock(?)", (80420161207,))
            ddl = getattr(db, "execute_native_ddl", db.execute)
            await ddl(_RECEIPT_SCHEMA)
            await db.commit()
    return True


async def deliver_receipts(bot, *, limit=25):
    """Only notify persisted credited Telegram-origin sandbox orders.

    A crash or uncertain send cannot be safely replayed (Telegram has no send
    idempotency key); mark uncertain for operator review instead of duplicating.
    """
    if not await _prepare_receipts():
        return
    now = int(time.time())
    async with db_backend.connect() as db:
        expired = await db.execute(
            """UPDATE web_iteropay_receipts SET status='uncertain'
               WHERE status='sending' AND lease_until<?""", (now,),
        )
        if expired.rowcount:
            log.warning("IteroPay receipt uncertain after expired lease count=%s", expired.rowcount)
        await db.execute(
            """INSERT INTO web_iteropay_receipts(order_id)
               SELECT order_id FROM web_payment_orders WHERE status='credited'
                 AND substr(order_id,1,?)=? AND substr(request_key,1,12)='tg-iteropay-'
               ON CONFLICT(order_id) DO NOTHING""",
            (len(web_iteropay.ORDER_PREFIX), web_iteropay.ORDER_PREFIX),
        )
        rows = await (await db.execute(
            """SELECT o.order_id,o.account_id,o.amount_minor,o.credit_amount,r.attempts
               FROM web_iteropay_receipts r JOIN web_payment_orders o ON o.order_id=r.order_id
               WHERE r.status='queued' AND r.next_attempt_at<=?
               ORDER BY o.updated_at_epoch LIMIT ?""", (now, limit),
        )).fetchall()
        await db.commit()
    for row in rows:
        order_id, owner, amount, credits, attempts = (row[i] for i in range(5))
        if not web_iteropay.is_sandbox_order(order_id):
            continue
        telegram_id = await linked_telegram_id(owner)
        token = uuid4().hex
        now = int(time.time())
        async with db_backend.connect() as db:
            claim = await db.execute(
                """UPDATE web_iteropay_receipts SET status='sending',attempts=attempts+1,
                   lease_until=?,claim_token=? WHERE order_id=? AND status='queued'
                   AND next_attempt_at<=?""", (now + 90, token, order_id, now),
            )
            await db.commit()
        if not claim.rowcount:
            continue
        state, delay, message_id = "terminal", 0, None
        if telegram_id is not None and config.is_admin(telegram_id):
            try:
                result = await asyncio.wait_for(bot.send_message(
                    telegram_id,
                    f"✅ Тестовая оплата прошла (TEST)\n\n"
                    f"Сумма: {amount // 100}.{amount % 100:02d} ₽\n"
                    f"Начислено: {credits} тестовых 🍌",
                ), timeout=15)
                message_id = result.message_id
                state = "sent"
            except TelegramRetryAfter as exc:
                if attempts < 4:
                    state, delay = "queued", max(15, int(exc.retry_after) + 1)
            except (TelegramBadRequest, TelegramForbiddenError):
                state = "terminal"
            except Exception:
                # A network timeout may have delivered the message.
                state = "uncertain"
                log.exception("IteroPay receipt delivery uncertain order_id=%s", order_id)
        async with db_backend.connect() as db:
            await db.execute(
                """UPDATE web_iteropay_receipts SET status=?, next_attempt_at=?,
                   telegram_message_id=?,lease_until=NULL,claim_token=NULL
                   WHERE order_id=? AND status='sending' AND claim_token=?""",
                (state, int(time.time()) + delay, message_id, order_id, token),
            )
            await db.commit()
        log.info("IteroPay receipt order_id=%s status=%s", order_id, state)


async def tick(bot, *, poll=True):
    outcomes = []
    try:
        if poll:
            outcomes = await web_iteropay.reconcile_pending(min_age_seconds=poll_interval())
    finally:
        await deliver_receipts(bot)
    return outcomes


async def _run(bot):
    loop = asyncio.get_running_loop()
    retry_at, backoff = 0.0, 0
    while True:
        started = loop.time()
        interval = poll_interval()
        try:
            polling = started >= retry_at
            outcomes = await tick(bot, poll=polling)
            if polling:
                if any(x["action"] in {"rate_limited", "unavailable"} for x in outcomes):
                    backoff = min(120, max(interval * 2, backoff * 2))
                    retry_at = loop.time() + backoff
                else:
                    backoff = 0
                    retry_at = 0
        except Exception:
            log.exception("IteroPay independent worker failed")
        # Check due rows once per second; provider calls remain at least 15s apart
        # per invoice. This avoids an extra full interval for a just-created order.
        await asyncio.sleep(max(0.0, 1.0 - (loop.time() - started)))


def ensure_iteropay_worker(bot):
    global _WORKER
    if _WORKER is None or _WORKER.done():
        _WORKER = asyncio.create_task(_run(bot))


async def stop_iteropay_worker():
    global _WORKER
    if _WORKER:
        _WORKER.cancel()
        await asyncio.gather(_WORKER, return_exceptions=True)
        _WORKER = None
