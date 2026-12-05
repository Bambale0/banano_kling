"""IteroPay settlement for browser-owned NEUROMIX web payment orders."""

import json
import logging
import os
import re
import time
from urllib.parse import urlsplit

from aiohttp import web

from bot import db as db_backend
from bot.services.iteropay import IteroPay, IteroPayError, verify_callback

log = logging.getLogger(__name__)
ORDER_SUFFIX = r"[a-f0-9]{32}"
ORDER_MODES = {"web_it_test_": "test", "web_it_live_": "live"}
FAILED = {"canceled", "expired"}
PENDING = {"pending", "processing"}
EVENTS = {"payin.succeeded", "payin.canceled", "payin.expired", "payin.dispute"}


def order_mode(order_id: str) -> str | None:
    for prefix, mode in ORDER_MODES.items():
        if re.fullmatch(prefix + ORDER_SUFFIX, order_id):
            return mode
    return None


def selected_mode() -> str:
    return os.getenv("WEB_ITEROPAY_MODE", "").strip()


def validate_order(order, remote: dict, mode: str) -> None:
    from bot.web_commerce import _minor

    identifier = remote.get("id")
    status = remote.get("status")
    if (
        not isinstance(identifier, str) or not re.fullmatch(r"pin_[A-Za-z0-9_-]{1,80}", identifier)
        or (order[6] and order[6] != identifier)
        or remote.get("external_id") != order[0] or remote.get("type") != "payin"
        or remote.get("currency") != "RUB" or remote.get("method") != "sbp"
        or remote.get("livemode") is not (mode == "live")
        or _minor(remote.get("amount")) != order[3]
        or not isinstance(status, str) or status not in PENDING | FAILED | {"succeeded", "dispute"}
    ):
        raise ValueError("IteroPay order binding or amount mismatch")


async def apply_order(order, remote: dict, mode: str) -> None:
    from bot.web_commerce import _settle

    validate_order(order, remote, mode)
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
        await _settle(order, scope="live" if mode == "live" else "sandbox")
    elif status == "dispute" or (status in FAILED and order[5] == "credited"):
        log.warning("IteroPay order requires financial review order_id=%s status=%s", order[0], status)


async def start_order(order, provider: IteroPay) -> None:
    amount = f"{order[3] // 100}.{order[3] % 100:02d}"
    body = json.dumps({
        "external_id": order[0], "amount": amount, "currency": "RUB", "method": "sbp",
    }, separators=(",", ":")).encode()
    try:
        remote = await provider.request("POST", "/v1/payins", body=body, idempotency_key=order[0])
    except IteroPayError as exc:
        if exc.status != 409 or exc.code != "DUPLICATE_EXTERNAL_ID":
            raise
        remote = await provider.find_order(order[0])
    await apply_order(order, remote, provider.mode)


async def callback(request: web.Request) -> web.Response:
    from bot.web_commerce import _get_order, has_existing_web_orders

    mode = request.match_info["mode"]
    provider = IteroPay.configured(mode)
    if not provider or request.headers.get("X-DP-Mode") != mode:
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
                or event["type"] != event_type or event["livemode"] is not (mode == "live")):
            return web.Response(status=400)
        if event_type == "test.ping" and mode == "test":
            return web.Response(status=204)
        if event_type not in EVENTS:
            return web.Response(status=204)
        payload = event["data"]
        order_id = payload["external_id"]
        if not isinstance(order_id, str) or order_mode(order_id) != mode:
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
                "SELECT 1 FROM web_iteropay_events WHERE mode=? AND event_id=?", (mode, event_id),
            )).fetchone():
                return web.Response(status=204)
        remote = await provider.find_order(order_id)
        if remote.get("id") != payload.get("id"):
            raise ValueError("Unexpected callback order id")
        await apply_order(order, remote, mode)
        async with db_backend.connect() as db:
            await db.execute(
                """INSERT INTO web_iteropay_events(mode,event_id,order_id) VALUES (?,?,?)
                   ON CONFLICT(mode,event_id) DO NOTHING""",
                (mode, event_id, order_id),
            )
            await db.commit()
    except IteroPayError:
        return web.Response(status=503)
    except (ValueError, TypeError):
        log.warning("Invalid IteroPay event binding order_id=%s event_id=%s", order_id, event_id)
        return web.Response(status=409)
    return web.Response(status=204)


async def reconcile_pending(limit: int = 25) -> list[dict]:
    from bot.web_commerce import has_existing_web_orders

    providers = {mode: client for mode in ORDER_MODES.values()
                 if (client := IteroPay.configured(mode))}
    if not providers or not await has_existing_web_orders():
        return []
    outcomes = []
    for prefix, mode in ORDER_MODES.items():
        provider = providers.get(mode)
        if not provider:
            continue
        async with db_backend.connect() as db:
            rows = await (await db.execute(
                """SELECT order_id,account_id,package_id,amount_minor,credit_amount,
                          status,invoice_id,contract_id,payment_url,created_at_epoch
                   FROM web_payment_orders
                   WHERE order_id LIKE ? AND status IN ('creating','pending')
                   ORDER BY updated_at_epoch LIMIT ?""",
                (prefix + "%", max(1, min(100, limit))),
            )).fetchall()
        for order in rows:
            if order_mode(order[0]) != mode:
                continue
            try:
                await apply_order(order, await provider.find_order(order[0]), mode)
                action = "checked"
            except IteroPayError as exc:
                if exc.status == 429:
                    break
                if exc.status != 404:
                    log.warning("IteroPay reconciliation unavailable status=%s", exc.status)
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
