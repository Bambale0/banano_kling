from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import os
import secrets
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlparse

from bot import database
from bot import db as db_backend
from bot.services import preset_manager as preset_module
from bot.services.generation_origin import generation_origin_from_context
from bot.services.wan3_billing import settlement_amounts
from bot.services.wan3_models import wan3_model_spec, wan3_service_for_model
from bot.services.wan3_prime_media import (
    WAN3_MODEL_KEY,
    MediaProbe,
    Wan3PrimeRecipe,
    Wan3PrimeValidationError,
    validate_wan3_recipe,
)
from bot.services.wan3_prime_storage import wan3_prime_probe, wan3_prime_storage

logger = logging.getLogger(__name__)

TERMINAL_SUCCESS = {"success", "completed", "succeeded", "finished"}
TERMINAL_FAILURE = {"fail", "failed", "error"}
PENDING_STATES = {"waiting", "pending", "queuing", "queued", "generating", "processing", "unknown"}


class Wan3PrimeLifecycleError(RuntimeError):
    def __init__(self, message: str, *, status: int = 400, code: str = "wan3_error"):
        super().__init__(message)
        self.status = status
        self.code = code


class ProviderTransport(Protocol):
    async def create_task(self, recipe: Wan3PrimeRecipe, *, callback_url: str | None) -> dict[str, Any]:
        ...

    async def get_task_status(self, provider_task_id: str) -> dict[str, Any] | None:
        ...

    async def close(self) -> None:
        ...


class ResultDownloader(Protocol):
    async def download(self, url: str, *, task_id: str) -> str:
        ...


@dataclass(frozen=True)
class Wan3PrimeActor:
    user_id: int
    telegram_id: int
    is_admin: bool = False
    miniapp_context: dict[str, Any] | None = None
    operation_context: dict[str, Any] | None = None


@dataclass(frozen=True)
class Wan3PrimeQuote:
    quote_hash: str
    recipe_fingerprint: str
    rate_per_second: float
    rate_revision: str
    input_video_seconds: float
    requested_output_seconds: int | None
    reserved_output_seconds: float
    billable_seconds_reserved: float
    reserve_credits: float
    admin_free: bool
    price_configured: bool
    safe_request: dict[str, Any]
    happywan_input_rate: str | None = None
    happywan_output_rate: str | None = None

    def as_response(self) -> dict[str, Any]:
        return {
            "model": self.safe_request.get("model", WAN3_MODEL_KEY),
            "provider_model": wan3_model_spec(self.safe_request.get("model")).provider_model,
            "version": 2,
            "billing_mode": "auto_reserve" if self.requested_output_seconds is None else "input_plus_selected_output",
            "quotehash": self.quote_hash,
            "quote_hash": self.quote_hash,
            "recipe_fingerprint": self.recipe_fingerprint,
            "rate_per_second": self.rate_per_second,
            "rate_revision": self.rate_revision,
            "input_video_seconds": self.input_video_seconds,
            "requested_output_seconds": self.requested_output_seconds,
            "reserved_output_seconds": self.reserved_output_seconds,
            "billable_seconds_reserved": self.billable_seconds_reserved,
            "reserve_amount": self.reserve_credits,
            "reserve_credits": self.reserve_credits,
            "admin_free": self.admin_free,
            "price_configured": self.price_configured,
            **({"happywan_input_rate": self.happywan_input_rate,
                "happywan_output_rate": self.happywan_output_rate}
               if self.happywan_input_rate is not None else {}),
        }


class LazyWan3PrimeTransport:
    def __init__(self) -> None:
        self._service = None
        self._standard_service = None

    def _get_service(self):
        if self._service is None:
            from bot.services.wan3_prime_service import wan3_prime_service

            self._service = wan3_prime_service
        return self._service

    async def create_task(
        self, recipe: Wan3PrimeRecipe, *, callback_url: str | None, persist_input=None, local_task_id=None,
    ) -> dict[str, Any]:
        from bot.services.happywan_preview import is_happywan_model

        if is_happywan_model(recipe.model):
            from bot.services.happywan_transport import submit_happywan

            if not recipe.prepared_input:
                raise Wan3PrimeValidationError("Provider input was not validated")
            return await submit_happywan(
                recipe.provider_model, recipe.prepared_input, callback_url=callback_url, persist_input=persist_input,
                local_task_id=local_task_id,
            )
        if recipe.model == WAN3_MODEL_KEY:
            service = self._get_service()
        else:
            if self._standard_service is None:
                self._standard_service = wan3_service_for_model(recipe.model)
            service = self._standard_service
        if not recipe.prepared_input:
            raise Wan3PrimeValidationError("Provider input was not validated before reservation")
        return await service.submit_prepared(recipe.prepared_input, callback_url=callback_url)

    async def get_task_status(self, provider_task_id: str) -> dict[str, Any] | None:
        from bot.services import happywan_neironych as native
        if native.is_native_id(provider_task_id):
            return await native.get_task_status(provider_task_id)
        from bot.services.kie_market_service import kie_market_service

        return await kie_market_service.get_task_status(provider_task_id)

    async def close(self) -> None:
        for service in (self._service, self._standard_service):
            if service is not None and hasattr(service, "close"):
                await service.close()


class LocalResultDownloader:
    def __init__(self, root: str | os.PathLike[str] = "static/uploads/wan3_prime/results") -> None:
        self.root = Path(root)

    async def download(self, url: str, *, task_id: str) -> str:
        from bot.services.wan3_prime_storage import fetch_public_asset
        extension = Path(urlparse(url).path).suffix.lower()
        if extension not in {'.mp4', '.mov', '.webm'}:
            extension = '.mp4'
        destination = self.root / (task_id + extension)
        await fetch_public_asset(url, destination=destination,
            max_bytes=int(os.getenv('WAN3_RESULT_MAX_BYTES', str(250 * 1024 * 1024))),
            timeout_seconds=int(os.getenv('WAN3_RESULT_DOWNLOAD_TIMEOUT_SECONDS', '180')))
        return str(destination)


def _database_path() -> str:
    return str(getattr(database, "DATABASE_PATH", None) or os.getenv("DATABASE_PATH") or "bot.db")


def _is_postgres() -> bool:
    return bool(getattr(db_backend, "is_postgres", lambda: False)())


def _param() -> str:
    return "%s" if _is_postgres() else "?"


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _round_half_credit(value: float) -> float:
    rounded = round(float(value) * 2) / 2
    return int(rounded) if rounded == int(rounded) else rounded


def _extract_provider_task_id(result: dict[str, Any]) -> str | None:
    for key in ("task_id", "taskId", "id"):
        value = result.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    data = result.get("data")
    if isinstance(data, dict):
        return _extract_provider_task_id(data)
    return None


def _extract_result_urls(task_data: dict[str, Any]) -> list[str]:
    response = task_data.get("response")
    if isinstance(response, dict):
        urls = response.get("resultUrls")
        if isinstance(urls, list):
            return [url for url in urls if isinstance(url, str) and url.strip()]
    result_json = task_data.get("resultJson")
    if isinstance(result_json, str) and result_json:
        try:
            parsed = json.loads(result_json)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict) and isinstance(parsed.get("resultUrls"), list):
            return [url for url in parsed["resultUrls"] if isinstance(url, str) and url.strip()]
    urls = task_data.get("resultUrls")
    if isinstance(urls, list):
        return [url for url in urls if isinstance(url, str) and url.strip()]
    return []


def _managed_public_url(local_path: str) -> str:
    path = Path(local_path)
    try:
        rel = path.resolve().relative_to(Path("static/uploads").resolve())
    except ValueError:
        return ""
    try:
        from bot.config import config

        base = str(getattr(config, "static_base_url", "") or "").rstrip("/")
    except (ImportError, AttributeError, ValueError):
        base = ""
    if not base:
        return f"/uploads/{rel.as_posix()}"
    return f"{base}/uploads/{rel.as_posix()}"


def _public_callback_base(miniapp_root: str = "") -> str | None:
    try:
        from bot.config import config

        configured_host = getattr(config, "WEBHOOK_HOST", "")
    except (ImportError, AttributeError, ValueError):
        configured_host = ""
    for value in (
        os.getenv("WAN3_CALLBACK_BASE_URL"),
        configured_host,
        os.getenv("WEBHOOK_HOST"),
    ):
        base = str(value or "").rstrip("/")
        if base.startswith(("http://", "https://")):
            return f"{base}{miniapp_root.rstrip('/')}/api/wan3/callback"
    return None


