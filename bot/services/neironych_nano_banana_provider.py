"""Public Nano Banana 2.1 using Neironych's native, idempotent image API."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import sqlite3
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import psycopg

from bot.services.media_input_utils import image_sources_to_supported_image_urls
from bot.services.neironych_nano_banana_admin_service import (
    NanoLabError,
    NeironychNanoBananaAdminService,
)
from bot.services.neironych_seedance_admin_service import NeironychSeedanceAdminService

logger = logging.getLogger(__name__)
MODEL = "nano-banana-2.1"
PREFIX = "nbn:"
_RESULT_PATH = re.compile(r"/api/v1/media/results/([A-Za-z0-9_-]+)/[0-9]+/[a-f0-9]{64}")


def native_task_id(local_task_id: str, *, model: str = MODEL, prefix: str = PREFIX) -> str:
    return prefix + str(uuid.uuid5(uuid.NAMESPACE_URL, f"neuromix:{model}:{local_task_id}"))


def native_client_id(task_id: str, *, prefix: str = PREFIX) -> str | None:
    if not isinstance(task_id, str) or not task_id.startswith(prefix):
        return None
    try:
        key = str(uuid.UUID(task_id[len(prefix):]))
    except ValueError:
        return None
    return key if task_id == prefix + key else None


def trusted_native_result_url(url: str) -> bool:
    """Only allow signed image result links from the configured API origin."""
    try:
        expected = urlsplit(os.getenv("NEIRONYCH_API_BASE_URL", "").strip() or NeironychSeedanceAdminService.API_BASE)
        parsed = urlsplit(url)
        return bool(
            parsed.scheme == expected.scheme == "https"
            and bool(parsed.hostname)
            and parsed.hostname == expected.hostname
            and parsed.port in (None, 443) and expected.port in (None, 443)
            and not parsed.username and not parsed.password
            and not parsed.query and not parsed.fragment
            and _RESULT_PATH.fullmatch(parsed.path)
        )
    except (TypeError, ValueError):
        return False


class NeironychNanoBananaProvider:
    """None means no paid POST was sent; other results prohibit another provider."""

    model = MODEL
    prefix = PREFIX
    api_class = NeironychNanoBananaAdminService

    def __init__(self) -> None:
        self.api = self.api_class()

    @classmethod
    def task_id(cls, local_task_id: str) -> str:
        return native_task_id(local_task_id, model=cls.model, prefix=cls.prefix)

    @classmethod
    def client_id(cls, task_id: str) -> str | None:
        return native_client_id(task_id, prefix=cls.prefix)

    @property
    def configured(self) -> bool:
        return self.api.enabled

    async def submit(
        self,
        prompt: str,
        aspect_ratio: str,
        resolution: str,
        image_input: list[str] | None,
        *,
        local_task_id: str,
        before_submit: Callable[[str], Awaitable[None]] | None = None,
    ) -> dict[str, Any] | None:
        if not self.configured or not local_task_id:
            return None
        # The public model supports some legacy requests (auto, image-only)
        # that the native 2.1 contract cannot represent. Preserve rather than
        # silently changing their meaning or dropping a required reference.
        references = await asyncio.to_thread(image_sources_to_supported_image_urls, image_input or [])
        try:
            path, body = self.api.build_payload(
                model=self.model, prompt=prompt, ratio=aspect_ratio, resolution=resolution,
                references=references,
            )
        except (ValueError, TypeError):
            logger.info("neironych_nano unsupported input before submission")
            return None
        if len(references) != len(image_input or []):
            return None
        try:
            available = await asyncio.wait_for(self.api.available_models(), timeout=10)
        except (NanoLabError, TimeoutError):
            logger.warning("neironych_nano catalog unavailable before submission")
            return None
        if self.model not in available:
            logger.warning("neironych_nano model absent before submission")
            return None

        task_id = self.task_id(local_task_id)
        key = self.client_id(task_id)
        if before_submit is not None:
            # Await the durable correlation write before any provider debit.
            await before_submit(task_id)
        logger.info("neironych_nano public submit local_task_id=%s client_request_id=%s refs=%s",
                    local_task_id, key, len(references))
        queued = {"task_id": task_id, "provider_task_id": task_id, "provider": "neironych", "provider_model": self.model}
        try:
            # The catalog has already been checked; use the exact same-key
            # native call contract without a second preflight.
            await self.api.generate(path, body, key, recovery=True)
        except NanoLabError as exc:
            logger.warning(
                "neironych_nano public outcome client_request_id=%s http=%s definitive=%s",
                key, exc.status, exc.definitive,
            )
            if exc.definitive:
                return {"error": "provider_rejected", "retryable": False, "provider": "neironych", "provider_model": self.model}
            if exc.status == 503 and before_submit is not None:
                await self._recover_submit_503(path, body, key, task_id, before_submit, exc.retry_after)
            # A timeout/conflict/5xx may already have incurred provider work.
            # Poll the original client UUID; NEVER create a KIE replacement.
        return queued

    async def _recover_submit_503(
        self, path: str, body: dict[str, Any], key: str, task_id: str,
        before_submit: Callable[[str], Awaitable[None]], retry_after: str,
    ) -> None:
        """One bounded same-call retry; a missing receipt is the only replay gate."""
        # Do not shorten a server-requested delay or hold the submit worker for
        # an unbounded interval. The existing UUID poll remains the safe fallback.
        delay = 1.0
        if retry_after:
            try:
                delay = max(delay, float(retry_after))
            except ValueError:
                try:
                    delay = max(delay, (parsedate_to_datetime(retry_after) - datetime.now(UTC)).total_seconds())
                except (ValueError, TypeError, OverflowError):
                    return
        if delay > 5:
            logger.info("neironych_nano 503 retry deferred client_request_id=%s", key)
            return
        await asyncio.sleep(delay)
        try:
            await asyncio.wait_for(self.api.status(key), timeout=5)
        except NanoLabError as exc:
            if exc.status != 404:
                return
        except TimeoutError:
            return
        else:
            # Even a malformed or mismatched response is not a verified absence.
            return
        try:
            # Refresh the caller's existing submission fence. A lost or expired
            # local intent must never authorize a further paid operation.
            await before_submit(task_id)
        except (RuntimeError, sqlite3.Error, psycopg.Error, OSError, ValueError, TypeError) as exc:
            logger.warning("neironych_nano 503 retry fence unavailable client_request_id=%s error_type=%s",
                           key, type(exc).__name__)
            return
        logger.info("neironych_nano 503 retry same client_request_id=%s", key)
        try:
            await self.api.generate(path, body, key, recovery=True)
        except NanoLabError as exc:
            # The first attempt was ambiguous. Even a definitive second rejection
            # cannot establish that the earlier operation was never accepted.
            logger.warning("neironych_nano 503 retry outcome client_request_id=%s http=%s", key, exc.status)

    async def get_task_status(self, task_id: str) -> dict[str, Any] | None:
        key = self.client_id(task_id)
        if not key:
            return None
        try:
            record = await self.api.status(key)
        except NanoLabError as exc:
            if exc.status != 404:
                logger.warning("neironych_nano status unavailable client_request_id=%s http=%s", key, exc.status)
            return None
        if record.get("client_request_id") != key or record.get("model_slug") != self.model:
            logger.error("neironych_nano status binding mismatch client_request_id=%s", key)
            return None
        state = str(record.get("status") or "").lower()
        if state in {"failed", "cancelled", "canceled", "expired", "rejected"}:
            return {"status": "failed", "error": "neironych_generation_failed"}
        if state == "completed":
            result_url = record.get("result_url")
            if isinstance(result_url, str) and trusted_native_result_url(result_url):
                match = _RESULT_PATH.fullmatch(urlsplit(result_url).path)
                if match and match.group(1) == str(record.get("id") or ""):
                    return {"status": "completed", "result_url": result_url}
            # A completed result may still be awaiting media persistence.
            return {"status": "pending"}
        return {"status": "pending"}

    async def get_completed_result(self, task_id: str, payload: dict[str, Any]) -> dict[str, str] | None:
        if not self.client_id(task_id):
            return None
        url = payload.get("result_url")
        if payload.get("status") == "completed" and isinstance(url, str) and trusted_native_result_url(url):
            return {"result_url": url}
        return None


class NeironychNanoBanana3Service(NeironychNanoBananaAdminService):
    """Native Nano Banana 3 contract; keep the existing admin lab unchanged."""

    MODELS = ("nano-banana-3",)


class NeironychNanoBanana3Provider(NeironychNanoBananaProvider):
    """Separate model identity and task namespace; never replace with 2.1/KIE."""

    model = "nano-banana-3"
    prefix = "nb3:"
    api_class = NeironychNanoBanana3Service

    async def submit(
        self,
        prompt: str,
        aspect_ratio: str,
        resolution: str,
        image_input: list[str] | None,
        *,
        local_task_id: str,
        before_submit: Callable[[str], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        # A caller must persist the intent before a paid POST; without it
        # crash recovery could initiate another paid request.
        if before_submit is None:
            return {"error": "missing_submission_intent", "retryable": False,
                    "provider": "neironych", "provider_model": self.model}
        result = await super().submit(
            prompt, aspect_ratio, resolution, image_input,
            local_task_id=local_task_id, before_submit=before_submit,
        )
        if result is None:
            return {"error": "provider_unavailable", "retryable": False,
                    "provider": "neironych", "provider_model": self.model}
        return result


nano_banana_3_provider = NeironychNanoBanana3Provider()
