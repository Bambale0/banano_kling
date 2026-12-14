"""Add explicit Lava methods and payment compatibility guards."""

from __future__ import annotations

import hashlib
from functools import wraps
from time import perf_counter
from typing import Any
from uuid import uuid4

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiohttp import web

from bot.payment_platform_policy import vk_payment_provider_denied
from bot.services.freekassa_service import (
    FREEKASSA_CARD_RUB_METHOD_ID,
    FREEKASSA_SBP_METHOD_ID,
    freekassa_service,
)
from bot.services.lava_service import normalize_lava_customer_email
from bot.tribute_config import TRIBUTE_PACKAGE_LINKS


_LAVA_MINIAPP_METHODS = {
    "lava_card": ("rub", None, "CARD"),
    "lava_sbp": ("rub", "PAY2ME", "SBP"),
    "lava_foreign": ("foreign", None, None),
    "lava_foreign_card": ("foreign", "UNLIMIT", "CARD"),
    "lava_foreign_paypal": ("foreign", "PAYPAL", None),
}
_FREEKASSA_MINIAPP_METHODS = {
    "freekassa_card": FREEKASSA_CARD_RUB_METHOD_ID,
    "freekassa_sbp": FREEKASSA_SBP_METHOD_ID,
}


def _payment_error_message(result: Any, *, default: str = "Failed to create payment") -> str:
    if isinstance(result, str) and result.strip():
        return result.strip()
    if isinstance(result, dict):
        for key in ("error", "message", "Message", "raw"):
            value = result.get(key)
            message = _payment_error_message(value, default="")
            if message:
                return message
    return default


def _decorate_text_payment_options(
    markup: InlineKeyboardMarkup,
    package_id: str,
) -> InlineKeyboardMarkup:
    """Keep Lava at the top, KASSA as reserve, Tribute after domestic options."""

    tribute_url = TRIBUTE_PACKAGE_LINKS.get(str(package_id))
    if not tribute_url:
        return markup

    reserve_label = "🌍 Зарубежная / СНГ"
    rows: list[list[InlineKeyboardButton]] = []
    for row in markup.inline_keyboard:
        if any(button.text == reserve_label for button in row):
            continue
        rows.append(list(row))

    reserve_row = [InlineKeyboardButton(text=reserve_label, url=tribute_url)]
    domestic_callbacks = {
        f"buy_lava_card_{package_id}",
        f"buy_lava_sbp_{package_id}",
        f"buy_lava_{package_id}",
        f"freekassa_card_{package_id}",
        f"freekassa_sbp_{package_id}",
        f"buy_freekassa_{package_id}",
    }
    domestic_indexes = [
        index
        for index, row in enumerate(rows)
        if any(button.callback_data in domestic_callbacks for button in row)
    ]
    # Never jump ahead of Lava.top. Fall back to first when no domestic
    # providers are enabled; preserve all remaining methods and callbacks.
    rows.insert(max(domestic_indexes) + 1 if domestic_indexes else 0, reserve_row)
    return InlineKeyboardMarkup(inline_keyboard=rows)

def _install_freekassa_reserve_button() -> None:
    """Preserve optional KASSA reserve and the international Tribute link."""

    from bot.handlers import lava_checkout as lava_checkout_module

    current_keyboard = lava_checkout_module._payment_options_keyboard
    if getattr(current_keyboard, "_freekassa_reserve_compat", False):
        return

    @wraps(current_keyboard)
    def payment_options_with_reserves(*args: Any, **kwargs: Any):
        package_id = str(args[0] if args else kwargs.get("package_id") or "")
        kwargs["freekassa"] = bool(freekassa_service.api_enabled)
        markup = current_keyboard(*args, **kwargs)
        return _decorate_text_payment_options(markup, package_id)

    payment_options_with_reserves._freekassa_reserve_compat = True
    lava_checkout_module._payment_options_keyboard = payment_options_with_reserves


def _install_freekassa_package_flag(miniapp_module: Any) -> None:
    """Expose only a boolean availability flag to the Mini App bootstrap."""

    current_payload = miniapp_module._payment_package_payload
    if getattr(current_payload, "_freekassa_reserve_compat", False):
        return

    @wraps(current_payload)
    def payment_package_with_freekassa(package: dict[str, Any]) -> dict[str, Any]:
        payload = current_payload(package)
        payload["freekassa_enabled"] = bool(freekassa_service.api_enabled)
        return payload

    payment_package_with_freekassa._freekassa_reserve_compat = True
    miniapp_module._payment_package_payload = payment_package_with_freekassa


