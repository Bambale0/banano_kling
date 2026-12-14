from __future__ import annotations

import pytest
from aiohttp import web

from bot import wan3_prime_api
from bot.services.wan3_prime_lifecycle import Wan3PrimeActor


class Request:
    def __init__(self, body):
        self._body = body
        self.headers = {}
        self.app = web.Application()

    async def json(self):
        return dict(self._body)


class Quote:
    quote_hash = "quotehash"
    reserve_credits = 4
    requested_output_seconds = 5
    billable_seconds_reserved = 5
    input_video_seconds = 0
    price_configured = True
    admin_free = False

    def as_response(self):
        return {"quotehash": self.quote_hash, "reserve_amount": 4}


class Lifecycle:
    def __init__(self):
        self.launch_calls = 0

    async def quote(self, actor, body):
        self.actor = actor
        self.body = body
        return Quote()

    async def launch(self, actor, body, quote, idempotency_key):
        self.launch_calls += 1
        self.idempotency_key = idempotency_key
        return {
            "task_id": "wan3_abc",
            "internal_task_id": "wan3_abc",
            "status": "submitted",
            "reserve_amount": 4,
        }


def test_setup_wan3_prime_routes_registers_owned_paths():
    app = web.Application()
    wan3_prime_api.setup_wan3_prime_routes(app, "/mini-app")

    paths = {route.resource.canonical for route in app.router.routes()}
    assert "/mini-app/api/wan3/quote" in paths
    assert "/mini-app/api/wan3/generate" in paths
    assert "/mini-app/api/wan3/recipe" in paths
    assert "/mini-app/api/wan3/callback" in paths
    assert "/mini-app/api/wan3/upload/complete" in paths


@pytest.mark.asyncio
async def test_miniapp_generate_wan_quoteonly_and_launch_use_owned_lifecycle(monkeypatch):
    lifecycle = Lifecycle()
    monkeypatch.setattr(wan3_prime_api, "wan3_prime_lifecycle", lifecycle)

    async def actor_from_request(request, body):
        return Wan3PrimeActor(user_id=7, telegram_id=77, is_admin=False)

    monkeypatch.setattr(wan3_prime_api, "_actor_from_request", actor_from_request)

    quote_response = await wan3_prime_api.miniapp_generate_wan(
        Request({"quoteOnly": True, "recipe": {"prompt": "x", "scenario": "text"}})
    )
    assert quote_response.status == 200
    assert lifecycle.launch_calls == 0

    launch_response = await wan3_prime_api.miniapp_generate_wan(
        Request({"idempotency_key": "idem", "quote_hash": "quotehash", "recipe": {"prompt": "x", "scenario": "text"}})
    )
    assert launch_response.status == 200
    assert lifecycle.launch_calls == 1
    assert lifecycle.idempotency_key == "idem"

@pytest.mark.asyncio
@pytest.mark.parametrize("detail,reason", [
    ("Media URL must be imported or uploaded before launch", "unregistered_media"),
    ("synthetic-private-prompt-and-https://secret.invalid/ref", "other_validation"),
])
async def test_quote_rejection_logs_safe_correlation_without_private_recipe(monkeypatch, caplog, detail, reason):
    from bot.services.wan3_prime_media import Wan3PrimeValidationError

    lifecycle = Lifecycle()

    async def reject(actor, body):
        raise Wan3PrimeValidationError(detail)

    async def actor_from_request(request, body):
        return Wan3PrimeActor(user_id=7, telegram_id=77, is_admin=False)

    monkeypatch.setattr(lifecycle, "quote", reject)
    monkeypatch.setattr(wan3_prime_api, "wan3_prime_lifecycle", lifecycle)
    monkeypatch.setattr(wan3_prime_api, "_actor_from_request", actor_from_request)
    request_id = "00000000-0000-0000-0000-000000000001"
    with caplog.at_level("WARNING", logger="bot.wan3_prime_api"):
        response = await wan3_prime_api.miniapp_generate_wan(Request({
            "quoteOnly": True, "client_request_id": request_id,
            "init_data": "SYNTHETIC_SECRET_AUTH",
            "recipe": {"model": "wan_3", "trend_id": 2048, "prompt": "SYNTHETIC_PRIVATE_PROMPT"},
        }))
    assert response.status == 400
    assert lifecycle.launch_calls == 0
    assert f"reason={reason}" in caplog.text
    assert "actor_id=7" in caplog.text
    assert "trend_id=2048" in caplog.text
    assert request_id in caplog.text
    assert "SYNTHETIC_SECRET_AUTH" not in caplog.text
    assert "SYNTHETIC_PRIVATE_PROMPT" not in caplog.text
    assert "secret.invalid" not in caplog.text


def test_duration_validation_error_exposes_only_safe_numeric_preflight_details():
    import json

    response = wan3_prime_api._json_error(
        "duration limit exceeded",
        status=400,
        code="duration_total",
        details={
            "max_total_duration_seconds": 30,
            "source_video_duration_seconds": 12.5,
            "max_output_duration_seconds": 17,
            "requested_output_duration_seconds": 30,
            "payment_id": "must-not-be-exposed",
            "source_url": "https://private.invalid/video",
        },
    )

    payload = json.loads(response.text)
    assert response.status == 400
    assert payload["code"] == "duration_total"
    assert payload["details"] == {
        "max_total_duration_seconds": 30,
        "source_video_duration_seconds": 12.5,
        "max_output_duration_seconds": 17,
        "requested_output_duration_seconds": 30,
    }
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.asyncio
@pytest.mark.parametrize("upload_id", ["a" * 32, "private-invalid-id"])
async def test_upload_rejection_logs_safe_reason_and_validated_id(monkeypatch, caplog, upload_id):
    from unittest.mock import AsyncMock

    actor = Wan3PrimeActor(user_id=7, telegram_id=77, is_admin=False)
    monkeypatch.setattr(wan3_prime_api, "_actor_from_request", AsyncMock(return_value=actor))
    rejection = wan3_prime_api.Wan3PrimeValidationError("private message", diagnostic_reason="duration_range")
    monkeypatch.setattr(wan3_prime_api.wan3_prime_storage, "complete_upload", AsyncMock(side_effect=rejection))
    response = await wan3_prime_api._upload_complete_route(Request({"upload_id": upload_id}))
    assert response.status == 400
    assert "validation_reason=duration_range status=400" in caplog.text
    assert "private" not in caplog.text
    assert ("a" * 32 in caplog.text) == (upload_id == "a" * 32)
