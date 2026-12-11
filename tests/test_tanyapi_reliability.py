import json
from unittest.mock import AsyncMock

import pytest

from bot.miniapp import _miniapp_error_response
from bot.services.freekassa_service import FreeKassaService


def test_expired_telegram_session_has_safe_machine_readable_reason(caplog):
    response = _miniapp_error_response(
        ValueError("Expired Telegram session"), log_message="Mini App bootstrap failed"
    )
    assert response.status == 401
    assert json.loads(response.text)["code"] == "telegram_session_expired"
    assert "reason=telegram_session_expired" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("bound", "statuses", "expected_id"),
    [
        ("111", [1, 0], "111"),
        ("111", [1, 1], "111"),
        ("111", [9, 0], "111"),
        ("999", [1, 0], None),
        ("legacy", [1, 0], None),
        ("legacy", [1], "111"),
    ],
)
async def test_freekassa_matches_bound_provider_attempt(monkeypatch, bound, statuses, expected_id):
    monkeypatch.setenv("FREEKASSA_MERCHANT_ID", "100")
    monkeypatch.setenv("FREEKASSA_API_KEY", "test-key")
    monkeypatch.setenv("FREEKASSA_SECRET_WORD", "test-form-secret")
    monkeypatch.setenv("FREEKASSA_SECRET_WORD_2", "test-webhook-secret")
    service = FreeKassaService()
    orders = [
        {"merchant_order_id": "legacy", "fk_order_id": str(111 + index), "status": status}
        for index, status in enumerate(statuses)
    ]
    async def api_post(endpoint, payload):
        assert endpoint == "orders"
        if bound.isascii() and bound.isdigit() and int(bound) > 0:
            assert payload == {"orderId": int(bound)}
            return {"orders": [
                order for order in orders if order["fk_order_id"] == bound
            ]}
        assert payload == {"paymentId": "legacy"}
        return {"orders": orders}

    monkeypatch.setattr(service, "_api_post", AsyncMock(side_effect=api_post))
    result = await service.get_payment(merchant_order_id="legacy", provider_order_id=bound)
    assert (result["id"] if result else None) == expected_id