async def _create_freekassa_miniapp_checkout(
    request: web.Request,
    body: dict[str, Any],
    raw_provider: str,
    payment_system_id: int,
    miniapp_module: Any,
) -> web.Response:
    """Create our pending order and return the signed local FreeKassa checkout."""

    if not freekassa_service.api_enabled:
        return web.json_response(
            {"ok": False, "error": "KASSA временно недоступна"}, status=503
        )

    package_id = body.get("package_id")
    if not package_id:
        return web.json_response(
            {"ok": False, "error": "package_id is required"}, status=400
        )

    telegram_id, ctx = await miniapp_module._get_user_context(
        request.app,
        body.get("init_data", ""),
        body.get("start_param_fallback"),
    )
    provider_denied = vk_payment_provider_denied(ctx, raw_provider)
    if provider_denied is not None:
        return provider_denied
    user = ctx["user"]
    package = miniapp_module.preset_manager.get_package(package_id)
    if not package:
        return web.json_response(
            {"ok": False, "error": "Package not found"}, status=404
        )

    promo_code = body.get("promo_code")
    promo = (
        await miniapp_module.get_promo_code_by_code(promo_code, active_only=True)
        if promo_code
        else None
    )
    promo_bonus = (
        miniapp_module.get_promo_bonus_for_credits(package["credits"]) if promo else 0
    )
    total_credits = miniapp_module.total_package_credits(package, promo_bonus)
    order_id = miniapp_module._new_miniapp_order_id(telegram_id, str(package_id))

    created = await miniapp_module.create_transaction(
        order_id=order_id,
        user_id=user.id,
        payment_id=order_id,
        provider="freekassa",
        credits=total_credits,
        amount_rub=float(package["price_rub"]),
        status="pending",
        promo_code_id=promo.id if promo and promo_bonus > 0 else None,
        promo_code=promo.code if promo and promo_bonus > 0 else None,
        promo_bonus_credits=promo_bonus,
    )
    if not created:
        return web.json_response(
            {"ok": False, "error": "Не удалось сохранить платёж. Попробуйте ещё раз."},
            status=500,
        )

    # Import lazily: this compatibility module is imported before all payment
    # routers, while the checkout handler itself is fully initialized before
    # install_miniapp_lava_payment_methods() is called.
    from bot.handlers.freekassa_payments import _checkout_url

    payment_url = _checkout_url(order_id, payment_system_id)
    return web.json_response(
        {
            "ok": True,
            "provider": raw_provider,
            "order_id": order_id,
            "payment_id": order_id,
            "payment_url": payment_url,
            "credits": total_credits,
            "promo_bonus_credits": promo_bonus,
            "promo_code": promo.code if promo and promo_bonus > 0 else "",
        }
    )