class Wan3PrimeLifecycle:
    def __init__(
        self,
        *,
        transport: ProviderTransport | None = None,
        probe: MediaProbe | None = None,
        downloader: ResultDownloader | None = None,
        preset_manager: Any | None = None,
        miniapp_root: str = "/mini-app",
    ) -> None:
        self.transport = transport or LazyWan3PrimeTransport()
        self.probe = probe or wan3_prime_probe
        self.downloader = downloader
        self.preset_manager = preset_manager or preset_module.preset_manager
        self.miniapp_root = miniapp_root
        self.telegram_bot = None
        self._runner = None
        self._native_recovery_runner = None

    async def init_schema(self) -> None:
        from bot.services.wan3_prime_schema import execute_wan_ddl

        await wan3_prime_storage.init_schema()
        async with db_backend.connect(_database_path()) as db:
            await execute_wan_ddl(db,
                """
                CREATE TABLE IF NOT EXISTS wan3_prime_intents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    internal_task_id TEXT UNIQUE NOT NULL,
                    user_id BIGINT NOT NULL,
                    telegram_id BIGINT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    recipe_fingerprint TEXT NOT NULL,
                    quote_hash TEXT NOT NULL,
                    quote_json TEXT NOT NULL,
                    request_summary TEXT NOT NULL,
                    raw_recipe TEXT NOT NULL,
                    callback_nonce TEXT UNIQUE NOT NULL,
                    provider_task_id TEXT,
                    provider_model TEXT NOT NULL,
                    status TEXT NOT NULL,
                    provider_state TEXT,
                    reserve_credits REAL NOT NULL DEFAULT 0,
                    charged_credits REAL NOT NULL DEFAULT 0,
                    refunded_credits REAL NOT NULL DEFAULT 0,
                    reserve_refunded INTEGER NOT NULL DEFAULT 0,
                    settled INTEGER NOT NULL DEFAULT 0,
                    result_url TEXT,
                    result_path TEXT,
                    result_seconds REAL,
                    delivery_status TEXT,
                    error_code TEXT,
                    error_message TEXT,
                    lease_until TIMESTAMP,
                    next_attempt_at TIMESTAMP,
                    last_checked_at TIMESTAMP,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, idempotency_key)
                )
                """
            )
            await execute_wan_ddl(db,
                "CREATE INDEX IF NOT EXISTS idx_wan3_prime_provider ON wan3_prime_intents(provider_task_id)"
            )
            await execute_wan_ddl(db,
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_wan3_prime_provider_task_id ON wan3_prime_intents(provider_task_id) WHERE provider_task_id IS NOT NULL"
            )
            await execute_wan_ddl(db,
                "CREATE INDEX IF NOT EXISTS idx_wan3_prime_status ON wan3_prime_intents(status, updated_at)"
            )
            await db.commit()
        from bot.services.wan3_prime_recovery import init_recovery_schema

        await init_recovery_schema()
        from bot.services.wan3_prime_trends import init_trend_schema
        await init_trend_schema()
        from bot.services.wan3_prime_result_repair import init_result_repair_schema
        await init_result_repair_schema()

        from bot.services.happywan_neironych import (
            init_schema as init_happywan_native_schema,
        )

        await init_happywan_native_schema()

    async def startup(self) -> None:
        await self.init_schema()
        async with db_backend.connect(_database_path()) as db:
            await db.execute(
                "UPDATE wan3_prime_intents SET status = 'unknown', provider_state = 'unknown', updated_at = CURRENT_TIMESTAMP WHERE status = 'submitting' AND (lease_until IS NULL OR lease_until < CURRENT_TIMESTAMP)"
            )
            await db.execute(
                "UPDATE generation_tasks SET status = 'processing', updated_at = CURRENT_TIMESTAMP WHERE task_id IN (SELECT internal_task_id FROM wan3_prime_intents WHERE status = 'unknown')"
            )
            await db.commit()

    async def start_worker(self) -> None:
        if self._runner is None or self._runner.done():
            self._runner = asyncio.create_task(self._recovery_loop(), name='wan3-prime-recovery')

        if type(self.transport) is LazyWan3PrimeTransport and (
            self._native_recovery_runner is None or self._native_recovery_runner.done()
        ):
            self._native_recovery_runner = asyncio.create_task(
                self._native_recovery_loop(), name="happywan-native-recovery",
            )

    async def _native_recovery_loop(self) -> None:
        from bot.services import happywan_neironych as native

        schema_ready = False
        while True:
            try:
                if not schema_ready:
                    await native.init_schema()
                    schema_ready = True
                await self._recover_native_happywan(limit=50)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - retry independently of result delivery
                logger.error("HappyWan submission recovery iteration failed: error_type=%s", type(exc).__name__)
            await asyncio.sleep(12)

    async def _recovery_loop(self) -> None:
        await asyncio.sleep(1)
        while True:
            try:
                await self.reconcile_once()
                await wan3_prime_storage.cleanup_expired(limit=50)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - isolate transport/storage failures with durable outcome state
                logger.error('Wan3 recovery iteration failed: error_type=%s', type(exc).__name__)
            await asyncio.sleep(12)

    async def cleanup(self) -> None:
        runners = [runner for runner in (self._runner, self._native_recovery_runner) if runner is not None]
        for runner in runners:
            runner.cancel()
        for runner in runners:
            with contextlib.suppress(asyncio.CancelledError):
                await runner
        self._runner = self._native_recovery_runner = None
        if hasattr(self.transport, "close"):
            await self.transport.close()

    def _rate_snapshot(self, recipe: Wan3PrimeRecipe, actor: Wan3PrimeActor, *, tariff: str = "standard") -> tuple[float, str, bool]:
        costs = self.preset_manager.get_video_quality_costs(recipe.model)
        if not isinstance(costs, dict):
            costs = {}
        key = recipe.resolution.lower()
        raw = {str(k).strip().lower(): v for k, v in costs.items()}.get(key)
        revision = None
        if tariff == 'creator' and not actor.is_admin:
            from bot.creator_tariff import video_rate_snapshot

            snapshot = video_rate_snapshot(recipe.model, key, costs, tariff=tariff)
            raw, revision = snapshot['rate'], snapshot['revision']
        configured = raw is not None
        try:
            if isinstance(raw, bool):
                raise TypeError("Boolean is not a generation rate")
            rate = float(raw)
        except (TypeError, ValueError):
            rate = 0.0
        if actor.is_admin and not configured:
            return 0.0, "missing-admin-free", False
        if not math.isfinite(rate) or rate <= 0:
            raise Wan3PrimeLifecycleError("Wan 3.0 rate is not configured", status=503, code="missing_rate")
        return rate, revision or f"{recipe.model}:{key}:{rate}", True

    def _quote_from_recipe(self, actor: Wan3PrimeActor, recipe: Wan3PrimeRecipe, *, tariff: str = "standard") -> Wan3PrimeQuote:
        from bot.services.happywan_preview import (
            is_happywan_model,
            require_happywan_access,
        )

        if is_happywan_model(recipe.model):
            price_config = self.preset_manager.get_price_config()
            require_happywan_access(recipe.model, actor.is_admin, price_config)
            from bot.services.happywan_settings import quote_from_config

            try:
                nominal = quote_from_config(
                    price_config, key=recipe.model,
                    resolution=recipe.resolution, duration=recipe.duration,
                    video_durations=[item.duration_seconds for item in recipe.media.get("reference_video_urls", [])],
                    tariff=tariff,
                )
                rate, revision, configured = float(nominal.output_rate), nominal.revision, True
            except (TypeError, ValueError) as exc:
                if not actor.is_admin:
                    raise Wan3PrimeLifecycleError("HappyWan rate is not configured", status=503, code="missing_rate") from exc
                nominal = None
                rate, revision, configured = 0.0, "happywan-admin-preview", False
            reserve = 0.0 if actor.is_admin else float(nominal.reserve)
            output = 45 if recipe.duration == -1 else recipe.duration
            fingerprint = recipe.fingerprint()
            quote_hash = uuid.uuid5(uuid.NAMESPACE_URL, _json_dumps({
                "fingerprint": fingerprint, "input": recipe.prepared_input,
                "revision": revision, "admin_preview": actor.is_admin, "reserve": reserve,
            })).hex
            return Wan3PrimeQuote(
                quote_hash=quote_hash, recipe_fingerprint=fingerprint,
                rate_per_second=rate, rate_revision=revision,
                input_video_seconds=recipe.input_video_seconds,
                requested_output_seconds=None if recipe.duration == -1 else recipe.duration,
                reserved_output_seconds=float(output),
                billable_seconds_reserved=recipe.input_video_seconds + output,
                reserve_credits=reserve, admin_free=actor.is_admin, price_configured=configured,
                safe_request=recipe.safe_summary(),
                happywan_input_rate=str(nominal.input_rate) if nominal else None,
                happywan_output_rate=str(nominal.output_rate) if nominal else None,
            )
        rate, revision, configured = self._rate_snapshot(recipe, actor, tariff=tariff)
        requested = None if recipe.duration == -1 else recipe.duration
        if recipe.duration == -1:
            billable = 30.0
            reserved_output = max(0.0, 30.0 - float(recipe.input_video_seconds))
        else:
            reserved_output = float(recipe.duration)
            billable = float(recipe.input_video_seconds + recipe.duration)
        reserve = 0.0 if actor.is_admin else _round_half_credit(rate * billable)
        if not actor.is_admin and reserve <= 0:
            raise Wan3PrimeLifecycleError("Wan 3.0 reserve rounded to zero", status=503, code="missing_rate")
        fingerprint = recipe.fingerprint()
        quote_payload = {
            "billing_version": 2,
            "billing_mode": "auto_reserve" if requested is None else "input_plus_selected_output",
            # The editor template and exact final prompt are part of the user's quote.
            "prepared_input": recipe.prepared_input,
            "fingerprint": fingerprint,
            "rate": rate,
            "revision": revision,
            "billable": billable,
            "reserve": reserve,
            "admin": actor.is_admin,
        }
        quote_hash = uuid.uuid5(uuid.NAMESPACE_URL, _json_dumps(quote_payload)).hex
        return Wan3PrimeQuote(
            quote_hash=quote_hash,
            recipe_fingerprint=fingerprint,
            rate_per_second=rate,
            rate_revision=revision,
            input_video_seconds=recipe.input_video_seconds,
            requested_output_seconds=requested,
            reserved_output_seconds=reserved_output,
            billable_seconds_reserved=billable,
            reserve_credits=reserve,
            admin_free=actor.is_admin,
            price_configured=configured,
            safe_request=recipe.safe_summary(),
        )

    async def _validated_recipe(self, actor: Wan3PrimeActor, body: dict[str, Any]) -> Wan3PrimeRecipe:
        from bot.services.happywan_preview import (
            is_happywan_model,
            require_happywan_access,
            validate_preview_recipe,
        )
        from bot.services.wan3_prime_repeat import client_recipe, compile_repeat

        request = client_recipe(body)

        if is_happywan_model(request.get("model")):
            price_config = self.preset_manager.get_price_config()
            require_happywan_access(request["model"], actor.is_admin, price_config)
            try:
                context = {}
                probe = self.probe.for_actor(actor) if hasattr(self.probe, "for_actor") else self.probe
                effective = request
                if request.get("source_feed_gen_id") is not None or request.get("trend_id") is not None:
                    if "repeat_user_values" in request:
                        from bot.repeat_personalization import personalization_allowed

                        # Curated HappyWan trends use the same permission gate, with
                        # catalog and slot ownership validated by compile_repeat.
                        if not personalization_allowed(actor.telegram_id):
                            raise Wan3PrimeValidationError("Варианты доступны только для разрешённых публикаций", status=403)
                    effective, probe, context, request = await compile_repeat(actor, request, self.probe)
                recipe = await validate_preview_recipe(effective, probe=probe, price_config=price_config)
                return replace(recipe, client_request=request, repeat_context=context)
            except Wan3PrimeValidationError:
                raise
            except ValueError as exc:
                raise Wan3PrimeValidationError(str(exc)) from exc
        if "repeat_user_values" in request:
            from bot.repeat_personalization import personalization_allowed
            if not personalization_allowed(actor.telegram_id):
                raise Wan3PrimeValidationError(
                    "Изменение деталей сейчас недоступно. Попробуйте позже.", status=403,
                )
            if not request.get("source_feed_gen_id") or request.get("trend_id"):
                raise Wan3PrimeValidationError("Укажите опубликованную работу для персонализации")
        context = {}
        probe = self.probe.for_actor(actor) if hasattr(self.probe, "for_actor") else self.probe
        effective = request
        if request.get("source_feed_gen_id") is not None or request.get("trend_id") is not None:
            effective, probe, context, request = await compile_repeat(actor, request, self.probe)
        recipe = await validate_wan3_recipe(effective, probe)
        try:
            prepared = await wan3_service_for_model(recipe.model).prepare_request(**recipe.raw_provider_args())
        except ValueError as exc:
            raise Wan3PrimeValidationError(str(exc)) from exc
        return replace(recipe, prepared_input=prepared, client_request=request, repeat_context=context)

    async def _quote_for_actor(self, actor: Wan3PrimeActor, recipe: Wan3PrimeRecipe, *, db=None) -> Wan3PrimeQuote:
        from bot.creator_tariff import get_actor_tariff

        tariff = 'admin' if actor.is_admin else await get_actor_tariff(actor.telegram_id, db=db)
        return self._quote_from_recipe(actor, recipe, tariff=tariff)

    async def quote(self, actor: Wan3PrimeActor, body: dict[str, Any]) -> Wan3PrimeQuote:
        recipe = await self._validated_recipe(actor, body)
        return await self._quote_for_actor(actor, recipe)

    async def _recipe_and_quote(
        self, actor: Wan3PrimeActor, body: dict[str, Any], quote: Wan3PrimeQuote | dict[str, Any] | None
    ) -> tuple[Wan3PrimeRecipe, Wan3PrimeQuote]:
        if quote is None:
            raise Wan3PrimeLifecycleError("quote_hash is required", status=409, code="missing_quote")
        recipe = await self._validated_recipe(actor, body)
        server_quote = await self._quote_for_actor(actor, recipe)
        supplied_hash = quote.quote_hash if isinstance(quote, Wan3PrimeQuote) else str(quote.get("quote_hash") or quote.get("quotehash") or "")
        if not supplied_hash:
            raise Wan3PrimeLifecycleError("quote_hash is required", status=409, code="missing_quote")
        if supplied_hash != server_quote.quote_hash:
            raise Wan3PrimeLifecycleError("Quote is stale", status=409, code="stale_quote")
        if recipe.fingerprint() != server_quote.recipe_fingerprint:
            raise Wan3PrimeLifecycleError("Quote fingerprint mismatch", status=409, code="stale_quote")
        return recipe, server_quote

    def _callback_url(self, internal_task_id: str, nonce: str) -> str | None:
        from bot.services.wan3_prime_callback_auth import (
            nonce_callbacks_enabled,
            signed_callbacks_enabled,
        )

        base = _public_callback_base(self.miniapp_root)
        if not base:
            return None
        if signed_callbacks_enabled():
            return f"{base}?intent={internal_task_id}"
        if nonce_callbacks_enabled():
            return f"{base}?intent={internal_task_id}&nonce={nonce}"
        # No unauthenticated or secret-in-access-log callbacks. The durable
        # reconciler polls normally until secure callback settings are supplied.
        return None

    async def launch(
        self,
        actor: Wan3PrimeActor,
        body: dict[str, Any],
        quote: Wan3PrimeQuote | dict[str, Any] | None,
        idempotency_key: str,
    ) -> dict[str, Any]:
        await self.init_schema()
        key = str(idempotency_key or "").strip()
        if not key or len(key) > 200:
            raise Wan3PrimeLifecycleError("idempotency_key is required", status=400, code="missing_idempotency_key")
        async with db_backend.connect(_database_path()) as db:
            db.row_factory = db_backend.Row
            cursor = await db.execute(
                "SELECT * FROM wan3_prime_intents WHERE user_id = ? AND idempotency_key = ?",
                (actor.user_id, key),
            )
            existing_before_quote = await cursor.fetchone()
        if existing_before_quote:
            from bot.services.wan3_prime_repeat import client_recipe

            requested_model = wan3_model_spec(body.get("model") or body.get("v_model")).provider_model
            if existing_before_quote["provider_model"] != requested_model:
                raise Wan3PrimeLifecycleError("Same key used for another Wan model", status=409, code="idempotency_conflict")
            persisted = json.loads(existing_before_quote["request_summary"])
            original = persisted.get("client_request")
            if original is not None:
                same_request = _json_dumps(original) == _json_dumps(client_recipe(body))
            else:
                checked = await validate_wan3_recipe(body, self.probe.for_actor(actor) if hasattr(self.probe, "for_actor") else self.probe)
                same_request = existing_before_quote["recipe_fingerprint"] == checked.fingerprint()
            if not same_request:
                raise Wan3PrimeLifecycleError("Same idempotency key used for a different request", status=409, code="idempotency_conflict")
            return self._status_from_row(existing_before_quote)

        recipe, server_quote = await self._recipe_and_quote(actor, body, quote)
        internal_task_id = f"wan3_{uuid.uuid4().hex}"
        nonce = secrets.token_urlsafe(24)
        submission_lease_until = (datetime.now(UTC) + timedelta(minutes=10)).replace(tzinfo=None).isoformat(sep=" ")

        async with db_backend.connect(_database_path()) as db:
            from bot.services.wan3_prime_storage_policy import lock_storage

            db.row_factory = db_backend.Row
            await lock_storage(db)
            from bot.services.wan3_prime_repeat import verify_repeat_in_transaction

            await verify_repeat_in_transaction(db, recipe.repeat_context)
            # Serialize expiry with task persistence: no file may disappear
            # between the validated quote and the committed generation recipe.
            for inputs in recipe.media.values():
                for info in inputs:
                    if info.local_repeat_image:
                        from bot.services.happywan_repeat_choices import (
                            private_choice_path,
                        )
                        from bot.services.media_input_utils import (
                            resolve_local_upload_path,
                        )
                        from bot.services.wan3_prime_storage import _sha256_file

                        local = private_choice_path(info.url or "") or resolve_local_upload_path(info.url or "")
                        if (info.kind != "image" or not local or not info.path
                                or Path(local).resolve() != Path(info.path).resolve()
                                or await asyncio.to_thread(_sha256_file, Path(local)) != info.sha256):
                            raise Wan3PrimeValidationError("Изображение варианта изменилось или удалено. Откройте повтор заново", status=409)
                        continue
                    if info.sha256:
                        present = await (await db.execute(
                            "SELECT local_path FROM wan3_prime_media WHERE public_url = ? AND sha256 = ?",
                            (info.url, info.sha256),
                        )).fetchone()
                        if not present or not Path(present["local_path"]).is_file():
                            raise Wan3PrimeValidationError("Media expired before launch; upload it again", status=409)
            # Membership changes lock this same user row. Reprice after media
            # validation and before the single reservation/debit transaction.
            current_quote = await self._quote_for_actor(actor, recipe, db=db)
            if current_quote.quote_hash != server_quote.quote_hash:
                raise Wan3PrimeLifecycleError("Quote is stale", status=409, code="stale_quote")
            insert_prefix = "INSERT INTO" if _is_postgres() else "INSERT OR IGNORE INTO"
            insert_sql = f"""
                {insert_prefix} wan3_prime_intents (
                    internal_task_id, user_id, telegram_id, idempotency_key,
                    recipe_fingerprint, quote_hash, quote_json, request_summary,
                    raw_recipe, callback_nonce, provider_model, status, reserve_credits, lease_until
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'submitting', ?, ?)
            """
            if _is_postgres():
                insert_sql += " ON CONFLICT (user_id, idempotency_key) DO NOTHING"
            inserted = await db.execute(
                insert_sql,
                (
                    internal_task_id,
                    actor.user_id,
                    actor.telegram_id,
                    key,
                    server_quote.recipe_fingerprint,
                    server_quote.quote_hash,
                    _json_dumps(server_quote.as_response()),
                    _json_dumps(server_quote.safe_request),
                    _json_dumps(recipe.client_request if recipe.repeat_context else (
                        recipe.raw_provider_args() if recipe.model == WAN3_MODEL_KEY
                        else dict(recipe.raw_provider_args(), model=recipe.model)
                    )),
                    nonce,
                    recipe.provider_model,
                    server_quote.reserve_credits,
                    submission_lease_until,
                ),
            )
            if inserted.rowcount != 1:
                cursor = await db.execute(
                    "SELECT * FROM wan3_prime_intents WHERE user_id = ? AND idempotency_key = ?",
                    (actor.user_id, key),
                )
                existing = await cursor.fetchone()
                if existing and existing["recipe_fingerprint"] == server_quote.recipe_fingerprint:
                    await db.commit()
                    return self._status_from_row(existing)
                await db.rollback()
                raise Wan3PrimeLifecycleError("Same idempotency key used for a different request", status=409, code="idempotency_conflict")

            from bot.services.wan3_prime_result_retention import assert_result_capacity

            await assert_result_capacity(db)
            if not actor.is_admin and server_quote.reserve_credits > 0:
                updated = await db.execute(
                    "UPDATE users SET credits = credits - ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND credits >= ?",
                    (server_quote.reserve_credits, actor.user_id, server_quote.reserve_credits),
                )
                if updated.rowcount != 1:
                    await db.rollback()
                    raise Wan3PrimeLifecycleError("Insufficient credits", status=402, code="insufficient_credits")

            from bot.partner_policy import generation_partner_snapshot

            task_metadata = generation_partner_snapshot({
                **recipe.raw_provider_args(),
                "v_model": recipe.model,
                "provider": "kie", "provider_model": recipe.provider_model,
                "wan3_prime": True, "quote": server_quote.as_response(),
                "delivery_status": "pending", "stable_task_id": internal_task_id,
            }, accepted=False, invite_eligible=not actor.is_admin)
            task_metadata.update(generation_origin_from_context(actor.miniapp_context))
            if recipe.repeat_context:
                task_metadata.update(private_recipe=True, prompt_hidden=True, prompt_actions_allowed=False)
                if recipe.repeat_context.get("trend_id"):
                    task_metadata.update(trend_id=recipe.repeat_context["trend_id"], action_type="trend")
                else:
                    task_metadata.update(
                        source_feed_gen_id=recipe.repeat_context.get("canonical_recipe_id") or recipe.repeat_context["source_id"],
                        action_type="repeat",
                    )
                    if recipe.repeat_context.get("canonical_fixed_video_slots"):
                        task_metadata["canonical_fixed_video_slots"] = True
            if actor.operation_context:
                if not actor.is_admin:
                    raise Wan3PrimeLifecycleError("Trusted operator context required", status=403)
                task_metadata["admin_replay"] = dict(actor.operation_context)
                task_metadata["action_type"] = "admin_replay"
            await db.execute(
                """
                INSERT INTO generation_tasks
                    (user_id, telegram_id, task_id, type, preset_id, model, duration,
                     aspect_ratio, prompt, cost, request_data, status)
                VALUES (?, ?, ?, 'video', ?, ?, ?, ?, ?, ?, ?, 'processing')
                """,
                (
                    actor.user_id,
                    actor.telegram_id,
                    internal_task_id,
                    recipe.model,
                    recipe.model,
                    None if recipe.duration == -1 else recipe.duration,
                    recipe.aspect_ratio,
                    recipe.prompt,
                    server_quote.reserve_credits,
                    _json_dumps(task_metadata),
                ),
            )
            if recipe.repeat_context:
                if recipe.repeat_context.get("trend_id"):
                    await db.execute("UPDATE generation_tasks SET action_type = 'trend' WHERE task_id = ?", (internal_task_id,))
                    await db.execute("INSERT INTO trend_generation_runs (task_id, trend_id, user_id) VALUES (?, ?, ?) ON CONFLICT (task_id) DO NOTHING",
                                     (internal_task_id, recipe.repeat_context["trend_id"], actor.user_id))
                else:
                    await db.execute("UPDATE generation_tasks SET source_feed_gen_id = ?, parent_generation_id = ?, "
                                     "action_type = 'repeat' WHERE task_id = ?",
                                     (recipe.repeat_context.get("canonical_recipe_id") or recipe.repeat_context["source_id"], recipe.repeat_context["source_id"], internal_task_id))
            if actor.operation_context:
                await db.execute("UPDATE generation_tasks SET parent_generation_id = ?, action_type = 'admin_replay' WHERE task_id = ?",
                                 (actor.operation_context["source_operation_id"], internal_task_id))
            await db.commit()

        callback_url = self._callback_url(internal_task_id, nonce)
        logger.info('Wan3 submit: task_id=%s model=%s scenario=%s reserve=%s', internal_task_id, recipe.model, recipe.scenario, server_quote.reserve_credits)
        async def persist_input(wire: dict[str, Any]):
            summary = {**server_quote.safe_request, "prepared_input": wire}
            async with db_backend.connect(_database_path()) as db:
                updated = await db.execute(
                    "UPDATE wan3_prime_intents SET request_summary = ? "
                    "WHERE internal_task_id = ? AND status = 'submitting' AND lease_until > CURRENT_TIMESTAMP",
                    (_json_dumps(summary), internal_task_id),
                )
                if updated.rowcount != 1:
                    raise RuntimeError("Submission lease expired before the provider request")
                await db.commit()
            return ("wan", submission_lease_until)

        try:
            if type(self.transport) is LazyWan3PrimeTransport:
                result = await self.transport.create_task(recipe, callback_url=callback_url, persist_input=persist_input,
                                                          local_task_id=internal_task_id)
            else:
                result = await self.transport.create_task(recipe, callback_url=callback_url)
        except asyncio.CancelledError:
            await asyncio.shield(self._mark_unknown(internal_task_id, 'submission_interrupted', 'Submission interrupted'))
            raise
        except TimeoutError:
            await self._mark_unknown(internal_task_id, "network_error", "Provider createTask timed out")
            return await self.status(actor, internal_task_id)
        except Exception as exc:  # noqa: BLE001 - isolate transport/storage failures with durable outcome state
            await self._mark_unknown(internal_task_id, "network_error", type(exc).__name__)
            return await self.status(actor, internal_task_id)

        classification, provider_task_id, error_message = self._classify_create_result(result)
        if classification == "accepted" and provider_task_id:
            try:
                await self._bind_provider_id(internal_task_id, provider_task_id)
            except Exception as exc:  # noqa: BLE001 - isolate transport/storage failures with durable outcome state
                logger.error('Wan3 acceptance persistence pending: task_id=%s provider_task_id=%s error_type=%s', internal_task_id, provider_task_id, type(exc).__name__)
                with contextlib.suppress(Exception):
                    await self._mark_unknown(internal_task_id, 'acceptance_persistence_pending', 'Accepted task needs reconciliation')
                return {'ok': True, 'task_id': internal_task_id, 'internal_task_id': internal_task_id,
                        'provider_task_id': provider_task_id, 'status': 'unknown', 'reserve_amount': server_quote.reserve_credits}
            logger.info('Wan3 accepted: task_id=%s provider_task_id=%s', internal_task_id, provider_task_id)
        elif classification == "api_error":
            await self._terminal_failure(internal_task_id, "api_error", error_message or "Provider rejected request")
        else:
            await self._mark_unknown(internal_task_id, classification, error_message or "Provider acceptance unknown")
            if recipe.provider_model == "happywan/video" and type(self.transport) is LazyWan3PrimeTransport:
                from bot.services import happywan_neironych as native
                if await native.find_operation(internal_task_id):
                    await self._mark_checked(internal_task_id, retry_seconds=12)
        return await self.status(actor, internal_task_id)

    def _classify_create_result(self, result: Any) -> tuple[str, str | None, str | None]:
        if not isinstance(result, dict):
            return "invalid_response_type", None, None
        error = str(result.get("error") or "").strip().lower()
        if error in {"network_error", "invalid_json", "invalid_response_type", "invalid_data_structure", "no_task_id"}:
            return error, None, str(result.get("message") or result.get("msg") or result.get("error") or "")
        code = result.get("code")
        provider_task_id = _extract_provider_task_id(result)
        if provider_task_id:
            return "accepted", provider_task_id, None
        if code == 200:
            return "no_task_id", None, str(result.get("message") or result.get("msg") or "")
        raw = result.get("raw") if isinstance(result.get("raw"), dict) else {}
        codes = (code, result.get("status_code"), raw.get("code"))
        if any(isinstance(value, (int, str)) and str(value).isdigit() and 500 <= int(value) <= 599 for value in codes):
            # A gateway can fail after createTask was accepted. Keep the same
            # reservation/identity until canonical or operator reconciliation.
            return "upstream_submission_unknown", None, "Provider acknowledgement unavailable"
        if error == "api_error":
            return "api_error", None, str(result.get("message") or result.get("msg") or result.get("error") or "")
        if code not in (None, 200) and not result.get("success"):
            return "api_error", None, str(result.get("msg") or result.get("error") or code)
        if result.get("success") is False and (result.get("code") or result.get("error")):
            return "invalid_data_structure", None, str(result.get("error") or result.get("msg") or result.get("code"))
        return "no_task_id", None, None

    async def _mark_unknown(self, internal_task_id: str, code: str, message: str) -> None:
        async with db_backend.connect(_database_path()) as db:
            await db.execute(
                "UPDATE wan3_prime_intents SET status = 'unknown', provider_state = 'unknown', error_code = ?, error_message = ?, updated_at = CURRENT_TIMESTAMP WHERE internal_task_id = ? AND settled = 0 AND status IN ('submitting', 'submitted', 'unknown')",
                (code, message, internal_task_id),
            )
            await db.commit()

    async def _bind_provider_id(self, internal_task_id: str, provider_task_id: str) -> None:
        from bot.services import happywan_neironych as native
        native_receipt = await native.receipt_for(provider_task_id) if native.is_native_id(provider_task_id) else None
        if native.is_native_id(provider_task_id) and not native_receipt:
            raise RuntimeError("Native provider receipt not persisted")
        async with db_backend.connect(_database_path()) as db:
            db.row_factory = db_backend.Row
            cursor = await db.execute(
                "SELECT request_data FROM generation_tasks WHERE task_id = ?",
                (internal_task_id,),
            )
            task_row = await cursor.fetchone()
            try:
                request_data = json.loads(task_row["request_data"] or "{}") if task_row else {}
            except (TypeError, json.JSONDecodeError):
                request_data = {}
            if not isinstance(request_data, dict):
                request_data = {}
            from bot.partner_policy import generation_partner_snapshot

            request_data = generation_partner_snapshot(request_data, accepted=True, previous=request_data)
            request_data["provider_task_id"] = provider_task_id
            if native_receipt:
                request_data.update(provider="neironych", provider_model=native_receipt[1],
                                    provider_request_id=native_receipt[0])
            request_data["delivery_status"] = "pending"
            updated = await db.execute(
                "UPDATE wan3_prime_intents SET provider_task_id = ?, status = 'submitted', provider_state = 'waiting', lease_until = NULL, updated_at = CURRENT_TIMESTAMP WHERE internal_task_id = ? AND provider_task_id IS NULL AND settled = 0 AND status IN ('submitting', 'unknown', 'submitted')",
                (provider_task_id, internal_task_id),
            )
            if updated.rowcount != 1:
                await db.rollback()
                return
            await db.execute(
                "UPDATE generation_tasks SET request_data = ?, updated_at = CURRENT_TIMESTAMP WHERE task_id = ?",
                (_json_dumps(request_data), internal_task_id),
            )
            if request_data.get("trend_id"):
                await db.execute("UPDATE user_prompts SET uses_count = uses_count + 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                                 (request_data["trend_id"],))
            await db.commit()
        from bot.partner_policy import mark_generation_accepted

        await mark_generation_accepted(internal_task_id)

    async def handle_callback(self, payload: Any, *, internal_task_id: str | None = None, nonce: str | None = None, headers: Any = None) -> tuple[dict[str, Any] | None, int]:
        from bot.services.wan3_prime_callback_auth import (
            nonce_callbacks_enabled,
            verify_callback_headers,
        )

        if not isinstance(internal_task_id, str) or not internal_task_id.startswith("wan3_") or len(internal_task_id) > 100:
            return None, 403
        if not isinstance(payload, dict):
            return None, 400
        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        provider_task_id = data.get("taskId") or data.get("task_id")
        if not isinstance(provider_task_id, str) or not provider_task_id.strip() or len(provider_task_id) > 200:
            return None, 400
        provider_task_id = provider_task_id.strip()
        signed = verify_callback_headers(provider_task_id, headers)
        allowed_nonce = nonce_callbacks_enabled() and isinstance(nonce, str) and 20 <= len(nonce) <= 200
        if not signed and not allowed_nonce:
            return None, 403
        async with db_backend.connect(_database_path()) as db:
            db.row_factory = db_backend.Row
            row = await (await db.execute(
                "SELECT * FROM wan3_prime_intents WHERE internal_task_id = ?" + ("" if signed else " AND callback_nonce = ?"),
                (internal_task_id,) if signed else (internal_task_id, nonce),
            )).fetchone()
        if not row:
            return None, 200
        if data.get("model") and data["model"] != row["provider_model"]:
            return None, 200
        if row["settled"]:
            return await self.result(internal_task_id, public=True), 200
        if row["provider_task_id"] and row["provider_task_id"] != provider_task_id:
            return None, 200
        if not row["provider_task_id"]:
            from bot.services.wan3_prime_recovery import remember_candidate

            await remember_candidate(internal_task_id, provider_task_id)
            await self._mark_unknown(internal_task_id, "callback_unbound_provider", "Provider callback requires canonical lineage reconciliation")
            return None, 200
        # Persist one canonical reconciliation opportunity before acknowledging an
        # authenticated timeout callback. The original backoff/lease still applies,
        # but the worker must not age this notification out while it waits.
        # A unique marker lets an in-flight older poll preserve a newer callback.
        async with db_backend.connect(_database_path()) as db:
            await db.execute("UPDATE wan3_prime_intents SET provider_state = ? "
                "WHERE internal_task_id = ? AND provider_task_id = ? AND settled = 0 "
                "AND status = 'result_attention' AND error_code = 'provider_wait_timeout'",
                (f'callback_pending:{uuid.uuid4().hex}', internal_task_id, provider_task_id))
            await db.commit()
        # The worker owns canonical GET + terminal transitions. Its lease/backoff
        # also throttles callback replays; never poll once here and once there.
        await self.reconcile_once(provider_task_id=provider_task_id, respect_backoff=True)
        return await self.result(internal_task_id, public=True), 200

    async def reconcile_once(self, *, provider_task_id: str | None = None, limit: int = 50, respect_backoff: bool = False) -> int:
        await self.init_schema()
        from bot.services.wan3_prime_storage_policy import positive_setting

        # Only automatic polling ages out. Authenticated callbacks and explicit
        # operator reconciliation retain the canonical outcome path indefinitely.
        attention_window = positive_setting('WAN3_ATTENTION_POLL_WINDOW_SECONDS', 86400)
        pending_window = positive_setting('WAN3_PROVIDER_MAX_PENDING_SECONDS', 7200)
        attention_cutoff = (datetime.now(UTC) - timedelta(seconds=pending_window + attention_window)).replace(tzinfo=None).isoformat(sep=' ')
        if provider_task_id is None:
            from bot.services.wan3_prime_recovery import (
                recover_candidates,
                recover_expired_submissions,
            )

            await recover_expired_submissions()
            await recover_candidates(self, limit=limit)
        async with db_backend.connect(_database_path()) as db:
            db.row_factory = db_backend.Row
            if provider_task_id:
                cursor = await db.execute(
                    "SELECT * FROM wan3_prime_intents WHERE provider_task_id = ?",
                    (provider_task_id,),
                )
            else:
                cursor = await db.execute(
                    """
                    SELECT * FROM wan3_prime_intents
                    WHERE provider_task_id IS NOT NULL
                      AND (status IN ('submitted', 'unknown', 'settlement_pending')
                           OR (status = 'result_attention' AND error_code = 'provider_wait_timeout'
                               AND (created_at >= ? OR provider_state LIKE 'callback_pending:%')))
                      AND settled = 0
                      AND (next_attempt_at IS NULL OR next_attempt_at <= CURRENT_TIMESTAMP)
                      AND (lease_until IS NULL OR lease_until <= CURRENT_TIMESTAMP)
                    ORDER BY CASE WHEN status = 'result_attention' THEN 1 ELSE 0 END,
                             updated_at ASC, id ASC
                    LIMIT ?
                    """,
                    (attention_cutoff, limit,),
                )
            rows = await cursor.fetchall()
        processed = 0
        for row in rows:
            if not await self._claim_reconcile_lease(row["internal_task_id"], respect_backoff=respect_backoff):
                continue
            try:
                status = await self.transport.get_task_status(row["provider_task_id"])
            except Exception as exc:  # noqa: BLE001 - isolate transport/storage failures with durable outcome state
                logger.info('Wan3 poll failed: task_id=%s error_type=%s', row['internal_task_id'], type(exc).__name__)
                await self._defer_provider(row)
                continue
            if not isinstance(status, dict):
                await self._defer_provider(row)
                continue
            if status.get("taskId") != row["provider_task_id"] or (status.get('model') and status.get('model') != row["provider_model"]):
                await self._defer_provider(row)
                continue
            state = str(status.get("state") or status.get("status") or "").lower()
            if state in TERMINAL_SUCCESS:
                if await self._settle_success(row, status):
                    processed += 1
                else:
                    await self._mark_checked(row['internal_task_id'], retry_seconds=60)
            elif state in TERMINAL_FAILURE:
                await self._terminal_failure(
                    row["internal_task_id"],
                    str(status.get("failCode") or "provider_failed"),
                    str(status.get("failMsg") or "Provider generation failed"),
                )
                processed += 1
            else:
                await self._defer_provider(row, state=state)
        if self.telegram_bot is not None:
            await self.deliver_ready_once(self.telegram_bot, limit=limit)
        return processed

    async def _recover_native_happywan(self, *, limit):
        from bot.services import happywan_neironych as native
        async with db_backend.connect(_database_path()) as db:
            rows = await (await db.execute("""SELECT i.internal_task_id,n.operation_id
                FROM wan3_prime_intents i JOIN happywan_native_operations n
                ON i.internal_task_id=n.local_task_id
                WHERE i.status='unknown' AND i.settled=0 AND i.provider_task_id IS NULL
                AND (i.next_attempt_at IS NULL OR i.next_attempt_at<=CURRENT_TIMESTAMP)
                AND (i.lease_until IS NULL OR i.lease_until<=CURRENT_TIMESTAMP)
                AND (n.request_id IS NOT NULL OR n.state='rejected' OR n.next_attempt_epoch<=?)
                ORDER BY i.updated_at, i.id LIMIT ?""", (native._now(), limit))).fetchall()
        for row in rows:
            # PostgreSQL rows iterate column names, not values; positional access works on both backends.
            task_id, operation = row[0], row[1]
            if not await self._claim_reconcile_lease(task_id, respect_backoff=True):
                continue
            try:
                outcome = await native.advance(operation)
                if outcome == "accepted":
                    await self._bind_provider_id(task_id, operation)
                elif outcome == "rejected":
                    await self._terminal_failure(task_id, "api_error", "Neironych rejected HappyWan request")
            except Exception as exc:  # noqa: BLE001 - preserve ambiguous payment state
                logger.warning("happywan_native_recovery_deferred task=%s error_type=%s", task_id, type(exc).__name__)
            finally:
                await self._mark_checked(task_id, retry_seconds=12)

    async def _defer_provider(self, row, *, state: str = 'unconfirmed') -> None:
        from bot.services.wan3_prime_storage_policy import positive_setting

        maximum = positive_setting('WAN3_PROVIDER_MAX_PENDING_SECONDS', 7200)
        age_seconds = float('inf')
        try:
            created = row['created_at']
            if isinstance(created, str):
                created = datetime.fromisoformat(created)
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            age_seconds = (datetime.now(UTC) - created).total_seconds()
            expired = age_seconds >= maximum
        except (ValueError, TypeError, AttributeError):
            expired = True
        provider_state = state if state in PENDING_STATES else 'unconfirmed'
        row_data = dict(row)
        attention_initial = positive_setting('WAN3_ATTENTION_POLL_INITIAL_SECONDS', 300)
        attention_ceiling = positive_setting('WAN3_ATTENTION_POLL_MAX_SECONDS', 3600)
        late_age = max(0.0, age_seconds - maximum)
        attention_delay = min(attention_ceiling, max(attention_initial, late_age / 2))
        attention_retry = (datetime.now(UTC) + timedelta(seconds=attention_delay)).replace(tzinfo=None).isoformat(sep=' ')
        attention_message = ('Provider wait timed out; automatic polling is time-limited; '
                             'canonical callback or operator review remains available')
        async with db_backend.connect(_database_path()) as db:
            if row_data.get('status') == 'result_attention' and row_data.get('error_code') == 'provider_wait_timeout':
                await db.execute("UPDATE wan3_prime_intents SET provider_state = CASE "
                    "WHEN provider_state LIKE 'callback_pending:%' AND (? = 'unconfirmed' OR provider_state <> ?) THEN provider_state ELSE ? END, "
                    'lease_until = NULL, last_checked_at = CURRENT_TIMESTAMP, next_attempt_at = ?, error_message = ?, updated_at = CURRENT_TIMESTAMP '
                    "WHERE internal_task_id = ? AND settled = 0 AND status = 'result_attention' "
                    "AND error_code = 'provider_wait_timeout'", (provider_state, row_data.get('provider_state') or '', provider_state, attention_retry, attention_message, row['internal_task_id']))
            elif expired:
                changed = await db.execute("UPDATE wan3_prime_intents SET status = 'result_attention', provider_state = ?, "
                    "error_code = 'provider_wait_timeout', error_message = ?, "
                    "lease_until = NULL, next_attempt_at = ?, updated_at = CURRENT_TIMESTAMP "
                    "WHERE internal_task_id = ? AND settled = 0 AND status IN ('submitted', 'unknown', 'settlement_pending')",
                    (provider_state, attention_message, None, row['internal_task_id']))
                if changed.rowcount:
                    logger.warning('Wan3 provider waiting escalated: task_id=%s provider_task_id=%s state=%s',
                                   row['internal_task_id'], row['provider_task_id'], provider_state)
            else:
                retry_at = (datetime.now(UTC) + timedelta(seconds=12 if str(row['provider_task_id']).startswith('hwn:') else (30 if state in PENDING_STATES else 60))).replace(tzinfo=None).isoformat(sep=' ')
                await db.execute('UPDATE wan3_prime_intents SET provider_state = ?, lease_until = NULL, '
                    'last_checked_at = CURRENT_TIMESTAMP, next_attempt_at = ?, updated_at = CURRENT_TIMESTAMP '
                    'WHERE internal_task_id = ? AND settled = 0', (provider_state, retry_at, row['internal_task_id']))
            await db.commit()

    async def _finish_delivery(self, row, lease: str, outcome) -> bool:
        """Commit the Telegram receipt and public history marker together, fenced by lease."""
        retry_at = None
        if outcome.status == "pending":
            retry_at = (datetime.now(UTC) + timedelta(seconds=outcome.retry_after)).replace(tzinfo=None).isoformat(sep=" ")
        async with db_backend.connect(_database_path()) as db:
            db.row_factory = db_backend.Row
            await db.execute("BEGIN IMMEDIATE" if not _is_postgres() else "BEGIN")
            changed = await db.execute(
                "UPDATE wan3_prime_intents SET delivery_status = ?, lease_until = NULL, "
                "next_attempt_at = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE internal_task_id = ? AND delivery_status = 'delivering' AND lease_until = ?",
                (outcome.status, retry_at, row["internal_task_id"], lease),
            )
            if changed.rowcount != 1:
                await db.rollback()
                return False
            task = await (await db.execute(
                "SELECT request_data FROM generation_tasks WHERE task_id = ?", (row["internal_task_id"],),
            )).fetchone()
            if not task:
                await db.rollback()
                return False
            metadata = json.loads(task["request_data"] or "{}")
            metadata["delivery_status"] = outcome.status
            metadata["delivery_error"] = outcome.error
            metadata["delivery_attempts"] = int(metadata.get("delivery_attempts") or 0) + 1
            if outcome.message_id is not None:
                metadata["delivery_message_id"] = outcome.message_id
            if outcome.status == "link_sent":
                metadata["delivery_link_sent"] = True
            await db.execute("UPDATE generation_tasks SET request_data = ?, updated_at = CURRENT_TIMESTAMP WHERE task_id = ?",
                             (_json_dumps(metadata), row["internal_task_id"]))
            if outcome.status == "unavailable":
                await db.execute("UPDATE users SET telegram_chat_state = CASE WHEN telegram_chat_state = 'never_started' "
                                 "THEN 'never_started' ELSE 'unavailable' END WHERE id = ?", (row["user_id"],))
            elif outcome.message_id is not None:
                await db.execute("UPDATE users SET telegram_chat_state = 'available' WHERE id = ?", (row["user_id"],))
            await db.commit()
        logger.info("Wan3 delivery: task_id=%s provider_task_id=%s status=%s message_id=%s error=%s",
                    row["internal_task_id"], row["provider_task_id"], outcome.status, outcome.message_id, outcome.error)
        return True

    async def deliver_ready_once(self, bot: Any, *, limit: int = 20) -> int:
        from bot.services.wan3_prime_delivery import (
            DeliveryOutcome,
            deliver_wan_result,
            delivery_timeout,
        )

        # A crash after a Telegram send has an ambiguous outcome. A stale lease
        # must not silently send the same video again.
        async with db_backend.connect(_database_path()) as db:
            db.row_factory = db_backend.Row
            expired = await (await db.execute(
                "SELECT * FROM wan3_prime_intents WHERE delivery_status = 'delivering' "
                "AND lease_until <= CURRENT_TIMESTAMP LIMIT ?", (limit,),
            )).fetchall()
        for row in expired:
            await self._finish_delivery(row, row["lease_until"], DeliveryOutcome("uncertain", error="delivery_receipt_unknown"))

        async with db_backend.connect(_database_path()) as db:
            db.row_factory = db_backend.Row
            rows = await (await db.execute(
                """
                SELECT * FROM wan3_prime_intents
                WHERE status IN ('completed', 'failed')
                  AND (lease_until IS NULL OR lease_until <= CURRENT_TIMESTAMP)
                  AND (
                    (delivery_status IN ('result_ready', 'failure_ready', 'pending')
                     AND (next_attempt_at IS NULL OR next_attempt_at <= CURRENT_TIMESTAMP))
                    OR (delivery_status = 'unavailable' AND EXISTS (
                        SELECT 1 FROM users WHERE users.id = wan3_prime_intents.user_id
                        AND users.telegram_chat_state = 'available'
                    ))
                  )
                ORDER BY updated_at ASC, id ASC LIMIT ?
                """, (limit,),
            )).fetchall()
        delivered = 0
        for row in rows:
            lease = await self._claim_delivery_lease(row["internal_task_id"], seconds=delivery_timeout() * 4 + 60)
            if not lease:
                continue
            task = await database.get_task_by_id(
                str(row["internal_task_id"])
            )
            try:
                task_metadata = (
                    json.loads(task.request_data or "{}") if task else {}
                )
            except (TypeError, ValueError):
                task_metadata = {}
            if task_metadata.get("origin_platform") == "vk":
                if row["status"] == "completed" and row["result_url"]:
                    await database.complete_task_in_app(
                        str(row["internal_task_id"]), str(row["result_url"])
                    )
                outcome = DeliveryOutcome("delivered")
            else:
                try:
                    allowed = await asyncio.wait_for(
                        database.can_attempt_telegram_delivery(
                            int(row["telegram_id"]),
                            probe=getattr(bot, "get_chat", None),
                        ),
                        timeout=15,
                    )
                except Exception as exc:  # noqa: BLE001 - isolate transport/storage failures with durable outcome state
                    outcome = DeliveryOutcome(
                        "pending",
                        error=f"chat_check_{type(exc).__name__}",
                    )
                else:
                    outcome = (
                        await deliver_wan_result(bot, {
                            **dict(row),
                            "result_width": task_metadata.get("result_width"),
                            "result_height": task_metadata.get("result_height"),
                        })
                        if allowed
                        else DeliveryOutcome(
                            "unavailable",
                            error="chat_not_started",
                        )
                    )
            if await self._finish_delivery(row, lease, outcome) and outcome.status == "delivered":
                delivered += 1
        return delivered

    async def _claim_delivery_lease(self, internal_task_id: str, seconds: int = 420) -> str | None:
        lease_until = (datetime.now(UTC) + timedelta(seconds=seconds)).replace(tzinfo=None).isoformat(sep=" ")
        async with db_backend.connect(_database_path()) as db:
            updated = await db.execute(
                "UPDATE wan3_prime_intents SET delivery_status = 'delivering', lease_until = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE internal_task_id = ? AND status IN ('completed', 'failed') "
                "AND delivery_status IN ('result_ready', 'failure_ready', 'pending', 'unavailable') "
                "AND (lease_until IS NULL OR lease_until <= CURRENT_TIMESTAMP)",
                (lease_until, internal_task_id),
            )
            await db.commit()
            return lease_until if updated.rowcount == 1 else None

    async def _claim_reconcile_lease(self, internal_task_id: str, seconds: int | None = None, *, respect_backoff: bool = False) -> bool:
        from bot.services.wan3_prime_storage_policy import positive_setting

        seconds = seconds or positive_setting('WAN3_RESULT_DOWNLOAD_TIMEOUT_SECONDS', 180) + 120
        lease_until = (datetime.now(UTC) + timedelta(seconds=seconds)).replace(tzinfo=None).isoformat(sep=" ")
        schedule_clause = " AND (next_attempt_at IS NULL OR next_attempt_at <= CURRENT_TIMESTAMP)" if respect_backoff else ""
        async with db_backend.connect(_database_path()) as db:
            updated = await db.execute(
                "UPDATE wan3_prime_intents SET lease_until = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE internal_task_id = ? AND settled = 0 "
                "AND (status IN ('submitted', 'unknown', 'settlement_pending') "
                "OR (status = 'result_attention' AND error_code = 'provider_wait_timeout')) "
                "AND (lease_until IS NULL OR lease_until <= CURRENT_TIMESTAMP)" + schedule_clause,
                (lease_until, internal_task_id),
            )
            await db.commit()
            return updated.rowcount == 1

    async def _mark_checked(self, internal_task_id: str, *, retry_seconds: int) -> None:
        retry_at = (datetime.now(UTC) + timedelta(seconds=retry_seconds)).replace(tzinfo=None).isoformat(sep=" ")
        async with db_backend.connect(_database_path()) as db:
            await db.execute(
                "UPDATE wan3_prime_intents SET lease_until = NULL, last_checked_at = CURRENT_TIMESTAMP, next_attempt_at = ?, updated_at = CURRENT_TIMESTAMP WHERE internal_task_id = ? AND settled = 0",
                (retry_at, internal_task_id),
            )
            await db.commit()

    async def _settle_success(self, row: db_backend.Row, provider_data: dict[str, Any]) -> bool:
        from bot.services.wan3_prime_result_repair import reject_invalid_result
        from bot.services.wan3_prime_storage_policy import positive_setting

        urls = _extract_result_urls(provider_data)
        if not urls:
            await reject_invalid_result(row["internal_task_id"])
            return False
        downloader = self.downloader
        if downloader is None:
            downloader = LocalResultDownloader()
        try:
            stored_path = dict(row).get('result_path')
            from bot.services import happywan_neironych as native
            if stored_path and os.path.isfile(stored_path):
                local_path = stored_path
            elif native.is_native_id(row["provider_task_id"]):
                local_path = await native.download_content(row["provider_task_id"],
                    Path("static/uploads/wan3_prime/results") / (row["internal_task_id"] + ".mp4"),
                    maximum=int(os.getenv("WAN3_RESULT_MAX_BYTES", str(250 * 1024 * 1024))),
                    max_elapsed=positive_setting("WAN3_RESULT_DOWNLOAD_TIMEOUT_SECONDS", 180))
            else:
                local_path = await downloader.download(urls[0], task_id=row["internal_task_id"])
        except Exception as exc:  # noqa: BLE001 - isolate transport/storage failures with durable outcome state
            logger.warning("Wan3 result download failed: task=%s reason=%s", row["internal_task_id"], type(exc).__name__)
            if not native.is_native_id(row["provider_task_id"]) or isinstance(exc, ValueError):
                await reject_invalid_result(row["internal_task_id"])
            return False
        if not local_path or not os.path.exists(local_path):
            await reject_invalid_result(row["internal_task_id"])
            return False
        managed_url = _managed_public_url(local_path)
        if not managed_url:
            logger.warning("Wan3 result not under managed public upload root: task=%s", row["internal_task_id"])
            await reject_invalid_result(row["internal_task_id"])
            return False
        result_seconds = None
        result_width = result_height = None
        if self.probe is not None:
            try:
                info = await self.probe.probe_file(local_path, kind="video")
                result_seconds = info.duration_seconds
                result_width = getattr(info, "width", None)
                result_height = getattr(info, "height", None)
            except (ImportError, AttributeError, ValueError):
                result_seconds = None
        if result_seconds is None or not math.isfinite(float(result_seconds)) or float(result_seconds) <= 0:
            await reject_invalid_result(row["internal_task_id"], local_path)
            return False

        try:
            from bot.services.media_storage import persist_upload_file

            relative = Path(local_path).resolve().relative_to(
                Path("static/uploads").resolve()
            )
            public_url = await asyncio.to_thread(
                persist_upload_file,
                relative.as_posix(),
                local_path,
                content_type="video/mp4",
                cache_control="private, max-age=0",
            )
        except Exception:
            logger.exception(
                "Wan3 durable result persistence failed: task=%s",
                row["internal_task_id"],
            )
            await reject_invalid_result(row["internal_task_id"], local_path)
            return False

        quote = json.loads(row["quote_json"])
        input_seconds = float(quote["input_video_seconds"])
        actual_billable = input_seconds + float(result_seconds)
        reserve = float(row["reserve_credits"] or 0)
        charge, refund = settlement_amounts(quote, reserve, float(result_seconds))
        async with db_backend.connect(_database_path()) as db:
            db.row_factory = db_backend.Row
            await db.execute("BEGIN IMMEDIATE" if not _is_postgres() else "BEGIN")
            claimed = await db.execute(
                """
                UPDATE wan3_prime_intents
                SET status = 'settling_success', updated_at = CURRENT_TIMESTAMP
                WHERE internal_task_id = ?
                  AND settled = 0
                  AND (status IN ('submitted', 'unknown', 'settlement_pending')
                       OR (status = 'result_attention' AND error_code = 'provider_wait_timeout'))
                """,
                (row["internal_task_id"],),
            )
            if claimed.rowcount != 1:
                await db.rollback()
                return False
            if refund > 0:
                balance_update = await db.execute(
                    "UPDATE users SET credits = credits + ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (refund, row["user_id"]),
                )
                if balance_update.rowcount != 1:
                    await db.rollback()
                    return False
            await db.execute(
                """
                UPDATE wan3_prime_intents
                SET status = 'completed', provider_state = 'success', settled = 1,
                    error_code = NULL, error_message = NULL, next_attempt_at = NULL,
                    charged_credits = ?, refunded_credits = ?, reserve_refunded = ?,
                    result_url = ?, result_path = ?, result_seconds = ?,
                    delivery_status = 'result_ready', lease_until = NULL,
                    last_checked_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                WHERE internal_task_id = ? AND settled = 0
                """,
                (charge, refund, 1 if refund else 0, public_url, local_path, float(result_seconds), row["internal_task_id"]),
            )
            task = await (await db.execute("SELECT request_data FROM generation_tasks WHERE task_id = ?", (row['internal_task_id'],))).fetchone()
            if not task:
                await db.rollback()
                return False
            request_data = json.loads(task['request_data'] or '{}')
            request_data.update({
                "provider": request_data.get("provider", "kie"),
                "provider_model": request_data.get("provider_model", row["provider_model"]),
                "provider_task_id": row["provider_task_id"],
                "model": wan3_model_spec(row["provider_model"]).key,
                "wan3_prime": True,
                "delivery_status": "result_ready",
                "stable_task_id": row["internal_task_id"],
                "settled_cost": charge,
                "actual_duration_seconds": float(result_seconds),
                "result_width": result_width,
                "result_height": result_height,
                "billing_status": "settled",
                "provider_duration_exceeded_reserve": actual_billable > float(quote['billable_seconds_reserved']) + 0.05,
            })
            await db.execute(
                """
                UPDATE generation_tasks
                SET status = 'completed', result_url = ?, cost = ?, request_data = ?,
                    completed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                WHERE task_id = ?
                """,
                (public_url, charge, _json_dumps(request_data), row["internal_task_id"]),
            )
            context = json.loads(row["request_summary"]).get("repeat_context") or {}
            if context and charge > 0:
                await database._credit_prompt_repeat_reward_in_db(
                    db, author_id=int(context["owner_id"]), repeater_id=int(row["user_id"]),
                    source_type="prompt" if context.get("trend_id") else "feed", source_id=int(context.get("trend_id") or context["source_id"]),
                    repeat_task_id=row["internal_task_id"], credits_spent=charge,
                )
            await db.commit()
        return True

    async def requeue_invalid_result(
        self, internal_task_id: str, *, admin_telegram_id: int, reason: str
    ) -> None:
        """Explicitly rearm bounded result retrieval, never submit a new generation."""
        from bot.config import config

        if not config.is_admin(admin_telegram_id):
            raise Wan3PrimeLifecycleError("Administrator access required", status=403, code="admin_required")
        if not isinstance(reason, str) or not 8 <= len(reason.strip()) <= 1000:
            raise Wan3PrimeLifecycleError("Document the operator finding", status=400, code="reason_required")

        row = await self._intent(internal_task_id)
        if (not row or row["settled"] or row["status"] != "result_attention"
                or row["error_code"] != "result_validation_failed"
                or row["provider_state"] != "success" or not row["provider_task_id"]):
            raise Wan3PrimeLifecycleError("Result is not eligible for repair", status=409, code="repair_not_eligible")
        provider_id = row["provider_task_id"]
        try:
            canonical = await self.transport.get_task_status(provider_id)
        except Exception as exc:  # A provider outage must not rearm settlement.
            raise Wan3PrimeLifecycleError(
                "Provider result is not verified", status=503, code="provider_unverified"
            ) from exc
        if (not isinstance(canonical, dict) or canonical.get("taskId") != provider_id
                or (canonical.get("model") and canonical["model"] != row["provider_model"])
                or str(canonical.get("state") or canonical.get("status") or "").lower() not in TERMINAL_SUCCESS
                or not _extract_result_urls(canonical)):
            raise Wan3PrimeLifecycleError("Provider result is not verified", status=409, code="provider_unverified")

        # Compare-and-swap protects against concurrent repair/refund/callback.
        # The existing recovery worker owns the normal validated settlement path.
        async with db_backend.connect(_database_path()) as db:
            await db.execute("BEGIN IMMEDIATE" if not _is_postgres() else "BEGIN")
            updated = await db.execute(
                """UPDATE wan3_prime_intents
                SET status = 'settlement_pending', next_attempt_at = NULL,
                    lease_until = NULL, error_message = 'Operator requested result repair',
                    updated_at = CURRENT_TIMESTAMP
                WHERE internal_task_id = ? AND provider_task_id = ? AND settled = 0
                  AND status = 'result_attention' AND error_code = 'result_validation_failed'
                  AND provider_state = 'success'
                  AND (lease_until IS NULL OR lease_until <= CURRENT_TIMESTAMP)""",
                (internal_task_id, provider_id),
            )
            if updated.rowcount != 1:
                await db.rollback()
                raise Wan3PrimeLifecycleError("Operation changed; review again", status=409, code="repair_conflict")
            await db.execute(
                "UPDATE wan3_prime_result_retries SET attempts = 0, updated_at = CURRENT_TIMESTAMP "
                "WHERE internal_task_id = ?", (internal_task_id,),
            )
            await db.execute(
                "INSERT INTO wan3_prime_operator_audit "
                "(internal_task_id, admin_telegram_id, action, reason, details) "
                "VALUES (?, ?, 'retry_result', ?, '{}')",
                (internal_task_id, admin_telegram_id, reason.strip()),
            )
            await db.commit()

    async def resolve_unknown_without_refund(
        self, internal_task_id: str, *, admin_telegram_id: int, reason: str,
    ) -> None:
        """Close expired unbound submissions without moving the wallet balance."""
        from bot.config import config

        if not config.is_admin(admin_telegram_id):
            raise Wan3PrimeLifecycleError("Administrator access required", status=403, code="admin_required")
        if not isinstance(reason, str) or not 8 <= len(reason.strip()) <= 1000:
            raise Wan3PrimeLifecycleError("Document the operator finding", status=400, code="reason_required")
        async with db_backend.connect(_database_path()) as db:
            db.row_factory = db_backend.Row
            row = await (await db.execute(
                """
                UPDATE wan3_prime_intents
                SET status = 'failed', settled = 1, delivery_status = 'manual_closed',
                    error_code = 'operator_closed_no_refund', error_message = NULL,
                    lease_until = NULL, next_attempt_at = NULL, updated_at = CURRENT_TIMESTAMP
                WHERE internal_task_id = ? AND settled = 0 AND status = 'unknown'
                  AND provider_task_id IS NULL AND result_url IS NULL
                  AND charged_credits = 0 AND refunded_credits = 0 AND reserve_refunded = 0
                  AND (lease_until IS NULL OR lease_until <= CURRENT_TIMESTAMP)
                  AND NOT EXISTS (
                      SELECT 1 FROM wan3_prime_recovery_candidates c
                      WHERE c.internal_task_id = wan3_prime_intents.internal_task_id
                  )
                RETURNING reserve_credits
                """, (internal_task_id,),
            )).fetchone()
            if not row:
                await db.rollback()
                raise Wan3PrimeLifecycleError("Task is already resolved or has new provider evidence", status=409)
            generation = await db.execute(
                "UPDATE generation_tasks SET status = 'failed', cost = 0, updated_at = CURRENT_TIMESTAMP "
                "WHERE task_id = ? AND status = 'processing'",
                (internal_task_id,),
            )
            if generation.rowcount != 1:
                await db.rollback()
                raise Wan3PrimeLifecycleError("Generation history no longer matches the operation", status=409)
            await db.execute(
                "INSERT INTO wan3_prime_operator_audit "
                "(internal_task_id, admin_telegram_id, action, reason, details) "
                "VALUES (?, ?, 'close_no_refund', ?, ?)",
                (internal_task_id, admin_telegram_id, reason.strip(),
                 _json_dumps({"retained_reserve_credits": float(row["reserve_credits"]), "wallet_delta": 0})),
            )
            await db.commit()

    async def resolve_unknown_refund(self, internal_task_id: str, *, admin_telegram_id: int, reason: str) -> None:
        from bot.config import config

        if not config.is_admin(admin_telegram_id):
            raise Wan3PrimeLifecycleError("Administrator access required", status=403, code="admin_required")
        if not isinstance(reason, str) or not 8 <= len(reason.strip()) <= 1000:
            raise Wan3PrimeLifecycleError("Document the provider/operator finding before resolving", status=400, code="reason_required")
        await self._terminal_failure(internal_task_id, "operator_resolved_unknown", "Operator confirmed resolution",
                                     operator=(admin_telegram_id, reason.strip()))

    async def _terminal_failure(self, internal_task_id: str, code: str, message: str,
                                *, operator: tuple[int, str] | None = None) -> None:
        from bot.services.wan3_prime_diagnostics import provider_failure_reason

        safe_reason = provider_failure_reason(message)
        async with db_backend.connect(_database_path()) as db:
            db.row_factory = db_backend.Row
            await db.execute("BEGIN IMMEDIATE" if not _is_postgres() else "BEGIN")
            cur = await db.execute(
                "SELECT * FROM wan3_prime_intents WHERE internal_task_id = ?",
                (internal_task_id,),
            )
            row = await cur.fetchone()
            if not row:
                await db.rollback()
                return
            claimed = await db.execute(
                """
                UPDATE wan3_prime_intents
                SET status = 'settling_failure', updated_at = CURRENT_TIMESTAMP
                WHERE internal_task_id = ?
                  AND settled = 0
                  AND status IN ('submitting', 'submitted', 'unknown', 'settlement_pending', 'result_attention')
                """ + (" AND ((status = 'unknown' AND provider_task_id IS NULL) OR status = 'result_attention')" if operator else ""),
                (internal_task_id,),
            )
            if claimed.rowcount != 1:
                await db.rollback()
                return
            reserve = float(row["reserve_credits"] or 0)
            if reserve > 0:
                balance_update = await db.execute(
                    "UPDATE users SET credits = credits + ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (reserve, row["user_id"]),
                )
                if balance_update.rowcount != 1:
                    await db.rollback()
                    return
            await db.execute(
                """
                UPDATE wan3_prime_intents
                SET status = 'failed', provider_state = 'fail', settled = 1,
                    delivery_status = 'failure_ready', reserve_refunded = 1, refunded_credits = ?,
                    error_code = ?, error_message = ?, lease_until = NULL,
                    last_checked_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                WHERE internal_task_id = ?
                """,
                (reserve, code, safe_reason, internal_task_id),
            )
            await db.execute(
                "UPDATE generation_tasks SET status = 'failed', cost = 0, updated_at = CURRENT_TIMESTAMP WHERE task_id = ?",
                (internal_task_id,),
            )
            if operator:
                await db.execute("INSERT INTO wan3_prime_operator_audit "
                                 "(internal_task_id, admin_telegram_id, action, reason, details) VALUES (?, ?, 'refund_unknown', ?, ?)",
                                 (internal_task_id, operator[0], operator[1], _json_dumps({"refunded_credits": reserve})))
            await db.commit()

    async def _intent(self, internal_task_id: str, *, user_id: int | None = None) -> db_backend.Row | None:
        async with db_backend.connect(_database_path()) as db:
            db.row_factory = db_backend.Row
            if user_id is None:
                cur = await db.execute(
                    "SELECT * FROM wan3_prime_intents WHERE internal_task_id = ?",
                    (internal_task_id,),
                )
            else:
                cur = await db.execute(
                    "SELECT * FROM wan3_prime_intents WHERE internal_task_id = ? AND user_id = ?",
                    (internal_task_id, user_id),
                )
            return await cur.fetchone()

    async def status(self, actor: Wan3PrimeActor, internal_task_id: str) -> dict[str, Any]:
        row = await self._intent(internal_task_id, user_id=actor.user_id)
        if not row:
            raise Wan3PrimeLifecycleError("Task not found", status=404, code="not_found")
        return self._status_from_row(row)

    def _status_from_row(self, row: db_backend.Row) -> dict[str, Any]:
        return {
            "ok": True,
            "task_id": row["internal_task_id"],
            "internal_task_id": row["internal_task_id"],
            "provider_task_id": row["provider_task_id"],
            "model": wan3_model_spec(row["provider_model"]).key,
            "provider_model": row["provider_model"],
            "status": row["status"],
            "provider_state": row["provider_state"],
            "reserve_amount": float(row["reserve_credits"] or 0),
            "charged_credits": float(row["charged_credits"] or 0),
            "refunded_credits": float(row["refunded_credits"] or 0),
            "result_url": row["result_url"],
            "delivery_status": row["delivery_status"],
            "error_code": row["error_code"],
            "error_message": "Generation failed. Reserve was refunded." if row["status"] == "failed" else row["error_message"],
        }

    async def result(self, internal_task_id: str, *, public: bool = False) -> dict[str, Any] | None:
        row = await self._intent(internal_task_id)
        if not row:
            return None
        payload = {
            "task_id": row["internal_task_id"],
            "provider_task_id": row["provider_task_id"],
            "model": wan3_model_spec(row["provider_model"]).key,
            "provider_model": row["provider_model"],
            "status": row["status"],
            "result_url": row["result_url"],
            "cost": row["charged_credits"],
            "delivery_status": row["delivery_status"],
        }
        if not public:
            payload["result_path"] = row["result_path"]
        return payload

    async def owner_recipe(self, actor: Wan3PrimeActor, internal_task_id: str) -> dict[str, Any]:
        row = await self._intent(internal_task_id, user_id=actor.user_id)
        if not row:
            raise Wan3PrimeLifecycleError("Task not found", status=404, code="not_found")
        return json.loads(row["raw_recipe"])


    async def owner_completed_happywan_recipe(
        self, actor: Wan3PrimeActor, internal_task_id: str,
    ) -> dict[str, Any]:
        from bot.services.happywan_preview import is_happywan_model, model_key

        row = await self._intent(internal_task_id, user_id=actor.user_id)
        if not row or row["status"] != "completed" or not is_happywan_model(row["provider_model"]):
            raise Wan3PrimeLifecycleError("Task not found", status=404, code="not_found")
        recipe = json.loads(row["raw_recipe"])
        if model_key(recipe.get("model")) != model_key(row["provider_model"]):
            raise Wan3PrimeLifecycleError("Task not found", status=404, code="not_found")
        return recipe


wan3_prime_lifecycle = Wan3PrimeLifecycle()

