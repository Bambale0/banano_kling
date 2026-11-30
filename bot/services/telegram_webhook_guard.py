"""Telegram webhook authentication and bounded request-body reading."""

from __future__ import annotations

import hashlib
import hmac
import os
import re

from aiohttp import web

SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"
MAX_BODY_BYTES = 1024 * 1024


def resolve_webhook_secret(bot_token: str) -> str:
    explicit = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
    if explicit:
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", explicit):
            raise RuntimeError("Invalid TELEGRAM_WEBHOOK_SECRET")
        return explicit
    if not bot_token:
        raise RuntimeError("Telegram webhook secret unavailable")
    return hmac.new(
        bot_token.encode("utf-8"),
        b"banano-kling:telegram-webhook:v1",
        hashlib.sha256,
    ).hexdigest()


def valid_webhook_secret(request: web.Request, expected: str) -> bool:
    received = request.headers.get(SECRET_HEADER, "")
    return bool(received) and hmac.compare_digest(
        received.encode("utf-8"), expected.encode("utf-8")
    )


async def read_webhook_body(request: web.Request) -> bytes:
    declared = request.content_length
    if declared is not None and declared > MAX_BODY_BYTES:
        raise web.HTTPRequestEntityTooLarge(
            max_size=MAX_BODY_BYTES, actual_size=declared
        )
    body = bytearray()
    async for chunk in request.content.iter_chunked(64 * 1024):
        if len(body) + len(chunk) > MAX_BODY_BYTES:
            raise web.HTTPRequestEntityTooLarge(
                max_size=MAX_BODY_BYTES, actual_size=len(body) + len(chunk)
            )
        body.extend(chunk)
    return bytes(body)