def install_miniapp_lava_payment_methods() -> None:
    """Handle exact Lava payment methods while retaining configured KASSA reserve."""

    import bot.miniapp as miniapp_module

    _install_freekassa_reserve_button()
    _install_freekassa_package_flag(miniapp_module)

    if getattr(miniapp_module, "_lava_payment_methods_compat_installed", False):
        return

    current_create_payment = miniapp_module.miniapp_create_payment

    @wraps(current_create_payment)
    async def create_payment_with_explicit_lava_method(request: web.Request) -> web.Response:
        request_started = perf_counter()
        request_id = uuid4().hex
        raw_provider = ""
        stage = "request_parse"
        order_ref = "-"
        package_label = "unknown"
        payment_method_label = "unknown"
        validation_ms = 0.0
        provider_ms = 0.0
        order_persist_ms = 0.0

        def log_checkout(level: str, code: str, status: int) -> None:
            logger = getattr(miniapp_module.logger, level)
            logger(
                "Mini App Lava checkout request_id=%s order_ref=%s provider=lava "
                "method=%s package_id=%s stage=%s code=%s status=%s "
                "validation_ms=%.1f provider_ms=%.1f order_persist_ms=%.1f total_ms=%.1f",
                request_id,
                order_ref,
                payment_method_label,
                package_label,
                stage,
                code,
                status,
                validation_ms,
                provider_ms,
                order_persist_ms,
                (perf_counter() - request_started) * 1000,
            )

        def error_response(message: str, code: str, status: int) -> web.Response:
            log_checkout("warning", code, status)
            return web.json_response(
                {
                    "ok": False,
                    "error": message,
                    "code": code,
                    "request_id": request_id,
                },
                status=status,
            )

        try:
            body = await request.json()
            raw_provider = str(body.get("provider") or "telegram_stars").strip().lower()

            # Guard before dispatching to any explicit/legacy provider. For the
            # Lava path, reuse this validated context instead of authenticating twice.
            telegram_id, payment_ctx = await miniapp_module._get_user_context(
                request.app,
                body.get("init_data", ""),
                body.get("start_param_fallback"),
            )
            denied = vk_payment_provider_denied(payment_ctx, raw_provider)
            if denied is not None:
                return denied

            freekassa_method = _FREEKASSA_MINIAPP_METHODS.get(raw_provider)
            if freekassa_method is not None:
                return await _create_freekassa_miniapp_checkout(
                    request,
                    body,
                    raw_provider,
                    freekassa_method,
                    miniapp_module,
                )

            lava_method = _LAVA_MINIAPP_METHODS.get(raw_provider)
            if not lava_method:
                return await current_create_payment(request)
            offer_kind, payment_provider, payment_method = lava_method
            payment_method_label = payment_method or offer_kind

            stage = "package_validation"
            package_id = body.get("package_id")
            if not package_id:
                validation_ms = (perf_counter() - request_started) * 1000
                return error_response("Не выбран пакет пополнения.", "package_required", 400)

            package = miniapp_module.preset_manager.get_package(package_id)
            if not package:
                validation_ms = (perf_counter() - request_started) * 1000
                return error_response("Выбранный пакет недоступен.", "package_not_found", 404)
            package_label = str(package.get("id") or package_id)[:64]

            if not miniapp_module.lava_service.enabled:
                validation_ms = (perf_counter() - request_started) * 1000
                return error_response(
                    "Провайдер оплаты временно недоступен.",
                    "payment_provider_unavailable",
                    503,
                )

            if offer_kind == "foreign":
                offer_id, lava_currency = (
                    miniapp_module._miniapp_package_lava_foreign_offer_config(package)
                )
            else:
                offer_id, lava_currency = miniapp_module._miniapp_package_lava_offer_config(
                    package
                )
            if not offer_id:
                validation_ms = (perf_counter() - request_started) * 1000
                return error_response(
                    "Этот способ оплаты временно недоступен.",
                    "payment_offer_not_configured",
                    503,
                )

            user = payment_ctx["user"]
            order_id = miniapp_module._new_miniapp_order_id(telegram_id, str(package_id))
            order_ref = hashlib.sha256(order_id.encode("utf-8")).hexdigest()[:12]
            promo_code = body.get("promo_code")
            promo = (
                await miniapp_module.get_promo_code_by_code(promo_code, active_only=True)
                if promo_code
                else None
            )
            promo_bonus = (
                miniapp_module.get_promo_bonus_for_credits(package["credits"])
                if promo
                else 0
            )
            total_credits = miniapp_module.total_package_credits(package, promo_bonus)

            stage = "email_validation"
            raw_customer_email = str(body.get("customer_email") or "").strip()
            customer_email = normalize_lava_customer_email(raw_customer_email)
            if not customer_email:
                validation_ms = (perf_counter() - request_started) * 1000
                code = "customer_email_required" if not raw_customer_email else "customer_email_invalid"
                return error_response(
                    "Укажите действующий email для получения чека.",
                    code,
                    400,
                )

            validation_ms = (perf_counter() - request_started) * 1000
            stage = "provider"
            provider_started = perf_counter()
            result = await miniapp_module.lava_service.create_invoice(
                email=customer_email,
                offer_id=offer_id,
                currency=lava_currency,
                payment_provider=payment_provider,
                payment_method=payment_method,
                buyer_language="RU",
                _allow_amount_fallback=False,
                client_utm={
                    "telegram_id": str(telegram_id),
                    "order_id": order_id,
                    "package_id": str(package_id),
                    "payment_mode": offer_kind,
                    "requested_payment_method": payment_method or offer_kind,
                },
            )
            provider_ms = (perf_counter() - provider_started) * 1000

            if not result or not result.get("ok"):
                unavailable = miniapp_module._lava_unavailable_response(result)
                if unavailable is not None:
                    return error_response(
                        "Провайдер оплаты временно недоступен.",
                        "payment_provider_unavailable",
                        unavailable.status,
                    )
                provider_status = (
                    int(result.get("status") or 0) if isinstance(result, dict) else 0
                )
                if provider_status in {400, 404, 422}:
                    return error_response(
                        "Провайдер отклонил запрос на создание счёта. "
                        "Проверьте способ оплаты и попробуйте снова.",
                        "payment_provider_rejected",
                        400,
                    )
                return error_response(
                    "Не удалось связаться с провайдером оплаты. Попробуйте позже.",
                    "payment_provider_error",
                    502,
                )

            payment_id = miniapp_module.lava_service.extract_invoice_id(result)
            payment_url = miniapp_module.lava_service.extract_payment_url(result)
            if not payment_id or not payment_url:
                return error_response(
                    "Провайдер не вернул ссылку на оплату. Попробуйте позже.",
                    "payment_provider_invalid_response",
                    502,
                )

            stage = "order_persist"
            order_persist_started = perf_counter()
            try:
                from bot.handlers.miniapp_regression_safety import _save_payment_email

                customer_email = await _save_payment_email(telegram_id, customer_email)
            except Exception as exc:
                miniapp_module.logger.warning(
                    "Mini App Lava payment email persistence failed "
                    "request_id=%s error_class=%s",
                    request_id,
                    type(exc).__name__,
                )

            try:
                created = await miniapp_module.create_transaction(
                    order_id=order_id,
                    user_id=user.id,
                    payment_id=payment_id,
                    provider="lava",
                    credits=total_credits,
                    amount_rub=float(package["price_rub"]),
                    status="pending",
                    promo_code_id=promo.id if promo and promo_bonus > 0 else None,
                    promo_code=promo.code if promo and promo_bonus > 0 else None,
                    promo_bonus_credits=promo_bonus,
                )
            except Exception as exc:
                order_persist_ms = (perf_counter() - order_persist_started) * 1000
                miniapp_module.logger.error(
                    "Mini App Lava checkout order persistence raised "
                    "request_id=%s order_ref=%s error_class=%s",
                    request_id,
                    order_ref,
                    type(exc).__name__,
                )
                return error_response(
                    "Не удалось подтвердить сохранение заказа. "
                    "Не создавайте повторную оплату; попробуйте позже.",
                    "payment_order_persist_failed",
                    503,
                )
            order_persist_ms = (perf_counter() - order_persist_started) * 1000
            if not created:
                miniapp_module.logger.error(
                    "Mini App Lava checkout order persistence returned false "
                    "request_id=%s order_ref=%s",
                    request_id,
                    order_ref,
                )
                return error_response(
                    "Не удалось подтвердить сохранение заказа. "
                    "Не создавайте повторную оплату; попробуйте позже.",
                    "payment_order_persist_failed",
                    503,
                )

            log_checkout("info", "payment_created", 200)
            return web.json_response(
                {
                    "ok": True,
                    "provider": raw_provider,
                    "order_id": order_id,
                    "payment_id": payment_id,
                    "payment_url": payment_url,
                    "credits": total_credits,
                    "promo_bonus_credits": promo_bonus,
                    "promo_code": promo.code if promo and promo_bonus > 0 else "",
                    "request_id": request_id,
                }
            )
        except Exception as exc:
            if raw_provider in _LAVA_MINIAPP_METHODS:
                miniapp_module.logger.error(
                    "Mini App Lava checkout failed request_id=%s stage=%s error_class=%s",
                    request_id,
                    stage,
                    type(exc).__name__,
                )
                return web.json_response(
                    {
                        "ok": False,
                        "error": "Не удалось создать счёт. Попробуйте позже.",
                        "code": "payment_checkout_failed",
                        "request_id": request_id,
                    },
                    status=500,
                )
            return miniapp_module._miniapp_error_response(
                exc,
                log_message="Mini App explicit payment creation failed",
            )

    miniapp_module.miniapp_create_payment = create_payment_with_explicit_lava_method
    miniapp_module._lava_payment_methods_compat_installed = True
