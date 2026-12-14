"""IteroPay settlement for browser-owned NEUROMIX web payment orders."""

import json
import logging
import os
import re
import time
from urllib.parse import urlsplit

from aiohttp import web

from bot import db as db_backend
from bot.config import config
from bot.services.iteropay import IteroPay, IteroPayError, verify_callback
from bot.shared_accounts.store import linked_telegram_id

log = logging.getLogger(__name__)
ORDER_PREFIX = "web_it_test_"
CARD_ORDER_PREFIX = ORDER_PREFIX + "card_"
METHODS = {"sbp", "card"}
FAILED = {"canceled", "expired"}
PENDING = {"pending", "processing"}
EVENTS = {"payin.succeeded", "payin.canceled", "payin.expired", "payin.dispute"}


def is_sandbox_order(order_id: str) -> bool:
    return bool(re.fullmatch(ORDER_PREFIX + r"(?:card_)?[a-f0-9]{32}", order_id))


def order_method(order_id: str) -> str:
    if not is_sandbox_order(order_id):
        raise ValueError("Invalid IteroPay sandbox order")
    return "card" if order_id.startswith(CARD_ORDER_PREFIX) else "sbp"


def order_prefix(method: str) -> str:
    if method not in METHODS:
        raise ValueError("Unsupported IteroPay method")
    return CARD_ORDER_PREFIX if method == "card" else ORDER_PREFIX


def sandbox_checkout_enabled() -> bool:
    return os.getenv("WEB_ITEROPAY_MODE", "").strip() == "test"


async def is_sandbox_admin(account: str, *, db=None) -> bool:
    telegram_id = await linked_telegram_id(account, db=db)
    return telegram_id is not None and config.is_admin(telegram_id)


def validate_order(order, remote: dict) -> None:
    from bot.web_commerce import _minor

    identifier = remote.get("id")
    status = remote.get("status")
    if (
        not is_sandbox_order(order[0])
        or not isinstance(identifier, str) or not re.fullmatch(r"pin_[A-Za-z0-9_-]{1,80}", identifier)
        or (order[6] and order[6] != identifier)
        or remote.get("external_id") != order[0] or remote.get("type") != "payin"
        or remote.get("currency") != "RUB" or remote.get("method") != order_method(order[0])
        or remote.get("livemode") is not False
        or _minor(remote.get("amount")) != order[3]
        or not isinstance(status, str) or status not in PENDING | FAILED | {"succeeded", "dispute"}
    ):
        raise ValueError("IteroPay order binding or amount mismatch")


class IteroPayRouteMismatch(ValueError):
    """Provider's actual payment route is not the selected checkout method."""


def validate_route(order, remote: dict) -> None:
    method = order_method(order[0])
    details = remote.get("payment_details")
    detail_type = details.get("type") if isinstance(details, dict) else None
    status = remote["status"]
    if status in FAILED or status == "dispute":
        return
    # Card must be positively confirmed before displaying a hosted URL or
    # crediting. Processing responses may legitimately omit payment details.
    needs_proof = method == "card" and (
        status == "succeeded" or (status == "pending" and bool(remote.get("pay_url") or order[8]))
    )
    if (detail_type is not None and detail_type != method) or (needs_proof and detail_type != method):
        raise IteroPayRouteMismatch("IteroPay payment route not confirmed")


