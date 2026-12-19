"""Photo and sampled video analysis via Neironych Chat Completions."""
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


class NeironychMedia:
    def __init__(self):
        self.api_key = os.getenv("NEIRONYCH_API_KEY", "").strip()
        self.model = os.getenv("NEIRONYCH_MEDIA_MODEL", "qwen3.8-max").strip()
        try:
            self.url = _origin() + "/v1/chat/completions"
        except ValueError:
            self.url = ""
        self.enabled = bool(self.api_key and self.model and self.url)

    async def analyze_image(self, *, image_url, system_prompt, user_instruction):
        if not image_url.strip():
            raise ValueError("image_url required")
        return await self._send([
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": [
                {"type": "text", "text": user_instruction},
                {"type": "image_url", "image_url": {"url": image_url}},
            ]},
        ], as_json=True)

    async def analyze_video(self, *, frames, duration, user_instruction):
        if not frames:
            raise ValueError("video frames required")
        content = [{"type": "text", "text": user_instruction +
                    "\nКадры в порядке съёмки, время приблизительное. Не придумывай звук."}]
        for i, url in enumerate(frames):
            label = f"Кадр {i + 1}"
            if duration > 0:
                label += f" ≈ {(i + 0.5) * duration / len(frames):.2f} с"
            content.append({"type": "text", "text": label})
            content.append({"type": "image_url", "image_url": {"url": url}})
        return await self._send([{"role": "user", "content": content}], as_json=False)

    async def _send(self, messages, *, as_json):
        if not self.enabled:
            raise RuntimeError("Media analysis is not configured")
        operation = uuid.uuid4().hex
        headers = {"Authorization": f"Bearer {self.api_key}", "Idempotency-Key": operation}
        body = {"model": self.model, "messages": messages, "stream": False,
                "max_tokens": max(256, config.QWEN38_PROMPT_MAX_TOKENS)}
        if as_json:
            body["response_format"] = {"type": "json_object"}
        timeout = aiohttp.ClientTimeout(total=max(30, config.QWEN38_PROMPT_TIMEOUT_SECONDS))
        attempts = min(3, max(1, config.QWEN38_PROMPT_MAX_ATTEMPTS))
        async with aiohttp.ClientSession(timeout=timeout) as session:
            for attempt in range(1, attempts + 1):
                try:
                    async with session.post(self.url, headers=headers, json=body,
                                            allow_redirects=False) as response:
                        status = response.status
                        logger.info("neironych_media operation=%s model=%s kind=%s attempt=%s status=%s",
                                    operation, self.model, "photo" if as_json else "video", attempt, status)
                        if status == 200:
                            try:
                                data = json.loads(await response.text())
                                if data["choices"][0].get("finish_reason") == "length":
                                    raise RuntimeError("Incomplete media analysis")
                                return _extract_chat_text(data)
                            except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
                                raise RuntimeError("Invalid media response") from exc
                        retryable = status in (408, 409, 425, 429) or status >= 500
                        if not retryable or attempt == attempts:
                            raise RuntimeError(f"Media analysis HTTP {status}")
                except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                    logger.warning("neironych_media operation=%s attempt=%s error=%s",
                                   operation, attempt, type(exc).__name__)
                    if attempt == attempts:
                        raise RuntimeError("Media analysis unavailable") from exc
                await asyncio.sleep(2 ** (attempt - 1))


neironych_media = NeironychMedia()
