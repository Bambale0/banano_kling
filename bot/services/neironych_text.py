"""Dedicated Neironych transport for the two text-only workflows."""

import asyncio
import hashlib
import json
import logging
import os
import uuid

import aiohttp

from bot.config import config
from bot.services.happywan_neironych import _origin
from bot.services.openrouter_qwen38_service import _extract_chat_text

logger = logging.getLogger(__name__)
_GPT_RESPONSES_MODEL = "gpt-6.2-sol"
_DEFAULT_FALLBACKS = "qwen3.8-max,gpt-6.2-sol"
_SUPPORTED_FALLBACKS = {"qwen4-max", "qwen3.8-max", _GPT_RESPONSES_MODEL}


def _confirmed_pre_admission_refusal(response, data, operation, *, first_attempt):
    """Only proven unadmitted requests can move to a new paid operation.

    The API's opt-in receipt durably fences the rejected idempotency key.
    A generic 503, even with a matching detail, is not that receipt.
    """
    headers = getattr(response, "headers", {})
    if headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
        return None
    trace = headers.get("X-Request-Id", "")
    try:
        if str(uuid.UUID(trace)) != trace.lower():
            return None
    except (ValueError, AttributeError, TypeError):
        return None
    if response.status == 404 and first_attempt and data == {"detail": "model_not_available"}:
        # Exact authenticated model-access rejection before pricing/submission.
        # A generic route 404 or a 404 after an ambiguous attempt is not proof.
        return "model_not_available"
    if (
        response.status == 503
        and data == {"detail": "provider_temporarily_unavailable"}
        and headers.get("X-Submission-State") == "not-accepted-v1"
        and headers.get("X-Client-Request-Id") == operation
        and headers.get("X-Idempotency-Key-Sha256") == hashlib.sha256(operation.encode()).hexdigest()
    ):
        return "provider_temporarily_unavailable"
    return None


def _extract_responses_text(data):
    if data.get("status") != "completed" or data.get("error"):
        raise RuntimeError("Incomplete response")
    parts = []
    for item in data["output"]:
        if item.get("type") != "message" or item.get("role") != "assistant":
            continue
        if item.get("status", "completed") != "completed":
            raise RuntimeError("Incomplete response")
        for part in item["content"]:
            if part.get("type") == "refusal" or part.get("refusal"):
                raise RuntimeError("Refused response")
            if part.get("type") == "output_text" and isinstance(part.get("text"), str) and part["text"].strip():
                parts.append(part["text"].strip())
    if not parts:
        raise RuntimeError("Empty response")
    return "\n".join(parts)


class NeironychText:
    def __init__(self):
        self.api_key = os.getenv("NEIRONYCH_API_KEY", "").strip()
        self.model = os.getenv("NEIRONYCH_TEXT_MODEL", "qwen4-max").strip()
        raw_fallbacks = os.getenv(
            "NEIRONYCH_TEXT_FALLBACK_MODELS",
            _DEFAULT_FALLBACKS if self.model == "qwen4-max" else "",
        )
        fallbacks = tuple(dict.fromkeys(m.strip() for m in raw_fallbacks.split(",") if m.strip() and m.strip() != self.model))
        if len(fallbacks) <= 2 and all(m in _SUPPORTED_FALLBACKS for m in fallbacks):
            self.fallback_models = fallbacks
        else:
            logger.error("neironych_text invalid fallback configuration; using primary only")
            self.fallback_models = ()
        self.max_tokens = max(256, config.QWEN38_PROMPT_MAX_TOKENS)
        self.timeout_seconds = max(30, config.QWEN38_PROMPT_TIMEOUT_SECONDS)
        self.max_attempts = min(3, max(1, config.QWEN38_PROMPT_MAX_ATTEMPTS))
        try:
            self.origin = _origin()
            self.url = self.origin + ("/v1/responses" if self.model == _GPT_RESPONSES_MODEL else "/v1/chat/completions")
        except ValueError:
            self.origin = self.url = ""
        self.enabled = bool(self.api_key and self.model and self.url)

    def _request_body(self, model, messages, json_response):
        if model == _GPT_RESPONSES_MODEL:
            body = {
                "model": model, "input": messages, "stream": False,
                "max_output_tokens": self.max_tokens, "reasoning": {"effort": "low"},
            }
            if json_response:
                body["text"] = {"format": {"type": "json_object"}}
            return self.origin + "/v1/responses", body
        body = {
            "model": model, "messages": messages, "stream": False,
            "max_tokens": self.max_tokens, "enable_thinking": False,
        }
        if json_response:
            body["response_format"] = {"type": "json_object"}
        return self.origin + "/v1/chat/completions", body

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
        root_operation = uuid.uuid4().hex
        models = (self.model, *self.fallback_models)
        timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)

        async with aiohttp.ClientSession(timeout=timeout) as session:
            for index, model in enumerate(models):
                operation = root_operation if index == 0 else uuid.uuid5(
                    uuid.NAMESPACE_URL, root_operation + ":" + model
                ).hex
                has_next = index + 1 < len(models)
                url, body = self._request_body(model, messages, json_response)
                headers = {
                    "Authorization": f"Bearer {self.api_key}",
                    "Idempotency-Key": operation,
                    "X-Client-Request-Id": operation,
                }
                if has_next:
                    headers["X-Submission-Receipt"] = "v1"
                for attempt in range(1, self.max_attempts + 1):
                    try:
                        async with session.post(
                            url, headers=headers, json=body, allow_redirects=False,
                        ) as response:
                            status = response.status
                            logger.info(
                                "neironych_text operation=%s model=%s json=%s attempt=%s status=%s",
                                operation, model, json_response, attempt, status,
                            )
                            if status == 200:
                                try:
                                    data = json.loads(await response.text())
                                    if model == _GPT_RESPONSES_MODEL:
                                        return _extract_responses_text(data)
                                    if data["choices"][0].get("finish_reason") in {"length", "content_filter"}:
                                        raise RuntimeError("Incomplete response")
                                    return _extract_chat_text(data)
                                except (ValueError, KeyError, TypeError, IndexError, AttributeError, RuntimeError):
                                    raise RuntimeError("Text analysis returned invalid response") from None
                            reason = None
                            if has_next and status in (404, 503):
                                try:
                                    data = json.loads(await response.text())
                                except ValueError:
                                    data = None
                                reason = _confirmed_pre_admission_refusal(
                                    response, data, operation, first_attempt=attempt == 1,
                                )
                            if reason:
                                logger.info(
                                    "neironych_text fallback operation=%s model=%s next_model=%s reason=%s",
                                    operation, model, models[index + 1], reason,
                                )
                                break
                            retryable = status in (408, 409, 425, 429) or 500 <= status < 600
                            if not retryable or attempt == self.max_attempts:
                                raise RuntimeError(f"Text analysis HTTP {status}")
                    except (aiohttp.ClientError, TimeoutError) as exc:
                        # Ambiguous transport failure must not trigger a new
                        # operation (or fall back to another paid model).
                        logger.warning("neironych_text operation=%s error=%s", operation, type(exc).__name__)
                        raise RuntimeError("Text analysis unavailable") from None
                    # Only response-based transient retries with the original
                    # idempotency key and identical model/payload.
                    await asyncio.sleep(2 ** (attempt - 1))

        raise RuntimeError("Text analysis unavailable")


neironych_text = NeironychText()