async def apply_order(order, remote: dict) -> None:
    from bot.web_commerce import _settle

    validate_order(order, remote)
    try:
        validate_route(order, remote)
    except IteroPayRouteMismatch:
        # Never offer mismatched requisites, even if a previous response
        # contained a URL. Keep the invoice bound for reconciliation/review.
        async with db_backend.connect() as db:
            await db.execute(
                """UPDATE web_payment_orders SET invoice_id=?, payment_url=NULL,
                   status='pending',updated_at_epoch=? WHERE order_id=?
                   AND status IN ('creating','pending') AND (invoice_id IS NULL OR invoice_id=?)""",
                (remote["id"], int(time.time()), order[0], remote["id"]),
            )
            await db.commit()
        details = remote.get("payment_details")
        detail_type = details.get("type") if isinstance(details, dict) else None
        log.warning("IteroPay route mismatch order_id=%s requested=%s actual=%s status=%s",
                    order[0], order_method(order[0]),
                    detail_type if isinstance(detail_type, str) and detail_type in METHODS else "unknown",
                    remote["status"])
        raise
    status = remote["status"]
    payment_url = remote.get("pay_url") if status == "pending" else None
    if payment_url and not isinstance(payment_url, str):
        raise ValueError("Invalid IteroPay checkout URL")
    if payment_url:
        url = urlsplit(payment_url)
        if (url.scheme != "https" or url.netloc != "pay.iteropay.com"
                or not url.path.startswith("/pay/") or len(payment_url) > 2048):
            raise ValueError("Unexpected IteroPay checkout URL")
    next_status = "failed" if status in FAILED else "pending"
    async with db_backend.connect() as db:
        changed = await db.execute(
            """UPDATE web_payment_orders
               SET invoice_id=?, payment_url=CASE WHEN ?=1 THEN COALESCE(?,payment_url) ELSE NULL END,
                   status=CASE WHEN status IN ('credited','failed') THEN status ELSE ? END,
                   updated_at_epoch=?
               WHERE order_id=? AND (invoice_id IS NULL OR invoice_id=?)""",
            (remote["id"], int(status == "pending"), payment_url, next_status,
             int(time.time()), order[0], remote["id"]),
        )
        if changed.rowcount != 1:
            raise ValueError("IteroPay binding changed concurrently")
        await db.commit()
    if status == "succeeded":
        await _settle(order)
    elif status == "dispute" or (status in FAILED and order[5] == "credited"):
        log.warning("IteroPay order requires financial review order_id=%s status=%s", order[0], status)


async def start_order(order, provider: IteroPay) -> None:
    amount = f"{order[3] // 100}.{order[3] % 100:02d}"
    body = json.dumps({
        "external_id": order[0], "amount": amount, "currency": "RUB", "method": order_method(order[0]),
    }, separators=(",", ":")).encode()
    try:
        remote = await provider.request("POST", "/v1/payins", body=body, idempotency_key=order[0])
    except IteroPayError as exc:
        if exc.status != 409 or exc.code != "DUPLICATE_EXTERNAL_ID":
            raise
        remote = await provider.find_order(order[0])
    # Creation can return succeeded immediately. Confirm that financial state
    # with a separate signed lookup before any settlement.
    if remote.get("status") == "succeeded":
        validate_order(order, remote)
        remote = await provider.find_order(order[0])
    await apply_order(order, remote)


