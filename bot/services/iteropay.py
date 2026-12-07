"""Signed IteroPay API v1 client and webhook authentication."""

import hashlib
import hmac
import os
import time
from base64 import b64encode
from dataclasses import dataclass
from urllib.parse import quote
from uuid import uuid4

import aiohttp
from yarl import URL

_SANDBOX_HOST = "https://sandbox-api.iteropay.com"
_TEST_SETTINGS = {
    "KEY_ID": "dp_test_",
    "SIGNING_SECRET": "dpsk_",
    "WEBHOOK_SECRET": "whsec_",
}


def _sandbox_credentials() -> dict[str, str]:
    return {name: os.getenv(f"ITEROPAY_TEST_{name}", "").strip() for name in _TEST_SETTINGS}


def _valid_credential(name: str, value: str) -> bool:
    prefix = _TEST_SETTINGS[name]
    return value.startswith(prefix) and len(value) > len(prefix)


def missing_sandbox_settings() -> list[str]:
    return [name for name, value in _sandbox_credentials().items()
            if name != "WEBHOOK_SECRET" and not _valid_credential(name, value)]


class IteroPayError(Exception):
    def __init__(self, status: int, code: str = ""):
        self.status = status
        self.code = code
        super().__init__(f"IteroPay HTTP {status}")


def signature(secret, method, path, query, timestamp, nonce, body):
    canonical = "\n".join((
        method.upper(), path, query, timestamp, nonce, hashlib.sha256(body).hexdigest(),
    ))
    return b64encode(hmac.digest(secret.encode(), canonical.encode(), "sha256")).decode()


def verify_callback(secret: str, header: str, body: bytes) -> bool:
    if not _valid_credential("WEBHOOK_SECRET", secret):
        return False
    parts = [part.partition("=") for part in header.split(",")]
    timestamps = [value for key, sep, value in parts if key == "t" and sep]
    signatures = [value for key, sep, value in parts if key == "v1" and sep]
    if len(timestamps) != 1 or len(signatures) != 1:
        return False
    stamp, mac = timestamps[0], signatures[0]
    if not stamp.isascii() or not stamp.isdecimal() or len(stamp) > 12:
        return False
    if abs(time.time() - int(stamp)) > 300 or not mac.isascii() or len(mac) != 64:
        return False
    expected = hmac.new(secret.encode(), stamp.encode() + b"." + body, "sha256").hexdigest()
    return hmac.compare_digest(expected, mac)


@dataclass(frozen=True, repr=False)
class IteroPay:
    key: str
    secret: str
    webhook_secret: str = ""

    @classmethod
    def configured(cls):
        credentials = _sandbox_credentials()
        if all(_valid_credential(name, credentials[name]) for name in ("KEY_ID", "SIGNING_SECRET")):
            webhook = credentials["WEBHOOK_SECRET"]
            return cls(credentials["KEY_ID"], credentials["SIGNING_SECRET"],
                       webhook if _valid_credential("WEBHOOK_SECRET", webhook) else "")
        return None

    async def request(self, method, path, *, query="", body=b"", idempotency_key=None):
        timestamp, nonce = str(time.time_ns() // 1_000_000), uuid4().hex
        headers = {
            "User-Agent": "NEUROMIX-Checkout/1.0",
            "X-DP-Key": self.key, "X-DP-Timestamp": timestamp, "X-DP-Nonce": nonce,
            "X-DP-Mode": "test",
            "X-DP-Signature": signature(self.secret, method, path, query, timestamp, nonce, body),
        }
        if idempotency_key:
            headers.update({"Idempotency-Key": idempotency_key, "Content-Type": "application/json"})
        url = URL(_SANDBOX_HOST + path + ("?" + query if query else ""), encoded=True)
        try:
            async with (
                aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as session,
                session.request(method, url, data=body or None, headers=headers,
                                allow_redirects=False) as response,
            ):
                try:
                    result = await response.json()
                except (ValueError, aiohttp.ContentTypeError):
                    result = {}
                if not 200 <= response.status < 300 or not isinstance(result, dict):
                    code = result.get("code", "") if isinstance(result, dict) else ""
                    raise IteroPayError(response.status, code)
                return result
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise IteroPayError(503) from exc

    async def find_order(self, external_id):
        return await self.request("GET", "/v1/orders", query="external_id=" + quote(external_id, safe=""))
