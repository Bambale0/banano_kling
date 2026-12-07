"""Private Telegram admin access to the existing isolated IteroPay sandbox."""
from __future__ import annotations

import html
import json
import logging
import re
import secrets

from aiogram import F, Router, types
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.config import config
from bot.services.iteropay import missing_sandbox_settings
from bot.web_iteropay import is_sandbox_order, sandbox_checkout_enabled

logger = logging.getLogger(__name__)
router = Router()

MENU_PREFIX = "it_test_menu_"
CREATE_PREFIX = "it_test_create_"
STATUS_PREFIX = "it_test_status_"


def is_private_admin(callback: types.CallbackQuery) -> bool:
    return (
        getattr(callback, "from_user", None) is not None
        and config.is_admin(callback.from_user.id)
        and getattr(getattr(getattr(callback, "message", None), "chat", None), "type", None) == "private"
    )


async def _authorize(callback: types.CallbackQuery) -> bool:
    if is_private_admin(callback):
        return True
    await callback.answer("Недоступно.", show_alert=True)
    return False


def _back(builder, package_id=None):
    target = f"choose_pay_{package_id}" if package_id else "menu_topup"
    builder.button(text="◀️ Назад", callback_data=target)
    builder.adjust(1)
    return builder.as_markup()


@router.callback_query(F.data.startswith(MENU_PREFIX))
async def show_sandbox_checkout(callback: types.CallbackQuery):
    if not await _authorize(callback):
        return
    from bot.web_commerce import _priced_package

    package_id = callback.data.removeprefix(MENU_PREFIX)
    try:
        _, amount, credits, name = _priced_package(package_id)
    except (ValueError, KeyError, TypeError):
        await callback.answer("Пакет не найден.", show_alert=True)
        return
    builder = InlineKeyboardBuilder()
    text = (
        "🧪 <b>IteroPay · СБП (TEST)</b>\n\n"
        f"Пакет: {html.escape(name)}\n"
        f"Сумма: {amount // 100}.{amount % 100:02d} ₽\n"
        f"Тестовые бананы: {html.escape(credits)}\n\n"
        "Только sandbox. Реальный баланс не пополняется. Промокоды и партнёрские начисления не применяются. "
        "Статус проверяется напрямую через API IteroPay."
    )
    missing = missing_sandbox_settings()
    if not sandbox_checkout_enabled():
        text += "\n\nСоздание счетов отключено серверной настройкой."
    if missing:
        labels = {"KEY_ID": "API-ключ", "SIGNING_SECRET": "секрет подписи"}
        text += "\n\nНе настроено: " + ", ".join(labels[item] for item in missing) + "."
    if not missing and sandbox_checkout_enabled():
        # A nonce lives in the confirmation button, so double taps and Telegram
        # callback re-delivery cannot create distinct provider orders.
        confirm = f"{CREATE_PREFIX}{package_id}_{secrets.token_hex(8)}"
        if len(confirm.encode()) <= 64:
            builder.button(text="🧪 Создать тестовый счёт", callback_data=confirm)
        else:
            text += "\n\nНеподдерживаемый идентификатор пакета."
    await callback.answer()
    await callback.message.edit_text(text, reply_markup=_back(builder, package_id), parse_mode="HTML")


async def _render_result(callback, response, *, previous_order=None, package_id=None):
    data = json.loads(response.body)
    builder = InlineKeyboardBuilder()
    order_id = data.get("order_id") or previous_order
    if not data.get("ok"):
        text = "🧪 <b>IteroPay · СБП (TEST)</b>\n\n" + html.escape(str(data.get("error") or "Тестовый счёт недоступен."))
    else:
        status = data.get("status")
        labels = {"creating": "Создаётся", "pending": "Ожидает оплаты", "credited": "Тестовый баланс зачислен", "failed": "Отменён или истёк"}
        text = (
            "🧪 <b>IteroPay · СБП (TEST)</b>\n\n"
            f"Сумма: {html.escape(str(data.get('amount_rub', '')))} ₽\n"
            f"Статус: {html.escape(labels.get(status, 'Неизвестен'))}\n"
            "Реальный баланс не изменяется."
        )
        if status == "pending" and data.get("payment_url"):
            builder.button(text="🧪 Перейти к тестовой оплате", url=data["payment_url"])
        package_id = data.get("package_id") or package_id
    if isinstance(order_id, str) and is_sandbox_order(order_id):
        text += f"\n\nСчёт: <code>{order_id}</code>"
        if data.get("status") not in {"credited", "failed"}:
            builder.button(text="🔄 Проверить тестовую оплату", callback_data=STATUS_PREFIX + order_id)
    await callback.message.edit_text(text, reply_markup=_back(builder, package_id), parse_mode="HTML")


@router.callback_query(F.data.startswith(CREATE_PREFIX))
async def create_sandbox_checkout(callback: types.CallbackQuery):
    if not await _authorize(callback):
        return
    from bot.web_commerce import create_telegram_sandbox_payment

    package_id, sep, nonce = callback.data.removeprefix(CREATE_PREFIX).rpartition("_")
    if not sep or not package_id or not re.fullmatch(r"[a-f0-9]{16}", nonce):
        await callback.answer("Откройте меню оплаты заново.", show_alert=True)
        return
    await callback.answer()
    response = await create_telegram_sandbox_payment(callback.from_user.id, package_id, "tg-iteropay-" + nonce)
    logger.info("Telegram IteroPay sandbox create admin_id=%s http=%s", callback.from_user.id, response.status)
    await _render_result(callback, response, package_id=package_id)


@router.callback_query(F.data.startswith(STATUS_PREFIX))
async def check_sandbox_checkout(callback: types.CallbackQuery):
    if not await _authorize(callback):
        return
    from bot.web_commerce import telegram_sandbox_payment_status

    order_id = callback.data.removeprefix(STATUS_PREFIX)
    if not is_sandbox_order(order_id):
        await callback.answer("Счёт не найден.", show_alert=True)
        return
    await callback.answer()
    response = await telegram_sandbox_payment_status(callback.from_user.id, order_id)
    logger.info("Telegram IteroPay sandbox status admin_id=%s http=%s", callback.from_user.id, response.status)
    await _render_result(callback, response, previous_order=order_id if response.status != 404 else None)
