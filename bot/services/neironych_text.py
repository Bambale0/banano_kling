"""Dedicated Neironych chat transport for the two text-only workflows."""

import asyncio
import json
import logging
import os
import uuid

import aiohttp

from bot.config import config
from bot.services.happywan_neironych import _origin
from bot.services.openrouter_qwen38_service import _extract_chat_text

logger = logging.getLogger(__name__)


class NeironychText:
    def __init__(self):
        self.api_key = os.getenv("NEIRONYCH_API_KEY", "").strip()
        self.model = os.getenv("NEIRONYCH_TEXT_MODEL", "qwen4-max").strip()
        self.max_tokens = max(256, config.QWEN38_PROMPT_MAX_TOKENS)
        self.timeout_seconds = max(30, config.QWEN38_PROMPT_TIMEOUT_SECONDS)
        self.max_attempts = min(3, max(1, config.QWEN38_PROMPT_MAX_ATTEMPTS))
        try:
            self.url = _origin() + "/v1/chat/completions"
        except ValueError:
            self.url = ""
        self.enabled = bool(self.api_key and self.model and self.url)

    async def analyze_text(self, *, user_instruction, system_prompt=None, json_response=True):
        user_instruction = str(user_instruction or "").strip()
        if not user_instruction:
            raise ValueError("user_instruction is required")
        if not self.enabled:
            raise RuntimeError("Text analysis is not configured")

        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": user_instruction})
        body = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "max_tokens": self.max_tokens,
            "enable_thinking": False,
        }
        if json_response:
            body["response_format"] = {"type": "json_object"}
        operation = uuid.uuid4().hex
        headers = {"Authorization": f"Bearer {self.api_key}", "Idempotency-Key": operation}
        timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)

        async with aiohttp.ClientSession(timeout=timeout) as session:
            for attempt in range(1, self.max_attempts + 1):
                try:
                    async with session.post(
                        self.url, headers=headers, json=body, allow_redirects=False,
                    ) as response:
                        status = response.status
                        logger.info(
                            "neironych_text operation=%s model=%s json=%s attempt=%s status=%s",
                            operation, self.model, json_response, attempt, status,
                        )
                        if status == 200:
                            try:
                                data = json.loads(await response.text())
                                if data["choices"][0].get("finish_reason") in {"length", "content_filter"}:
                                    raise RuntimeError("Incomplete response")
                                return _extract_chat_text(data)
                            except (ValueError, KeyError, TypeError, IndexError, AttributeError, RuntimeError):
                                raise RuntimeError("Text analysis returned invalid response") from None
                        retryable = status in (408, 409, 425, 429) or 500 <= status < 600
                        if not retryable or attempt == self.max_attempts:
                            raise RuntimeError(f"Text analysis HTTP {status}")
                except (aiohttp.ClientError, TimeoutError) as exc:
                    # An ambiguous transport failure must not trigger a new
                    # operation (or fall back to another paid model).
                    logger.warning("neironych_text operation=%s error=%s", operation, type(exc).__name__)
                    raise RuntimeError("Text analysis unavailable") from None
                # Only a response-based transient retry, with the original
                # idempotency key and identical model/payload.
                await asyncio.sleep(2 ** (attempt - 1))

        raise RuntimeError("Text analysis unavailable")


neironych_text = NeironychText()
