from bot.handlers.miniapp_lava_payment_methods_compat import _payment_error_message
from bot.services.lava_service import LavaService


def test_payment_error_message_extracts_nested_lava_error() -> None:
    assert (
        _payment_error_message(
            {
                "ok": False,
                "error": {
                    "message": "Lava rejected payment creation",
                },
            }
        )
        == "Lava rejected payment creation"
    )


def test_payment_error_message_falls_back_to_plain_text() -> None:
    assert _payment_error_message(None) == "Failed to create payment"


async def test_lava_invoice_retries_fixed_price_offer_without_amount(monkeypatch) -> None:
    service = LavaService(api_key="test_key", base_url="https://test.lava.top")
    calls = []

    monkeypatch.setattr(
        "bot.services.preset_manager.preset_manager.get_package",
        lambda package_id: {"price_rub": 150} if package_id == "mini" else None,
    )

    async def fake_request(method, path, payload=None, params=None):
        calls.append(
            {
                "method": method,
                "path": path,
                "payload": payload,
                "params": params,
            }
        )
        if len(calls) == 1:
            return {
                "ok": False,
                "status": 400,
                "error": {
                    "message": "Product with offer id = 'offer_1' is not dynamic price"
                },
            }
        return {"ok": True, "id": "inv_1"}

    monkeypatch.setattr(service, "_request", fake_request)

    result = await service.create_invoice(
        "test@test.com",
        "offer_1",
        client_utm={"package_id": "mini"},
    )

    assert calls[0]["payload"]["amount"] == 150.0
    assert "amount" not in calls[1]["payload"]
    assert result["id"] == "inv_1"


def _configure_lava_miniapp_route(monkeypatch, service):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from bot import miniapp as miniapp_module
    from bot.handlers import miniapp_lava_payment_methods_compat as compat

    compat.install_miniapp_lava_payment_methods()
    monkeypatch.setattr(
        compat,
        "vk_payment_provider_denied",
        lambda _ctx, _provider: None,
    )
    monkeypatch.setattr(
        miniapp_module,
        "_get_user_context",
        AsyncMock(return_value=(123456, {"user": SimpleNamespace(id=77)})),
    )
    monkeypatch.setattr(
        miniapp_module.preset_manager,
        "get_package",
        lambda _package_id: {"id": "start", "credits": 50, "price_rub": 500},
    )
    monkeypatch.setattr(
        miniapp_module,
        "_miniapp_package_lava_offer_config",
        lambda _package: ("offer_1", "RUB"),
    )
    monkeypatch.setattr(
        miniapp_module,
        "_new_miniapp_order_id",
        lambda _telegram_id, _package_id: "test-order",
    )
    monkeypatch.setattr(
        miniapp_module,
        "total_package_credits",
        lambda package, promo_bonus: package["credits"] + promo_bonus,
    )
    monkeypatch.setattr(miniapp_module, "get_promo_bonus_for_credits", lambda _credits: 0)
    monkeypatch.setattr(miniapp_module, "lava_service", service)
    monkeypatch.setattr(miniapp_module, "create_transaction", AsyncMock(return_value=True))
    monkeypatch.setattr(
        "bot.handlers.miniapp_regression_safety._save_payment_email",
        AsyncMock(side_effect=lambda _telegram_id, email: email),
    )
    return miniapp_module


class _FakeMiniAppRequest:
    def __init__(self, body):
        self.body = body
        self.app = object()

    async def json(self):
        return self.body


async def test_lava_checkout_missing_email_returns_stable_code_without_provider_call(
    monkeypatch, caplog
):
    import json
    import logging
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from bot.handlers.miniapp_lava_payment_methods_compat import (
        install_miniapp_lava_payment_methods,
    )
    from bot import miniapp as miniapp_module

    service = SimpleNamespace(
        enabled=True,
        create_invoice=AsyncMock(),
        extract_invoice_id=lambda _result: "invoice-1",
        extract_payment_url=lambda _result: "https://gate.lava.top/pay/invoice-1",
    )
    miniapp_module = _configure_lava_miniapp_route(monkeypatch, service)
    install_miniapp_lava_payment_methods()
    caplog.set_level(logging.INFO)

    response = await miniapp_module.miniapp_create_payment(
        _FakeMiniAppRequest(
            {
                "provider": "lava_card",
                "package_id": "start",
                "customer_email": "",
                "init_data": "synthetic",
            }
        )
    )
    payload = json.loads(response.text)

    assert response.status == 400
    assert payload["code"] == "customer_email_required"
    assert payload["request_id"]
    assert service.create_invoice.await_count == 0
    assert miniapp_module.create_transaction.await_count == 0
    assert "stage=email_validation" in caplog.text
    assert "code=customer_email_required" in caplog.text
    assert "telegram_id" not in caplog.text


async def test_lava_checkout_logs_stage_timings_without_payment_or_email_data(
    monkeypatch, caplog
):
    import json
    import logging
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from bot.handlers.miniapp_lava_payment_methods_compat import (
        install_miniapp_lava_payment_methods,
    )
    from bot import miniapp as miniapp_module

    service = SimpleNamespace(
        enabled=True,
        create_invoice=AsyncMock(return_value={"ok": True}),
        extract_invoice_id=lambda _result: "private-invoice-id",
        extract_payment_url=lambda _result: "https://gate.lava.top/pay/private-invoice-id",
    )
    miniapp_module = _configure_lava_miniapp_route(monkeypatch, service)
    install_miniapp_lava_payment_methods()
    caplog.set_level(logging.INFO)

    response = await miniapp_module.miniapp_create_payment(
        _FakeMiniAppRequest(
            {
                "provider": "lava_card",
                "package_id": "start",
                "customer_email": "buyer@gmail.com",
                "init_data": "synthetic",
            }
        )
    )
    payload = json.loads(response.text)

    assert response.status == 200
    assert payload["ok"] is True
    assert payload["request_id"]
    service.create_invoice.assert_awaited_once()
    assert service.create_invoice.await_args.kwargs["payment_method"] == "CARD"
    miniapp_module.create_transaction.assert_awaited_once()
    assert "validation_ms=" in caplog.text
    assert "provider_ms=" in caplog.text
    assert "order_persist_ms=" in caplog.text
    assert "private-invoice-id" not in caplog.text
    assert "buyer@gmail.com" not in caplog.text
    assert "123456" not in caplog.text