async def callback(request: web.Request) -> web.Response:
    from bot.web_commerce import _get_order, has_existing_web_orders

    provider = IteroPay.configured()
    if not provider or not provider.webhook_secret or request.headers.get("X-DP-Mode") != "test":
        return web.Response(status=401)
    body = bytearray()
    async for chunk in request.content.iter_chunked(8192):
        body.extend(chunk)
        if len(body) > 65536:
            return web.Response(status=413)
    if not body or not verify_callback(provider.webhook_secret, request.headers.get("X-DP-Signature", ""), bytes(body)):
        return web.Response(status=401)
    try:
        event = json.loads(body)
        event_id, event_type = request.headers.get("X-DP-Event-Id"), request.headers.get("X-DP-Event-Type")
        if (not event_id or len(event_id) > 128 or event["id"] != event_id
                or event["type"] != event_type or event["livemode"] is not False):
            return web.Response(status=400)
        if event_type == "test.ping":
            return web.Response(status=204)
        if event_type not in EVENTS:
            return web.Response(status=204)
        payload = event["data"]
        order_id = payload["external_id"]
        if not isinstance(order_id, str) or not is_sandbox_order(order_id):
            return web.Response(status=204)
    except (ValueError, KeyError, TypeError):
        return web.Response(status=400)
    if not await has_existing_web_orders():
        return web.Response(status=204)
    order = await _get_order(order_id)
    if not order:
        return web.Response(status=204)
    try:
        # Callback payloads need not carry the full order view. Bind identity
        # here and verify method, amount and latest state against signed API read.
        if order[6] and payload.get("id") != order[6]:
            raise ValueError("Unexpected callback order id")
        async with db_backend.connect() as db:
            if await (await db.execute(
                "SELECT 1 FROM web_iteropay_events WHERE mode='test' AND event_id=?", (event_id,),
            )).fetchone():
                return web.Response(status=204)
        remote = await provider.find_order(order_id)
        if remote.get("id") != payload.get("id"):
            raise ValueError("Unexpected callback order id")
        await apply_order(order, remote)
        async with db_backend.connect() as db:
            await db.execute(
                """INSERT INTO web_iteropay_events(mode,event_id,order_id) VALUES ('test',?,?)
                   ON CONFLICT(mode,event_id) DO NOTHING""",
                (event_id, order_id),
            )
            await db.commit()
    except IteroPayError:
        return web.Response(status=503)
    except (ValueError, TypeError):
        log.warning("Invalid IteroPay event binding order_id=%s event_id=%s", order_id, event_id)
        return web.Response(status=409)
    return web.Response(status=204)


async def reconcile_pending(limit: int = 25, *, min_age_seconds: int = 0) -> list[dict]:
    from bot.web_commerce import has_existing_web_orders

    provider = IteroPay.configured()
    if not provider or not await has_existing_web_orders():
        return []
    async with db_backend.connect() as db:
        rows = await (await db.execute(
            """SELECT order_id,account_id,package_id,amount_minor,credit_amount,
                      status,invoice_id,contract_id,payment_url,created_at_epoch
               FROM web_payment_orders
               WHERE substr(order_id,1,?)=? AND status IN ('creating','pending')
               AND updated_at_epoch<=? ORDER BY updated_at_epoch LIMIT ?""",
            (len(ORDER_PREFIX), ORDER_PREFIX, int(time.time()) - min_age_seconds, max(1, min(100, limit))),
        )).fetchall()
    outcomes = []
    for order in rows:
        if not is_sandbox_order(order[0]):
            continue
        if min_age_seconds:
            now = int(time.time())
            async with db_backend.connect() as db:
                claimed = await db.execute(
                    """UPDATE web_payment_orders SET updated_at_epoch=? WHERE order_id=?
                       AND status IN ('creating','pending') AND updated_at_epoch<=?""",
                    (now, order[0], now - min_age_seconds),
                )
                await db.commit()
            if not claimed.rowcount:
                continue
        try:
            remote = await provider.find_order(order[0])
            await apply_order(order, remote)
            log.info("IteroPay polling order_id=%s status=%s", order[0], remote.get("status"))
            action = "checked"
        except IteroPayError as exc:
            if exc.status != 404:
                log.warning("IteroPay reconciliation unavailable order_id=%s status=%s", order[0], exc.status)
                outcomes.append({"order_id": order[0], "action": "rate_limited" if exc.status == 429 else "unavailable"})
                break
            action = "not_found"
        except (ValueError, TypeError):
            log.warning("Invalid IteroPay reconciliation binding order_id=%s", order[0])
            action = "mismatch"
        if action != "checked":
            async with db_backend.connect() as db:
                now = int(time.time())
                await db.execute(
                    """UPDATE web_payment_orders SET updated_at_epoch=?,
                       status=CASE WHEN ?=1 AND status='creating' AND invoice_id IS NULL
                       THEN 'failed' ELSE status END
                       WHERE order_id=? AND status IN ('creating','pending')""",
                    (now, int(action == "not_found" and now - order[9] >= 86400), order[0]),
                )
                await db.commit()
        outcomes.append({"order_id": order[0], "action": action})
    return outcomes
