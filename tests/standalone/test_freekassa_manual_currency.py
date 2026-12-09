from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot.handlers import freekassa_payments


@pytest.mark.parametrize(
    "provider_currency,should_complete",
    [(None, False), ("", False), ("USD", False), ("RUB", True)],
)
def test_manual_freekassa_check_requires_explicit_currency(
    monkeypatch, provider_currency, should_complete
):
    transaction = SimpleNamespace(
        provider="freekassa", status="pending", user_id=42, amount_rub=100, payment_id="synthetic-order"
    )
    callback = SimpleNamespace(
        data="check_freekassa_synthetic-order",
        from_user=SimpleNamespace(id=4242),
        bot=object(),
        message=object(),
        answer=AsyncMock(),
    )
    monkeypatch.setattr(
        freekassa_payments, "get_transaction_by_order",
        AsyncMock(return_value=transaction),
    )
    monkeypatch.setattr(
        freekassa_payments, "get_telegram_id_by_user_id",
        AsyncMock(return_value=4242),
    )
    monkeypatch.setattr(freekassa_payments.freekassa_service, "currency", "RUB")
    monkeypatch.setattr(
        freekassa_payments.freekassa_service, "get_payment",
        AsyncMock(return_value={
            "paid": True, "failed": False, "status": "paid",
            "amount": "100.00", "currency": provider_currency,
        }),
    )
    complete = AsyncMock(return_value={"ok": True, "already_completed": True})
    monkeypatch.setattr(freekassa_payments, "_complete_transaction", complete)

    asyncio.run(freekassa_payments.check_freekassa_payment(callback))

    if should_complete:
        complete.assert_awaited_once_with("synthetic-order", bot=callback.bot)
    else:
        complete.assert_not_awaited()
        callback.answer.assert_awaited_once_with(
            "Валюта платежа не совпала. Напишите в поддержку.", show_alert=True
        )
