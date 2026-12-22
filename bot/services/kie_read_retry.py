"""Bounded recovery for read-only KIE status/balance lookups, never creates."""
from __future__ import annotations

import asyncio
import json
import math
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import aiohttp


class KieReadUnavailable(RuntimeError):
    """The read is unavailable; it does not establish a generation outcome."""

    def __init__(self, status: int = 0):
        super().__init__("Status lookup temporarily unavailable")
        self.status = status


class KieReadInvalidJSON(ValueError):
    """Malformed response without retaining the upstream body."""

    def __init__(self, status: int):
        super().__init__("Invalid lookup JSON")
        self.status = status


def _short_lookup_retry_delay(value: str) -> float | None:
    """One short retry only; defer longer backoff to the normal status poll."""
    if not value:
        return 1.0
    try:
        delay = float(value)
    except ValueError:
        try:
            delay = (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
    if not math.isfinite(delay) or delay > 5:
        return None
    return max(1.0, delay)


async def read_json_with_503_retry(
    session: aiohttp.ClientSession,
    url: str,
    *,
    headers: dict,
    params: dict | None,
    timeout: int,
    reject_http_errors: bool = True,
) -> dict[str, Any]:
    """Retry at most one exact GET, within its original wall-clock deadline."""
    deadline = time.monotonic() + timeout
    for attempt in range(2):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise KieReadUnavailable()
        async with session.get(
            url, headers=headers, params=params,
            timeout=aiohttp.ClientTimeout(total=remaining),
        ) as response:
            # HTTP 503 can be HTML or stale JSON. Neither is trusted task state,
            # even if the body happens to claim code=200.
            if response.status != 503:
                if reject_http_errors and response.status >= 400:
                    raise KieReadUnavailable(response.status)
                try:
                    data = await response.json(content_type=None)
                except json.JSONDecodeError:
                    raise KieReadInvalidJSON(response.status) from None
                if not isinstance(data, dict):
                    raise ValueError("Invalid lookup response")
                if str(data.get("code")) != "503":
                    return data
            retry_after = response.headers.get("Retry-After", "")
        # GET cannot create paid work. Keep the original overall deadline and
        # respect server backoff. No new generation/route or balance mutation.
        delay = _short_lookup_retry_delay(retry_after)
        if attempt or delay is None or delay >= deadline - time.monotonic():
            raise KieReadUnavailable(503)
        await asyncio.sleep(delay)
    raise KieReadUnavailable(503)
