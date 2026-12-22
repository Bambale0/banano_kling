"""Native Neironych image API for the private Telegram admin lab only."""

from __future__ import annotations

import asyncio
import base64
import binascii
import io
import json
import math
import os
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import aiohttp
from PIL import Image

from bot.services.neironych_seedance_admin_service import NeironychSeedanceAdminService


class NanoLabError(RuntimeError):
    """Sanitized failure; an unknown outcome must retain the original key."""

    def __init__(self, message: str, *, definitive: bool = False, status: int = 0, retry_after: str = ""):
        super().__init__(message)
        self.definitive = definitive
        self.status = status
        self.retry_after = retry_after


@dataclass(frozen=True)
class NanoLabResult:
    data: bytes
    extension: str
    request_id: str


class NeironychNanoBananaAdminService:
    MODELS = ("nano-banana-2.1", "nano-banana-pro")
    RESOLUTIONS = ("1K", "2K", "4K")
    COMMON_RATIOS = ("1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "5:4", "4:5", "21:9")
    EXTRA_RATIOS = ("1:4", "4:1", "1:8", "8:1")
    MAX_REFERENCES = 14
    MAX_PROMPT = 20_000
    MAX_RESPONSE_BYTES = 64 * 1024 * 1024

    def __init__(self, *, api_key: str | None = None, base_url: str | None = None):
        self.api_key = (os.getenv("NEIRONYCH_API_KEY", "") if api_key is None else api_key).strip()
        self.base_url = (
            os.getenv("NEIRONYCH_API_BASE_URL", NeironychSeedanceAdminService.API_BASE)
            if base_url is None else base_url
        ).rstrip("/")
        raw_timeout = os.getenv("NEIRONYCH_HTTP_TIMEOUT_SECONDS", "").strip()
        try:
            timeout = float(raw_timeout or "120")
        except ValueError:
            timeout = 120.0
        self.timeout = max(15.0, timeout) if math.isfinite(timeout) else 120.0

    @property
    def enabled(self) -> bool:
        return bool(self.api_key and self.base_url)

    @classmethod
    def ratios(cls, model: str) -> tuple[str, ...]:
        if model not in cls.MODELS:
            raise ValueError("Неизвестная модель Nano Banana.")
        return cls.COMMON_RATIOS + (cls.EXTRA_RATIOS if model == cls.MODELS[0] else ())

    @classmethod
    def build_payload(
        cls, *, model: str, prompt: str, ratio: str, resolution: str, references: list[str]
    ) -> tuple[str, dict[str, Any]]:
        if model not in cls.MODELS:
            raise ValueError("Неизвестная модель.")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > cls.MAX_PROMPT:
            raise ValueError("Введите промпт (до 20 000 символов).")
        if ratio not in cls.ratios(model):
            raise ValueError("Формат не поддерживается моделью.")
        if resolution not in cls.RESOLUTIONS:
            raise ValueError("Разрешение не поддерживается.")
        if not isinstance(references, list) or len(references) > cls.MAX_REFERENCES:
            raise ValueError("Допустимо до 14 референсов.")
        for ref in references:
            if not isinstance(ref, str):
                raise TypeError("Референс должен быть HTTPS URL.")
            parts = urlsplit(ref)
            if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
                raise ValueError("Референс должен быть HTTPS URL без учётных данных.")
        body: dict[str, Any] = {
            "model": model, "prompt": prompt.strip(), "aspect_ratio": ratio,
            "resolution": resolution.lower(), "n": 1, "response_format": "b64_json",
        }
        if references:
            body["images"] = [{"image_url": ref} for ref in references]
        return ("/v1/images/edits" if references else "/v1/images/generations"), body

    async def _json(
        self, method: str, path: str, *, body: dict | None = None, headers: dict | None = None
    ) -> tuple[dict[str, Any], str]:
        if not self.enabled:
            raise NanoLabError("Ключ Нейроныча не настроен.", definitive=True)
        request_headers = {"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"}
        request_headers.update(headers or {})
        try:
            async with (
                aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=self.timeout)) as session,
                session.request(
                    method, self.base_url + path, json=body, headers=request_headers,
                    allow_redirects=False,
                ) as response,
            ):
                if response.status != 200:
                    # Conflict/timeout/5xx are ambiguous; never replace the key automatically.
                    raise NanoLabError(
                        f"Нейроныч: HTTP {response.status}.",
                        definitive=response.status in {400, 401, 402, 403, 404, 422},
                        status=response.status,
                        retry_after=response.headers.get("Retry-After", ""),
                    )
                raw = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    raw.extend(chunk)
                    if len(raw) > self.MAX_RESPONSE_BYTES:
                        raise NanoLabError("Ответ слишком большой. Сохраните ID запроса.")
                result = await asyncio.to_thread(json.loads, raw)
                if not isinstance(result, dict):
                    raise NanoLabError("Некорректный ответ Нейроныча.")
                return result, response.headers.get("X-Request-Id", "")
        except (TimeoutError, aiohttp.ClientError, ValueError) as exc:
            raise NanoLabError("Ответ Нейроныча не получен. Проверьте статус или восстановите запрос.") from exc

    async def available_models(self) -> set[str]:
        data, _ = await self._json("GET", "/v1/models")
        rows = data.get("data")
        if not isinstance(rows, list):
            raise NanoLabError("Каталог Нейроныча недоступен.")
        return {row["id"] for row in rows if isinstance(row, dict) and row.get("id") in self.MODELS}

    @staticmethod
    def _request_id(value: str) -> str:
        return str(uuid.UUID(value))

    async def status(self, request_id: str) -> dict[str, Any]:
        key = self._request_id(request_id)
        result, _ = await self._json("GET", f"/api/v1/generations/by-client-request-id/{key}")
        return result

    async def generate(
        self, path: str, body: dict[str, Any], request_id: str, *, recovery: bool = False
    ) -> NanoLabResult:
        key = self._request_id(request_id)
        # Revalidate the stored payload; never send to another path or provider.
        try:
            expected_path, expected_body = self.build_payload(
                model=body["model"], prompt=body["prompt"], ratio=body["aspect_ratio"],
                resolution=body["resolution"].upper(),
                references=[row["image_url"] for row in body.get("images", [])],
            )
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            raise NanoLabError("Некорректный сохранённый запрос.", definitive=True) from exc
        if path != expected_path or body != expected_body:
            raise NanoLabError("Сохранённый запрос изменился.", definitive=True)
        if not recovery:
            try:
                available = await self.available_models()
            except NanoLabError as exc:
                raise NanoLabError("Каталог недоступен; генерация не отправлена.", definitive=True) from exc
            if body["model"] not in available:
                raise NanoLabError("Модель отсутствует в каталоге Нейроныча.", definitive=True)
        result, provider_id = await self._json(
            "POST", path, body=body,
            headers={"Idempotency-Key": key, "X-Client-Request-Id": key},
        )
        return await asyncio.to_thread(self._decode_result, result, provider_id)

    @staticmethod
    def _decode_result(result: dict[str, Any], provider_id: str) -> NanoLabResult:
        try:
            rows = result["data"]
            if result.get("error") or not isinstance(rows, list) or len(rows) != 1:
                raise ValueError("unexpected image count")
            original = base64.b64decode(rows[0]["b64_json"], validate=True)
            with Image.open(io.BytesIO(original)) as image:
                extension = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}.get(image.format or "")
                image.verify()
            if not extension:
                raise ValueError("unsupported image format")
            return NanoLabResult(original, extension, provider_id)
        except (KeyError, TypeError, AttributeError, OSError, ValueError, binascii.Error, Image.DecompressionBombError) as exc:
            raise NanoLabError("Результат не удалось прочитать. Не создавайте новый запрос для восстановления.") from exc


neironych_nano_banana_admin_service = NeironychNanoBananaAdminService()
