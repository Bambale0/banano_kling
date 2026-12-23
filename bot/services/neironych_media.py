"""Photo and sampled video analysis via Neironych."""
import asyncio
import base64
import io
import json
import logging
import math
import os
import uuid

import aiohttp
from PIL import Image, ImageDraw, ImageOps

from bot.config import config
from bot.services.happywan_neironych import _origin
from bot.services.openrouter_qwen38_service import _extract_chat_text

logger = logging.getLogger(__name__)


def _video_contact_sheet(frames: list[str], duration: float) -> str:
    """Preserve every sampled frame in one bounded, timestamped visual input.

    GPT 6.2 accepts a single image reliably for long video sequences; sending
    multiple independent images was rejected on real published videos.
    """
    count = len(frames)
    cols = math.ceil(math.sqrt(count))
    rows = math.ceil(count / cols)
    label_height = 24
    tile_size = min(384, 1920 // cols, 1920 // rows - label_height)
    if tile_size <= 0:
        raise ValueError("Too many sampled frames for contact sheet")
    with Image.new("RGB", (cols * tile_size, rows * (tile_size + label_height)), (18, 18, 18)) as sheet:
        draw = ImageDraw.Draw(sheet)
        for i, url in enumerate(frames):
            prefix, sep, encoded = url.partition(",")
            if not sep or not prefix.startswith("data:image/") or not prefix.endswith(";base64"):
                raise ValueError("Expected locally sampled image frame")
            with Image.open(io.BytesIO(base64.b64decode(encoded, validate=True))) as image:
                tile = ImageOps.contain(image.convert("RGB"), (tile_size, tile_size))
            x = (i % cols) * tile_size
            y = (i // cols) * (tile_size + label_height)
            sheet.paste(tile, (x + (tile_size - tile.width) // 2, y + (tile_size - tile.height) // 2))
            label = str(i + 1)
            if duration > 0:
                label += f" | {(i + 0.5) * duration / count:.2f}s"
            draw.text((x + 5, y + tile_size + 3), label, fill="white")
        with io.BytesIO() as output:
            sheet.save(output, format="JPEG", quality=82)
            return "data:image/jpeg;base64," + base64.b64encode(output.getvalue()).decode("ascii")


class NeironychMedia:
    def __init__(self):
        self.api_key = os.getenv("NEIRONYCH_API_KEY", "").strip()
        self.model = os.getenv("NEIRONYCH_MEDIA_MODEL", "gpt-6.2-sol").strip()
        self.fallback_model = os.getenv("NEIRONYCH_MEDIA_FALLBACK_MODEL", "qwen4-max").strip()
        try:
            self.url = _origin() + ("/v1/responses" if self.model == "gpt-6.2-sol" else "/v1/chat/completions")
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
        if self.model == "gpt-6.2-sol" and len(frames) > 2:
            sheet = await asyncio.to_thread(_video_contact_sheet, frames, duration)
            content = [
                {"type": "text", "text": user_instruction + (
                    f"\nОдин контактный лист: {len(frames)} кадров слева направо, сверху вниз. "
                    "Подписи показывают номер и примерное время. Не придумывай звук."
                )},
                {"type": "image_url", "image_url": {"url": sheet}},
            ]
            return await self._send([{"role": "user", "content": content}], as_json=False)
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
        body = {"model": self.model, "messages": messages, "stream": False,
                "max_tokens": max(256, config.QWEN38_PROMPT_MAX_TOKENS)}
        if self.model == "gpt-6.2-sol":
            inputs = []
            for message in messages:
                content = message["content"]
                if isinstance(content, list):
                    content = [
                        {"type": "input_text", "text": part["text"]}
                        if part["type"] == "text"
                        else {"type": "input_image", "image_url": part["image_url"]["url"]}
                        for part in content
                    ]
                inputs.append({"role": message["role"], "content": content})
            body = {
                "model": self.model, "input": inputs, "stream": False,
                "max_output_tokens": body["max_tokens"], "reasoning": {"effort": "low"},
            }
            if as_json:
                body["text"] = {"format": {"type": "json_object"}}
        elif as_json:
            body["response_format"] = {"type": "json_object"}
        timeout = aiohttp.ClientTimeout(total=max(30, config.QWEN38_PROMPT_TIMEOUT_SECONDS))
        async with aiohttp.ClientSession(timeout=timeout) as session:
            return await self._send_model(
                session, body, operation, as_json=as_json,
                allow_fallback=(self.model == "qwen3.8-max" and self.fallback_model == "qwen4-max"),
            )

    async def _confirmed_terminal_failure(self, session, response, operation):
        """Do not submit another billed model on a network or unknown outcome."""
        try:
            error = json.loads(await response.text())
            if (not isinstance(error, dict) or not isinstance(error.get("error"), dict)
                    or error["error"].get("type") != "provider_temporarily_unavailable"):
                return False
            request_id = error.get("request_id")
            if not isinstance(request_id, str) or str(uuid.UUID(request_id)) != request_id:
                return False
            # This lookup accepts the primary idempotency key even when
            # X-Client-Request-Id was absent. Only the matching terminal
            # generation, closed without a charge, permits a new model key.
            url = self.url.removesuffix("/v1/chat/completions")
            url += "/api/v1/generations/by-client-request-id/" + operation
            async with session.get(
                url, headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=aiohttp.ClientTimeout(total=10), allow_redirects=False,
            ) as lookup:
                if lookup.status != 200:
                    return False
                data = json.loads(await lookup.text())
            return (
                isinstance(data, dict)
                and data.get("id") == request_id
                and data.get("idempotency_key") == operation
                and data.get("model_slug") == self.model
                and data.get("status") == "failed"
                and "actual_charge_rub" in data and data["actual_charge_rub"] is None
                and data.get("public_error_code") == "provider_temporarily_unavailable"
            )
        except (aiohttp.ClientError, TimeoutError, ValueError, TypeError):
            return False

    async def _send_model(self, session, body, operation, *, as_json, allow_fallback):
        headers = {"Authorization": f"Bearer {self.api_key}", "Idempotency-Key": operation}
        model = body["model"]
        attempts = min(3, max(1, config.QWEN38_PROMPT_MAX_ATTEMPTS))
        for attempt in range(1, attempts + 1):
            fallback_confirmed = False
            try:
                async with session.post(self.url, headers=headers, json=body,
                                        allow_redirects=False) as response:
                    status = response.status
                    logger.info("neironych_media operation=%s model=%s kind=%s attempt=%s status=%s",
                                operation, model, "photo" if as_json else "video", attempt, status)
                    if status == 200:
                        try:
                            data = json.loads(await response.text())
                            if model == "gpt-6.2-sol":
                                if data.get("status") != "completed":
                                    raise RuntimeError("Incomplete media analysis")
                                parts = [
                                    part["text"].strip()
                                    for item in data["output"] if item.get("type") == "message"
                                    and item.get("role") == "assistant"
                                    for part in item["content"] if part.get("type") == "output_text"
                                    and isinstance(part.get("text"), str) and part["text"].strip()
                                ]
                                if not parts:
                                    raise RuntimeError("Empty media response")
                                return "\n".join(parts)
                            if data["choices"][0].get("finish_reason") == "length":
                                raise RuntimeError("Incomplete media analysis")
                            return _extract_chat_text(data)
                        except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
                            raise RuntimeError("Invalid media response") from exc
                    if status == 503 and allow_fallback:
                        fallback_confirmed = await self._confirmed_terminal_failure(session, response, operation)
                    retryable = status in (408, 409, 425, 429) or status >= 500
                    if not fallback_confirmed and (not retryable or attempt == attempts):
                        raise RuntimeError(f"Media analysis HTTP {status}")
            except (aiohttp.ClientError, TimeoutError) as exc:
                logger.warning("neironych_media operation=%s attempt=%s error=%s",
                               operation, attempt, type(exc).__name__)
                if attempt == attempts:
                    raise RuntimeError("Media analysis unavailable") from exc
            if fallback_confirmed:
                # The failed primary generation is immutable and unbilled.
                # All retries of the replacement use one derived key; no
                # third route is selected even if the replacement fails.
                fallback_operation = uuid.uuid5(uuid.NAMESPACE_URL, operation + ":qwen4-max").hex
                logger.info("neironych_media fallback operation=%s fallback_operation=%s model=%s",
                            operation, fallback_operation, self.fallback_model)
                return await self._send_model(
                    session, {**body, "model": self.fallback_model, "enable_thinking": False},
                    fallback_operation, as_json=as_json, allow_fallback=False,
                )
            await asyncio.sleep(2 ** (attempt - 1))


neironych_media = NeironychMedia()
