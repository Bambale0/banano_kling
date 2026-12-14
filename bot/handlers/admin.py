import asyncio
import csv
import html as html_utils
import io
import json
import logging
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

from aiogram import Bot, F, Router, types
from aiogram.exceptions import TelegramAPIError, TelegramEntityTooLarge
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile

from bot import db as db_backend
from bot.christmas_theme import (
    read_christmas_theme_enabled,
    set_christmas_theme_enabled,
)
from bot.config import config
from bot.database import (
    add_credits,
    approve_prompt,
    create_promo_code,
    deactivate_prompt,
    deduct_credits,
    export_users_for_admin,
    get_admin_finance_report,
    get_admin_partner_details,
    get_admin_partner_payment_report,
    get_admin_partner_stats,
    get_admin_promo_stats,
    get_admin_prompt_details,
    get_admin_prompt_stats,
    get_admin_prompts,
    get_admin_referral_burst_autobans,
    get_admin_stats,
    get_bot_setting,
    get_existing_user_stats,
    get_partner_withdrawal_request,
    get_pending_partner_withdrawals,
    get_promo_code_by_code,
    get_promo_code_by_id,
    get_promo_code_details,
    get_user_stats,
    is_channel_subscription_required,
    normalize_promo_code,
    reject_prompt,
    set_channel_subscription_required,
    set_maintenance_mode,
    set_promo_code_active,
    set_user_banned,
)
from bot.handlers import promo_admin
from bot.handlers.banana_resolution_pricing_compat import refresh_live_image_pricing
from bot.keyboards import (
    _mini_app_url_with_start_param,
    get_admin_keyboard,
    get_back_keyboard,
    get_main_menu_button_keyboard,
)
from bot.kling4_tariff import ADMIN_RATE_FIELDS, admin_rate_rows, update_admin_rate
from bot.services import happywan_admin, happywan_settings
from bot.services.admin_ai_service import (
    admin_ai_service,
    normalize_plan,
    summarize_plan_actions,
    validate_plan,
)
from bot.services.astro_pricing import (
    ASTRO_SERVICE_LABELS,
    get_astro_service_price,
    update_astro_service_price,
)
from bot.services.partner_approval_service import (
    count_pending_partner_applications,
    get_pending_partner_applications,
)
from bot.services.preset_manager import preset_manager
from bot.services.subscription_service import (
    REQUIRED_CHANNEL_USERNAME,
    clear_required_subscription_cache,
)
from bot.states import AdminStates

logger = logging.getLogger(__name__)
router = Router()
router.include_router(promo_admin.router)
PRICE_PATH = Path(config.PRICE_PATH)
BROADCAST_MESSAGE_LIMIT = 4096
BROADCAST_PHOTO_CAPTION_LIMIT = 1024
ADMIN_FINANCE_PREVIEW_LIMIT = 25
ADMIN_FINANCE_XLS_LIMIT = 5000
ADMIN_FINANCE_XLS_FALLBACK_LIMIT = 1000
ADMIN_FINANCE_TELEGRAM_MAX_BYTES = 45 * 1024 * 1024
ADMIN_PARTNER_XLS_REFERRALS_LIMIT = 5000
ADMIN_PARTNER_XLS_PAYMENTS_LIMIT = 5000
ADMIN_PARTNER_XLS_FALLBACK_LIMIT = 1000
ADMIN_PROMPTS_PREVIEW_LIMIT = 10
ADMIN_PROMPT_TEXT_LIMIT = 1400


async def _safe_admin_edit(
    callback: types.CallbackQuery,
    text: str,
    *,
    reply_markup=None,
    parse_mode: str | None = "HTML",
    disable_web_page_preview: bool | None = None,
) -> None:
    message_kwargs = {
        "reply_markup": reply_markup,
        "parse_mode": parse_mode,
    }
    if disable_web_page_preview is not None:
        message_kwargs["disable_web_page_preview"] = disable_web_page_preview

    message = callback.message
    if message is not None:
        try:
            await message.edit_text(text, **message_kwargs)
            return
        except TelegramAPIError as exc:
            logger.warning(
                "Admin message edit failed for %s: %s",
                callback.data,
                exc,
            )
            try:
                await message.answer(text, **message_kwargs)
                return
            except TelegramAPIError as send_exc:
                logger.warning(
                    "Admin fallback answer failed for %s: %s",
                    callback.data,
                    send_exc,
                )

    await callback.bot.send_message(
        chat_id=callback.from_user.id,
        text=text,
        **message_kwargs,
    )

ADMIN_PROMPT_STATUS_TITLES = {
    "all": "Все промпты",
    "pending": "На проверке",
    "approved": "Опубликованные",
    "rejected": "Отклонённые",
    "deactivated": "Скрытые",
}
ADMIN_PROMPT_STATUS_BADGES = {
    "pending": "🕒",
    "approved": "✅",
    "rejected": "🚫",
    "deactivated": "🗄",
}
ADMIN_FINANCE_LONG_CELL_LIMITS = {
    "prompt": 1200,
    "request_data": 1500,
    "requisites": 1200,
    "result_url": 800,
}
ADMIN_AI_MEMORY_LIMIT = 8
ADMIN_AI_RESULT_PREVIEW_LIMIT = 1200
ADMIN_AI_MESSAGE_LIMIT = 3900
ADMIN_AI_LOG_PATHS = (
    Path("logs/bot.log"),
    Path("logs/bot_output.log"),
    Path("logs/watchdog.log"),
)

ADMIN_FINANCE_SECTION_ORDER = [
    "topups",
    "deductions",
    "referrals_l1",
    "referrals_l2",
    "partner_commissions",
    "withdrawals",
]
ADMIN_FINANCE_SECTION_TITLES = {
    "topups": "Пополнения",
    "deductions": "Списания",
    "referrals_l1": "Рефералы 1 линии",
    "referrals_l2": "Рефералы 2 линии",
    "partner_commissions": "Партнёрские начисления",
    "withdrawals": "Выводы партнёров",
}


def _format_admin_panel_text(stats: dict, subscription_required: bool) -> str:
    subscription_status = "включена" if subscription_required else "выключена"
    return f"""
🔧 <b>Админ-панель</b>

📊 <b>Статистика:</b>
• Пользователей: <code>{stats['total_users']}</code>
• Генераций: <code>{stats['total_generations']}</code>
• Транзакций: <code>{stats['total_transactions']}</code>
• Выручка: <code>{stats['total_revenue']:.0f}</code> ₽
• Подписка на @{REQUIRED_CHANNEL_USERNAME}: <b>{subscription_status}</b>

Выберите действие:
"""
ADMIN_FINANCE_COLUMNS = {
    "topups": [
        ("id", "ID"),
        ("created_at", "Дата"),
        ("telegram_id", "Telegram ID"),
        ("user_db_id", "User DB ID"),
        ("credits", "Бананы"),
        ("promo_bonus_credits", "Промо бонус, 🍌"),
        ("promo_code", "Промокод"),
        ("promo_partner_name", "Промо партнёр"),
        ("promo_partner_telegram_id", "Промо партнёр Telegram ID"),
        ("amount_rub", "Сумма, ₽"),
        ("status", "Статус"),
        ("provider", "Провайдер"),
        ("order_id", "Order ID"),
        ("payment_id", "Payment ID"),
        ("user_balance", "Баланс после/текущий"),
        ("referrer_telegram_id", "Реферер Telegram ID"),
        ("referrer_code", "Код реферера"),
        ("referral_code", "Код пользователя"),
    ],
    "deductions": [
        ("source", "Источник"),
        ("id", "ID"),
        ("created_at", "Дата"),
        ("telegram_id", "Telegram ID"),
        ("user_db_id", "User DB ID"),
        ("cost", "Списано, 🍌"),
        ("status", "Статус"),
        ("task_id", "Task/Job ID"),
        ("type", "Тип"),
        ("preset_id", "Preset"),
        ("model", "Модель"),
        ("duration", "Длительность"),
        ("aspect_ratio", "Формат"),
        ("results_count", "Результатов"),
        ("prompt", "Промпт"),
        ("result_url", "Результат"),
        ("request_data", "Request data"),
        ("completed_at", "Завершено"),
        ("updated_at", "Обновлено"),
        ("user_balance", "Текущий баланс"),
        ("referrer_telegram_id", "Реферер Telegram ID"),
        ("referrer_code", "Код реферера"),
    ],
    "referrals_l1": [
        ("id", "Referral ID"),
        ("referral_created_at", "Дата привязки"),
        ("referrer_telegram_id", "Партнёр L1 Telegram ID"),
        ("referrer_user_id", "Партнёр L1 DB ID"),
        ("referrer_code", "Код партнёра"),
        ("referrer_tier", "Тир партнёра"),
        ("referrer_balance_rub", "Баланс партнёра, ₽"),
        ("referrer_total_revenue_rub", "Оборот партнёра, ₽"),
        ("referred_telegram_id", "Реферал Telegram ID"),
        ("referred_user_id", "Реферал DB ID"),
        ("referred_code", "Код реферала"),
        ("referred_created_at", "Дата регистрации"),
        ("referred_balance", "Баланс реферала"),
        ("referred_has_paid", "Оплачивал"),
        ("payments_count", "Оплат"),
        ("paid_rub", "Оплачено, ₽"),
        ("paid_credits", "Куплено 🍌"),
        ("last_payment_at", "Последняя оплата"),
        ("subrefs_count", "Рефералов 2 линии"),
        ("bonus_credits", "Бонус пригласившему, 🍌"),
    ],
    "referrals_l2": [
        ("root_partner_telegram_id", "Корневой партнёр Telegram ID"),
        ("root_partner_user_id", "Корневой партнёр DB ID"),
        ("root_partner_code", "Код корневого партнёра"),
        ("root_partner_tier", "Тир корневого партнёра"),
        ("line1_telegram_id", "Партнёр 1 линии Telegram ID"),
        ("line1_user_id", "Партнёр 1 линии DB ID"),
        ("line1_code", "Код партнёра 1 линии"),
        ("line1_created_at", "Дата регистрации 1 линии"),
        ("line2_telegram_id", "Реферал 2 линии Telegram ID"),
        ("line2_user_id", "Реферал 2 линии DB ID"),
        ("line2_code", "Код реферала 2 линии"),
        ("line2_created_at", "Дата регистрации 2 линии"),
        ("line2_balance", "Баланс 2 линии"),
        ("line2_has_paid", "Оплачивал"),
        ("referral_created_at", "Дата привязки"),
        ("payments_count", "Оплат"),
        ("paid_rub", "Оплачено, ₽"),
        ("paid_credits", "Куплено 🍌"),
        ("last_payment_at", "Последняя оплата"),
        ("bonus_credits", "Бонус, 🍌"),
    ],
    "partner_commissions": [
        ("transaction_id", "Transaction ID"),
        ("created_at", "Дата оплаты"),
        ("order_id", "Order ID"),
        ("provider", "Провайдер"),
        ("payer_telegram_id", "Плательщик Telegram ID"),
        ("payer_user_id", "Плательщик DB ID"),
        ("payer_code", "Код плательщика"),
        ("credits", "Куплено 🍌"),
        ("amount_rub", "Сумма оплаты, ₽"),
        ("level1_partner_telegram_id", "Партнёр L1 Telegram ID"),
        ("level1_partner_user_id", "Партнёр L1 DB ID"),
        ("level1_partner_code", "Код партнёра L1"),
        ("level1_partner_tier", "Тир партнёра L1"),
        ("level1_percent", "Процент L1"),
        ("level1_commission_rub", "Начисление L1, ₽"),
        ("level1_commission_source", "Источник начисления L1"),
        ("level2_partner_telegram_id", "Партнёр L2 Telegram ID"),
        ("level2_partner_user_id", "Партнёр L2 DB ID"),
        ("level2_partner_code", "Код партнёра L2"),
        ("level2_partner_tier", "Тир партнёра L2"),
        ("level2_percent", "Процент L2"),
        ("level2_commission_rub", "Начисление L2, ₽"),
        ("level2_commission_source", "Источник начисления L2"),
    ],
    "withdrawals": [
        ("id", "ID заявки"),
        ("created_at", "Создана"),
        ("updated_at", "Обновлена"),
        ("telegram_id", "Telegram ID"),
        ("user_db_id", "User DB ID"),
        ("amount_rub", "Сумма, ₽"),
        ("status", "Статус"),
        ("method", "Метод"),
        ("requisites", "Реквизиты"),
        ("current_balance_rub", "Текущий баланс, ₽"),
        ("withdrawn_rub", "Выведено всего, ₽"),
        ("total_revenue_rub", "Партнёрский оборот, ₽"),
    ],
}
ADMIN_PARTNER_REFERRAL_XLS_COLUMNS = [
    ("telegram_id", "Реферал Telegram ID"),
    ("created_at", "Дата регистрации"),
    ("referral_created_at", "Дата привязки"),
    ("has_paid", "Платил"),
    ("payments_count", "Оплат после привязки"),
    ("spent_rub", "Сумма оплат после привязки, ₽"),
    ("credits", "Текущий баланс, 🍌"),
    ("subrefs_count", "Рефералов 2 уровня"),
]
ADMIN_PARTNER_PAYMENT_XLS_COLUMNS = [
    ("transaction_id", "Transaction ID"),
    ("created_at", "Дата оплаты"),
    ("referred_telegram_id", "Реферал Telegram ID"),
    ("referred_user_id", "Реферал DB ID"),
    ("referred_code", "Код реферала"),
    ("referral_created_at", "Дата привязки"),
    ("amount_rub", "Сумма, ₽"),
    ("credits", "Куплено 🍌"),
    ("provider", "Провайдер"),
    ("order_id", "Order ID"),
    ("payment_id", "Payment ID"),
]


def _broadcast_confirm_keyboard() -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup(
        inline_keyboard=[
            [
                types.InlineKeyboardButton(
                    text="✅ Отправить", callback_data="admin_broadcast_confirm"
                ),
                types.InlineKeyboardButton(text="❌ Отмена", callback_data="admin_back"),
            ]
        ]
    )


def _admin_ai_keyboard() -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup(
        inline_keyboard=[
            [types.InlineKeyboardButton(text="📘 Инструкция", callback_data="admin_ai_help")],
            [types.InlineKeyboardButton(text="🔙 Админ-панель", callback_data="admin_back")],
            [types.InlineKeyboardButton(text="🏠 Домой", callback_data="back_main")],
        ]
    )


def _admin_ai_confirm_keyboard() -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup(
        inline_keyboard=[
            [
                types.InlineKeyboardButton(
                    text="✅ Выполнить", callback_data="admin_ai_confirm"
                ),
                types.InlineKeyboardButton(
                    text="❌ Отмена", callback_data="admin_ai_cancel"
                ),
            ],
            [types.InlineKeyboardButton(text="🔙 Админ-панель", callback_data="admin_back")],
        ]
    )


def _admin_price_menu_keyboard() -> types.InlineKeyboardMarkup:
    higgs_rows = [[types.InlineKeyboardButton(
        text="🌀 Higgsfield Genjutsu — тарифы и настройки",
        web_app=types.WebAppInfo(url=_mini_app_url_with_start_param("genjutsu_admin")),
    )]] if config.mini_app_url else []
    return types.InlineKeyboardMarkup(
        inline_keyboard=higgs_rows + [
            [
                types.InlineKeyboardButton(
                    text="📦 Пакеты пополнения", callback_data="admin_prices_packages"
                )
            ],
            [
                types.InlineKeyboardButton(
                    text="🖼 Цены фото", callback_data="admin_prices_images"
                ),
                types.InlineKeyboardButton(
                    text="🎬 Цены видео", callback_data="admin_prices_videos"
                ),
            ],
                        [
                types.InlineKeyboardButton(
                    text="🤝 Обмен партнёров", callback_data="admin_prices_partner_exchange"
                )
            ],
            [
                types.InlineKeyboardButton(
                    text="🎞 Видео-промпт", callback_data="admin_prices_video_prompt"
                )
            ],
            [types.InlineKeyboardButton(
                text="🪐 Astro — тарифы", callback_data="admin_prices_astro"
            )],
            [types.InlineKeyboardButton(
                text="🎬 Тариф креатора", callback_data="admin_creator_tariff"
            )],
            [types.InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")],
        ]
    )


def _admin_astro_prices_keyboard() -> types.InlineKeyboardMarkup:
    """All seven Astro service prices, without implying enabled user billing."""
    config = preset_manager.get_price_config()
    rows = []
    for service_id, title in ASTRO_SERVICE_LABELS.items():
        price = get_astro_service_price(config, service_id)
        label = f"{title} — {price:g}🍌" if price is not None else f"{title} — не настроена"
        rows.append([types.InlineKeyboardButton(
            text=label, callback_data=f"admin_price_astro_{service_id}",
        )])
    rows.append([types.InlineKeyboardButton(
        text="🔙 К разделам", callback_data="admin_prices",
    )])
    return types.InlineKeyboardMarkup(inline_keyboard=rows)


def _promo_rules_lines(bonus_by_credits: dict | None = None) -> list[str]:
    items = bonus_by_credits or {25: 5, 50: 10, 100: 15, 200: 20, 500: 50}
    return [
        f"• <code>{credits}</code>🍌 → +<code>{bonus}</code>🍌"
        for credits, bonus in sorted(
            ((int(credits), int(bonus)) for credits, bonus in items.items()),
            key=lambda item: item[0],
        )
    ]


def _admin_promocodes_keyboard(promocodes: list[dict]) -> types.InlineKeyboardMarkup:
    rows: list[list[types.InlineKeyboardButton]] = [
        [
            types.InlineKeyboardButton(
                text="➕ Создать промокод", callback_data="admin_promo_create"
            )
        ],
        [
            types.InlineKeyboardButton(
                text="🔎 Найти по коду", callback_data="admin_promo_lookup"
            ),
            types.InlineKeyboardButton(
                text="🔄 Обновить", callback_data="admin_promocodes"
            ),
        ],
    ]

    for promo in promocodes[:10]:
        status = "✅" if promo.get("is_active") else "⏸"
        code = str(promo.get("code") or "")
        usage = int(promo.get("usage_count") or 0)
        bonus = int(promo.get("total_bonus_credits") or 0)
        rows.append(
            [
                types.InlineKeyboardButton(
                    text=f"{status} {code} • {usage} оплат • +{bonus}🍌",
                    callback_data=f"admin_promo_view_{promo['id']}",
                )
            ]
        )

    rows.append([types.InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")])
    return types.InlineKeyboardMarkup(inline_keyboard=rows)


def _admin_promo_detail_keyboard(promo: dict) -> types.InlineKeyboardMarkup:
    promo_id = int(promo["id"])
    is_active = bool(promo.get("is_active"))
    toggle_text = "⏸ Выключить" if is_active else "▶️ Включить"
    return types.InlineKeyboardMarkup(
        inline_keyboard=[
            [
                types.InlineKeyboardButton(
                    text=toggle_text, callback_data=f"admin_promo_toggle_{promo_id}"
                )
            ],
            [
                types.InlineKeyboardButton(
                    text="🔄 Обновить", callback_data=f"admin_promo_view_{promo_id}"
                )
            ],
            [
                types.InlineKeyboardButton(
                    text="🔙 К промокодам", callback_data="admin_promocodes"
                )
            ],
        ]
    )


def _admin_finance_keyboard() -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup(
        inline_keyboard=[
            [
                types.InlineKeyboardButton(
                    text="📥 Пополнения", callback_data="admin_finance_topups"
                ),
                types.InlineKeyboardButton(
                    text="🍌 Списания", callback_data="admin_finance_deductions"
                ),
            ],
            [
                types.InlineKeyboardButton(
                    text="🤝 1 линия", callback_data="admin_finance_referrals_l1"
                ),
                types.InlineKeyboardButton(
                    text="🧬 2 линия", callback_data="admin_finance_referrals_l2"
                ),
            ],
            [
                types.InlineKeyboardButton(
                    text="💰 Начисления",
                    callback_data="admin_finance_partner_commissions",
                ),
                types.InlineKeyboardButton(
                    text="🏦 Выводы", callback_data="admin_finance_withdrawals"
                ),
            ],
            [
                types.InlineKeyboardButton(
                    text="📤 XLS весь отчёт", callback_data="admin_finance_xls_all"
                )
            ],
            [types.InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")],
        ]
    )


def _admin_finance_section_keyboard(section: str) -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup(
        inline_keyboard=[
            [
                types.InlineKeyboardButton(
                    text="📤 XLS раздела",
                    callback_data=f"admin_finance_xls_{section}",
                )
            ],
            [
                types.InlineKeyboardButton(
                    text="🔙 К отчёту", callback_data="admin_finance"
                ),
                types.InlineKeyboardButton(
                    text="🏠 Админка", callback_data="admin_back"
                ),
            ],
        ]
    )


def _admin_prompts_menu_keyboard(stats: dict) -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup(
        inline_keyboard=[
            [
                types.InlineKeyboardButton(
                    text=f"🕒 На проверке ({stats.get('pending', 0)})",
                    callback_data="admin_prompts_status_pending",
                ),
                types.InlineKeyboardButton(
                    text=f"✅ Опубликованные ({stats.get('approved', 0)})",
                    callback_data="admin_prompts_status_approved",
                ),
            ],
            [
                types.InlineKeyboardButton(
                    text=f"🚫 Отклонённые ({stats.get('rejected', 0)})",
                    callback_data="admin_prompts_status_rejected",
                ),
                types.InlineKeyboardButton(
                    text=f"🗄 Скрытые ({stats.get('deactivated', 0)})",
                    callback_data="admin_prompts_status_deactivated",
                ),
            ],
            [
                types.InlineKeyboardButton(
                    text=f"📚 Все ({stats.get('total', 0)})",
                    callback_data="admin_prompts_status_all",
                ),
                types.InlineKeyboardButton(
                    text="🔎 Открыть по ID", callback_data="admin_prompt_lookup"
                ),
            ],
            [types.InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")],
        ]
    )


def _admin_prompts_list_keyboard(
    status: str, prompts: list[dict], page: int, total: int
) -> types.InlineKeyboardMarkup:
    rows: list[list[types.InlineKeyboardButton]] = []
    for prompt in prompts[:ADMIN_PROMPTS_PREVIEW_LIMIT]:
        prompt_id = prompt.get("id")
        badge = ADMIN_PROMPT_STATUS_BADGES.get(str(prompt.get("status")), "•")
        title = _short(prompt.get("title") or prompt.get("prompt_text"), 34)
        rows.append(
            [
                types.InlineKeyboardButton(
                    text=f"{badge} #{prompt_id} • {title}",
                    callback_data=f"admin_prompt_view_{prompt_id}",
                )
            ]
        )

    nav_row: list[types.InlineKeyboardButton] = []
    if page > 1:
        nav_row.append(
            types.InlineKeyboardButton(
                text="◀️ Назад",
                callback_data=f"admin_prompts_status_{status}_{page - 1}",
            )
        )
    if page * ADMIN_PROMPTS_PREVIEW_LIMIT < total:
        nav_row.append(
            types.InlineKeyboardButton(
                text="Вперёд ▶️",
                callback_data=f"admin_prompts_status_{status}_{page + 1}",
            )
        )
    if nav_row:
        rows.append(nav_row)

    rows.extend(
        [
            [
                types.InlineKeyboardButton(
                    text="🔄 Обновить",
                    callback_data=f"admin_prompts_status_{status}_{page}",
                )
            ],
            [
                types.InlineKeyboardButton(
                    text="🔙 К промптам", callback_data="admin_prompts"
                ),
                types.InlineKeyboardButton(
                    text="🏠 Админка", callback_data="admin_back"
                ),
            ],
        ]
    )
    return types.InlineKeyboardMarkup(inline_keyboard=rows)


def _admin_prompt_detail_keyboard(prompt: dict) -> types.InlineKeyboardMarkup:
    prompt_id = int(prompt["id"])
    status = str(prompt.get("status") or "pending")
    rows: list[list[types.InlineKeyboardButton]] = []

    moderation_row: list[types.InlineKeyboardButton] = []
    if status != "approved":
        moderation_row.append(
            types.InlineKeyboardButton(
                text="✅ Опубликовать",
                callback_data=f"admin_prompt_approve_{prompt_id}",
            )
        )
    if status != "rejected":
        moderation_row.append(
            types.InlineKeyboardButton(
                text="🚫 Отклонить",
                callback_data=f"admin_prompt_reject_{prompt_id}",
            )
        )
    if moderation_row:
        rows.append(moderation_row)

    if status != "deactivated":
        rows.append(
            [
                types.InlineKeyboardButton(
                    text="🗄 Скрыть",
                    callback_data=f"admin_prompt_deactivate_{prompt_id}",
                )
            ]
        )

    rows.extend(
        [
            [
                types.InlineKeyboardButton(
                    text="🔄 Обновить",
                    callback_data=f"admin_prompt_view_{prompt_id}",
                )
            ],
            [
                types.InlineKeyboardButton(
                    text="🔙 К списку",
                    callback_data=f"admin_prompts_status_{status}",
                ),
                types.InlineKeyboardButton(
                    text="📚 Промпты", callback_data="admin_prompts"
                ),
            ],
        ]
    )
    return types.InlineKeyboardMarkup(inline_keyboard=rows)


def _admin_partners_keyboard(top_partners: list[dict]) -> types.InlineKeyboardMarkup:
    rows: list[list[types.InlineKeyboardButton]] = [
        [
            types.InlineKeyboardButton(
                text="💯 Проценты партнёров",
                callback_data="admin_partner_rates",
            )
        ],
        [
            types.InlineKeyboardButton(
                text="🗂 История заявок",
                callback_data="admin_partner_applications",
            )
        ],
        [
            types.InlineKeyboardButton(
                text="💸 Заявки на вывод",
                callback_data="admin_partner_withdrawals",
            )
        ],
        [
            types.InlineKeyboardButton(
                text="🚨 Burst autobans",
                callback_data="admin_partner_burst_autobans",
            )
        ],
        [
            types.InlineKeyboardButton(
                text="🔎 Открыть по Telegram ID",
                callback_data="admin_partner_lookup",
            )
        ]
    ]

    for partner in top_partners[:8]:
        rows.append(
            [
                types.InlineKeyboardButton(
                    text=(
                        f"ID {partner['telegram_id']} • "
                        f"{partner['balance_rub']:.0f}₽ • "
                        f"{partner['level1_count']} реф."
                    ),
                    callback_data=f"admin_partner_view_{partner['telegram_id']}",
                )
            ]
        )

    rows.append([types.InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")])
    return types.InlineKeyboardMarkup(inline_keyboard=rows)


def _admin_partner_detail_keyboard(telegram_id: int) -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup(
        inline_keyboard=[
            [
                types.InlineKeyboardButton(
                    text="🔄 Обновить",
                    callback_data=f"admin_partner_view_{telegram_id}",
                ),
                types.InlineKeyboardButton(
                    text="📤 XLS по партнёру",
                    callback_data=f"admin_partner_xls_{telegram_id}",
                )
            ],
            [
                types.InlineKeyboardButton(
                    text="🔎 Открыть другого", callback_data="admin_partner_lookup"
                )
            ],
            [
                types.InlineKeyboardButton(
                    text="🔙 К партнёрам", callback_data="admin_partners"
                )
            ],
        ]
    )


def _admin_partner_burst_autobans_keyboard(items: list[dict]) -> types.InlineKeyboardMarkup:
    rows: list[list[types.InlineKeyboardButton]] = [
        [
            types.InlineKeyboardButton(
                text="🔄 Обновить",
                callback_data="admin_partner_burst_autobans",
            )
        ]
    ]

    for item in items[:10]:
        referrer_telegram_id = item.get("referrer_telegram_id")
        if not referrer_telegram_id:
            continue
        rows.append(
            [
                types.InlineKeyboardButton(
                    text=(
                        f"ID {referrer_telegram_id} • "
                        f"{item.get('referral_code') or '—'} • "
                        f"{'бан' if item.get('referrer_is_banned') else 'нет бана'}"
                    ),
                    callback_data=f"admin_partner_view_{referrer_telegram_id}",
                )
            ]
        )

    rows.append(
        [types.InlineKeyboardButton(text="🔙 К партнёрам", callback_data="admin_partners")]
    )
    return types.InlineKeyboardMarkup(inline_keyboard=rows)


def _admin_withdrawals_keyboard(withdrawals: list[dict]) -> types.InlineKeyboardMarkup:
    rows: list[list[types.InlineKeyboardButton]] = []
    for item in withdrawals[:12]:
        rows.append(
            [
                types.InlineKeyboardButton(
                    text=(
                        f"#{item['id']} • ID {item['telegram_id']} • "
                        f"{item['amount_rub']:.0f}₽"
                    ),
                    callback_data=f"admin_partner_withdrawal_{item['id']}",
                )
            ]
        )

    rows.append(
        [types.InlineKeyboardButton(text="🔄 Обновить", callback_data="admin_partner_withdrawals")]
    )
    rows.append([types.InlineKeyboardButton(text="🔙 К партнёрам", callback_data="admin_partners")])
    return types.InlineKeyboardMarkup(inline_keyboard=rows)


def _admin_withdrawal_detail_keyboard(withdrawal_id: int) -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup(
        inline_keyboard=[
            [
                types.InlineKeyboardButton(
                    text="✅ Подтвердить",
                    callback_data=f"partner_withdraw_approve_{withdrawal_id}",
                ),
                types.InlineKeyboardButton(
                    text="❌ Отменить",
                    callback_data=f"partner_withdraw_cancel_{withdrawal_id}",
                ),
            ],
            [
                types.InlineKeyboardButton(
                    text="🔄 Обновить",
                    callback_data=f"admin_partner_withdrawal_{withdrawal_id}",
                )
            ],
            [
                types.InlineKeyboardButton(
                    text="🔙 К заявкам", callback_data="admin_partner_withdrawals"
                )
            ],
        ]
    )


def _partner_application_account_url(application: dict[str, Any]) -> str:
    username = str(application.get("username") or "").strip().lstrip("@")
    if username:
        return f"https://t.me/{username}"
    return f"tg://user?id={int(application['telegram_id'])}"


def _format_partner_application_display(application: dict[str, Any]) -> str:
    username = str(application.get("username") or "").strip().lstrip("@")
    full_name = " ".join(
        value
        for value in (
            str(application.get("first_name") or "").strip(),
            str(application.get("last_name") or "").strip(),
        )
        if value
    )
    if full_name and username:
        return f"{full_name} (@{username})"
    if full_name:
        return full_name
    if username:
        return f"@{username}"
    return "—"


ADMIN_PARTNER_APPLICATIONS_PAGE_SIZE = 20


def _format_admin_partner_applications_text(
    applications: list[dict],
    *,
    total_count: int,
    page: int,
    page_size: int = ADMIN_PARTNER_APPLICATIONS_PAGE_SIZE,
) -> str:
    start_number = page * page_size + 1
    end_number = min(page * page_size + len(applications), total_count)
    lines = [
        "🗂 <b>История заявок в партнёрскую программу</b>",
        "",
        f"Сохранено необработанных заявок: <code>{total_count}</code>",
        "Активация больше не требуется. Партнёрская программа доступна всем.",
        "",
    ]

    if not applications:
        lines.append("Необработанных исторических заявок нет.")
        return "\n".join(lines)

    lines.append(
        f"<b>История:</b> показаны <code>{start_number}-{end_number}</code>"
    )
    for index, application in enumerate(applications, start=1):
        display = html_utils.escape(_format_partner_application_display(application))
        account_url = html_utils.escape(
            _partner_application_account_url(application),
            quote=True,
        )
        source = html_utils.escape(str(application.get("source") or "—"))
        queue_number = page * page_size + index
        lines.append(
            f"{queue_number}. <a href=\"{account_url}\">{display}</a>\n"
            f"   ID: <code>{application.get('telegram_id') or '—'}</code> "
            f"• заявка <code>#{application.get('id') or '—'}</code>\n"
            f"   Подана: <code>{application.get('requested_at') or '—'}</code> "
            f"• источник: <code>{source}</code>"
        )

    return "\n".join(lines)


def _admin_partner_applications_keyboard(
    applications: list[dict],
    *,
    total_count: int,
    page: int,
    page_size: int = ADMIN_PARTNER_APPLICATIONS_PAGE_SIZE,
) -> types.InlineKeyboardMarkup:
    rows: list[list[types.InlineKeyboardButton]] = []
    # Keep historical profiles accessible without obsolete approve/reject actions.
    for application in applications[:page_size]:
        rows.append(
            [
                types.InlineKeyboardButton(
                    text=f"👤 #{int(application['id'])} • ID {application.get('telegram_id') or '—'}",
                    url=_partner_application_account_url(application),
                ),
            ]
        )

    page_buttons: list[types.InlineKeyboardButton] = []
    if page > 0:
        page_buttons.append(
            types.InlineKeyboardButton(
                text="⬅️ Назад",
                callback_data=f"admin_partner_applications:{page - 1}",
            )
        )
    if (page + 1) * page_size < total_count:
        page_buttons.append(
            types.InlineKeyboardButton(
                text="Вперёд ➡️",
                callback_data=f"admin_partner_applications:{page + 1}",
            )
        )
    if page_buttons:
        rows.append(page_buttons)

    rows.append(
        [
            types.InlineKeyboardButton(
                text="🔄 Обновить",
                callback_data=f"admin_partner_applications:{page}",
            )
        ]
    )
    rows.append([types.InlineKeyboardButton(text="🔙 К партнёрам", callback_data="admin_partners")])
    return types.InlineKeyboardMarkup(inline_keyboard=rows)


def _chunk_buttons(
    buttons: list[types.InlineKeyboardButton], per_row: int = 1
) -> list[list[types.InlineKeyboardButton]]:
    return [buttons[i : i + per_row] for i in range(0, len(buttons), per_row)]


def _admin_packages_keyboard() -> types.InlineKeyboardMarkup:
    buttons = []
    for pkg in preset_manager.get_packages():
        buttons.append(
            types.InlineKeyboardButton(
                text=f"{pkg['name']} • {pkg['price_rub']}₽ / {pkg['credits']}🍌",
                callback_data=f"admin_price_package_{pkg['id']}",
            )
        )
    rows = _chunk_buttons(buttons) + [
        [types.InlineKeyboardButton(text="🔙 К разделам", callback_data="admin_prices")]
    ]
    return types.InlineKeyboardMarkup(inline_keyboard=rows)


def _admin_package_fields_keyboard(package_id: str) -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup(
        inline_keyboard=[
            [
                types.InlineKeyboardButton(
                    text="💳 Цена в ₽",
                    callback_data=f"admin_price_package_field_{package_id}_price_rub",
                ),
                types.InlineKeyboardButton(
                    text="🍌 Кол-во бананов",
                    callback_data=f"admin_price_package_field_{package_id}_credits",
                ),
            ],
            [
                types.InlineKeyboardButton(
                    text="🔙 К пакетам", callback_data="admin_prices_packages"
                )
            ],
        ]
    )


def _admin_image_prices_keyboard() -> types.InlineKeyboardMarkup:
    image_models = (
        preset_manager.get_price_config()
        .get("costs_reference", {})
        .get("image_models", {})
    )
    labels = {
        "nano-banana-pro": "Nano Banana Pro",
        "banana_2": "Nano Banana 2.1",
        "seedream_edit": "Seedream 4.5 Edit",
        "seedream_55_1k": "Seedream 5.5 — 1K",
        "seedream_55_1_5k": "Seedream 5.5 — 1.5K",
        "seedream_55_2k": "Seedream 5.5 — 2K",
        "seedream_55_ref": "Seedream 5.5 — за входное фото",
        "flux_pro": "GPT Image 2",
        "grok_imagine_i2i": "Grok Imagine",
        "wan_27": "Wan 2.7 Pro",
    }
    buttons = []

    from bot.services.nano_banana_3_settings import QUALITY_PRICE_KEYS, image_ui_enabled

    for key, value in image_models.items():
        if key in QUALITY_PRICE_KEYS.values() and not image_ui_enabled():
            continue
        buttons.append(
            types.InlineKeyboardButton(
                text=f"{labels.get(key, key)} • {value}🍌",
                callback_data=f"admin_price_image_{key}",
            )
        )
    rows = _chunk_buttons(buttons) + [
        [types.InlineKeyboardButton(text="🔙 К разделам", callback_data="admin_prices")]
    ]
    return types.InlineKeyboardMarkup(inline_keyboard=rows)


VIDEO_MODEL_LABELS = {
    "kling_4": "Kling 4",
    "avatar_std": "Kling Avatar Standard",
    "avatar_pro": "Kling Avatar Pro",
    "v3_std": "Kling v3 Std",
    "v3_pro": "Kling 3.0 Pro",
    "v26_pro": "Kling 2.5 Turbo",
    "v26_motion_pro": "Motion Pro",
    "motion_control_v26": "Motion Control 2.6",
    "motion_control_v30": "Motion Control 3.0",
    "grok_imagine": "Grok Imagine",
    "veo3": "Veo 3.1 Quality",
    "veo3_fast": "Veo 3.1 Fast",
    "veo3_lite": "Veo 3.1 Lite",
    "gemini_omni_video": "Gemini Omni Video",
    "gemini_omni_audio": "Gemini Omni Audio",
    "gemini_omni_character": "Gemini Omni Character",
    "glow": "Kling Glow",
    "seedance_2_5": "Seedance 2.5",
    "seedance_2": "Seedance 2.0",
    "seedance_2_mini": "Seedance 2.0 Mini",
    "seedance_2_fast": "Seedance 2.0 Fast",
    "wan_3_prime": "Wan 3.0 Video Prime",
    "wan_3": "Wan 3.0 Video",
    "happywan": "HappyWan",
    "happywan_prime": "HappyWan Prime",
}

SEEDANCE_ADMIN_PRICE_MODELS = {
    "seedance_2_5": {
        "duration_min": 4,
        "duration_max": 30,
        "resolutions": ("480p", "720p", "1080p"),
    },
    "seedance_2": {
        "duration_min": 4,
        "duration_max": 15,
        "resolutions": ("480p", "720p", "1080p", "4k"),
    },
    "seedance_2_mini": {
        "duration_min": 4,
        "duration_max": 15,
        "resolutions": ("480p", "720p"),
    },
    "seedance_2_fast": {
        "duration_min": 4,
        "duration_max": 15,
        "resolutions": ("480p", "720p"),
    },
    "wan_3_prime": {
        "duration_min": 2,
        "duration_max": 30,
        "resolutions": ("480p", "720p", "1080p"),
    },
    "wan_3": {
        "duration_min": 2,
        "duration_max": 30,
        "resolutions": ("480p", "720p", "1080p"),
    },
}

ADMIN_VIDEO_PRICE_GROUPS = (
    ("wan", "Wan", ("happywan", "happywan_prime", "wan_3", "wan_3_prime")),
    ("seedance", "Seedance", ("seedance_2_5", "seedance_2", "seedance_2_mini", "seedance_2_fast")),
    ("kling", "Kling", ("kling_4", "v3_std", "v3_pro", "v26_pro", "glow", "motion_control_v26", "motion_control_v30", "avatar_std", "avatar_pro")),
    ("grok", "Grok", ("grok_imagine", "grok_imagine_v15")),
    ("veo", "Veo", ("veo3", "veo3_fast", "veo3_lite")),
    ("gemini", "Gemini", ("gemini_omni_video", "gemini_omni_audio", "gemini_omni_character")),
    ("other", "Другое", ()),
)
ADMIN_VIDEO_PRICE_PAGE_SIZE = 8


def _model_per_sec(model_cfg: dict) -> str:
    """Возвращает строку 'X🍌/с' для модели."""
    def _format_per_sec(value: float) -> str:
        return f"{value:.2f}".rstrip("0").rstrip(".")

    quality_costs = (model_cfg or {}).get("quality_costs", {})
    if quality_costs:
        values = [float(value) for value in quality_costs.values()]
        if not values:
            return "?"
        min_value = min(values)
        max_value = max(values)
        if min_value == max_value:
            return _format_per_sec(min_value)
        return f"{_format_per_sec(min_value)}-{_format_per_sec(max_value)}"

    duration_costs = (model_cfg or {}).get("duration_costs", {})
    if duration_costs:
        ref_dur = 5 if "5" in duration_costs else int(min(duration_costs, key=int))
        cost = duration_costs[str(ref_dur)]
        per_sec = cost / ref_dur
        return _format_per_sec(per_sec)
    base = (model_cfg or {}).get("base", (model_cfg or {}).get("cost"))
    return str(base) if base is not None else "?"


AVATAR_ADMIN_PRICE_MODELS = {"avatar_std", "avatar_pro"}


def _admin_video_price_models() -> dict:
    """Display effective Avatar fallback without seeding or changing live prices."""
    models = dict(preset_manager.get_price_config().get("costs_reference", {}).get("video_models", {}))
    models.setdefault("kling_4", {})
    for key in happywan_settings.MODEL_KEYS:
        models.setdefault(key, {})
    for key in AVATAR_ADMIN_PRICE_MODELS:
        # The catalog exposes only the existing 5-second billing slot. Audio
        # determines provider output length; this is not a new duration control.
        existing = models.get(key, {})
        models[key] = {**existing, "duration_costs": {
            **existing.get("duration_costs", {}),
            "5": preset_manager.get_video_cost(key, 5),
        }}
    return models


def _admin_video_prices_keyboard(group: str = "wan", page: int = 0) -> types.InlineKeyboardMarkup:
    """Grouped, paginated model picker. Unknown configured models stay visible."""
    video_models = _admin_video_price_models()
    model_keys = list(video_models)
    for model_key in SEEDANCE_ADMIN_PRICE_MODELS:
        if model_key not in model_keys:
            model_keys.append(model_key)

    group_ids = {group_id for group_id, _, _ in ADMIN_VIDEO_PRICE_GROUPS}
    selected_group = group if group in group_ids else "other"
    known_by_group = {
        group_id: tuple(keys)
        for group_id, _, keys in ADMIN_VIDEO_PRICE_GROUPS
    }
    known_keys = {key for keys in known_by_group.values() for key in keys}
    if selected_group == "other":
        filtered_keys = [key for key in model_keys if key not in known_keys]
    else:
        group_order = known_by_group[selected_group]
        filtered_keys = [key for key in group_order if key in model_keys]
    max_page = max(0, (len(filtered_keys) - 1) // ADMIN_VIDEO_PRICE_PAGE_SIZE)
    page = min(max(int(page or 0), 0), max_page)
    page_keys = filtered_keys[
        page * ADMIN_VIDEO_PRICE_PAGE_SIZE:(page + 1) * ADMIN_VIDEO_PRICE_PAGE_SIZE
    ]

    group_buttons = [
        types.InlineKeyboardButton(
            text=("• " if group_id == selected_group else "") + label,
            callback_data=f"admin_prices_videos_g_{group_id}_p0",
        )
        for group_id, label, _ in ADMIN_VIDEO_PRICE_GROUPS
    ]
    rows = _chunk_buttons(group_buttons, 3)

    buttons = []
    for model_key in page_keys:
        model_cfg = video_models.get(model_key)
        price_text = (
            f"{model_cfg['duration_costs']['5']}🍌 за расчётный слот 5с"
            if model_key in AVATAR_ADMIN_PRICE_MODELS
            else f"{_model_per_sec(model_cfg)}🍌/с" if model_cfg
            else "цена не настроена"
        )
        if model_key == "kling_4":
            configured = sum(
                value is not None for *_head, value in admin_rate_rows(model_cfg)
            )
            price_text = f"{configured}/6 ставок"
        if model_key in happywan_settings.MODEL_KEYS:
            rate_rows = happywan_admin.admin_rate_rows(model_key, model_cfg or {})
            configured = sum(row[-1] is not None for row in rate_rows)
            status = "открыта" if (model_cfg or {}).get("public_enabled") else "закрыта"
            price_text = f"{configured}/{len(rate_rows)} ставок · {status}"
        label = VIDEO_MODEL_LABELS.get(model_key, model_key)
        buttons.append(
            types.InlineKeyboardButton(
                text=f"{label} • {price_text}",
                callback_data=f"admin_video_model_{model_key}",
            )
        )
    rows += _chunk_buttons(buttons, 1)
    if max_page > 0:
        rows.append([
            types.InlineKeyboardButton(
                text="‹",
                callback_data=f"admin_prices_videos_g_{selected_group}_p{max(page - 1, 0)}",
            ),
            types.InlineKeyboardButton(
                text=f"{page + 1}/{max_page + 1}",
                callback_data=f"admin_prices_videos_g_{selected_group}_p{page}",
            ),
            types.InlineKeyboardButton(
                text="›",
                callback_data=f"admin_prices_videos_g_{selected_group}_p{min(page + 1, max_page)}",
            ),
        ])
    rows += [
        [types.InlineKeyboardButton(text="🔙 К разделам", callback_data="admin_prices")]
    ]
    return types.InlineKeyboardMarkup(inline_keyboard=rows)


def _admin_video_model_group(model_key: str) -> str:
    for group_id, _, keys in ADMIN_VIDEO_PRICE_GROUPS:
        if model_key in keys:
            return group_id
    return "other"


def _admin_video_model_keyboard(model_key: str) -> types.InlineKeyboardMarkup:
    """Детальный экран модели, включая ещё не настроенные Seedance quality prices."""
    video_models = _admin_video_price_models()
    model_cfg = video_models.get(model_key, {})
    quality_costs = model_cfg.get("quality_costs", {})
    duration_costs = model_cfg.get("duration_costs", {})
    quality_order = {"480p": 0, "720p": 1, "1080p": 2, "4k": 3}
    seedance_spec = SEEDANCE_ADMIN_PRICE_MODELS.get(model_key)

    buttons = []
    if model_key in happywan_settings.MODEL_KEYS:
        for field, _quality, _direction, label, value in happywan_admin.admin_rate_rows(model_key, model_cfg):
            shown = f"{value:g}🍌/с" if value is not None else "не настроено"
            buttons.append(types.InlineKeyboardButton(
                text=f"{label} → {shown}", callback_data=f"admin_price_video_{model_key}_{field}",
            ))
        enabled = bool(model_cfg.get("public_enabled"))
        buttons.append(types.InlineKeyboardButton(
            text="🔒 Закрыть для пользователей" if enabled else "🔓 Открыть пользователям",
            callback_data=f"admin_hw_public:{model_key}:{int(not enabled)}",
        ))
    elif model_key == "kling_4":
        for field, _category, _quality, label, value in admin_rate_rows(model_cfg):
            shown = f"{value}🍌/с" if value is not None else "не настроено"
            buttons.append(
                types.InlineKeyboardButton(
                    text=f"{label} → {shown}",
                    callback_data=f"admin_price_video_kling_4_{field}",
                )
            )
    elif model_key in AVATAR_ADMIN_PRICE_MODELS:
        buttons.append(types.InlineKeyboardButton(
            text=f"Тариф расчётного слота 5с → {duration_costs['5']}🍌",
            callback_data=f"admin_price_video_{model_key}_5",
        ))
    elif seedance_spec:
        for quality in sorted(
            seedance_spec["resolutions"],
            key=lambda q: (quality_order.get(str(q).lower(), 99), str(q)),
        ):
            cost = quality_costs.get(quality)
            value = f"{cost}🍌/с" if cost is not None else "не настроено"
            buttons.append(
                types.InlineKeyboardButton(
                    text=f"{quality} → {value}",
                    callback_data=f"admin_price_video_{model_key}_q{quality}",
                )
            )
    elif quality_costs:
        for quality in sorted(
            quality_costs.keys(),
            key=lambda q: (quality_order.get(str(q).lower(), 99), str(q)),
        ):
            cost = quality_costs[quality]
            buttons.append(
                types.InlineKeyboardButton(
                    text=f"{quality} → {cost}🍌/с",
                    callback_data=f"admin_price_video_{model_key}_q{quality}",
                )
            )
    elif duration_costs:
        for dur_str, cost in sorted(duration_costs.items(), key=lambda x: int(x[0])):
            buttons.append(
                types.InlineKeyboardButton(
                    text=f"{dur_str}с → {cost}🍌",
                    callback_data=f"admin_price_video_{model_key}_{dur_str}",
                )
            )
        buttons.append(
            types.InlineKeyboardButton(
                text="⚡ Установить цену за 1с (пересчёт всех)",
                callback_data=f"admin_price_video_{model_key}_persec",
            )
        )
    else:
        base = model_cfg.get("base", model_cfg.get("cost"))
        buttons.append(
            types.InlineKeyboardButton(
                text=f"Базовая цена → {base}🍌",
                callback_data=f"admin_price_video_{model_key}_base",
            )
        )

    rows = _chunk_buttons(buttons, 2) + [
        [
            types.InlineKeyboardButton(
                text="🔙 К моделям",
                callback_data=f"admin_prices_videos_g_{_admin_video_model_group(model_key)}_p0",
            )
        ]
    ]
    return types.InlineKeyboardMarkup(inline_keyboard=rows)


def _read_price_config() -> dict:
    with open(PRICE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _parse_price_value(raw_value: str, current_value):
    raw_value = raw_value.strip().replace(",", ".")
    if isinstance(current_value, int):
        value = int(raw_value)
    else:
        value = float(raw_value)
        if value.is_integer():
            value = int(value)
    if value <= 0:
        raise ValueError
    return value


def _parse_promo_create_payload(raw_value: str) -> tuple[str, str | None, int | None]:
    parts = [
        part.strip()
        for part in str(raw_value or "").replace("\n", "|").split("|")
        if part.strip()
    ]
    if not parts:
        raise ValueError("empty")

    code = normalize_promo_code(parts[0])
    if len(code) < 2:
        raise ValueError("invalid_code")

    partner_name = parts[1] if len(parts) >= 2 else parts[0].strip()
    partner_telegram_id = None
    if len(parts) >= 3 and parts[2] not in {"-", "—"}:
        partner_telegram_id = int(parts[2])

    return code, partner_name, partner_telegram_id


def _update_price_value(target: str, key: str, field: str, value):
    if target == "video" and key == "kling_4":
        return update_admin_rate(preset_manager, field, value)

    price_config = _read_price_config()

    if target == "package":
        packages = price_config.get("packages", [])
        package = next((pkg for pkg in packages if pkg.get("id") == key), None)
        if not package or field not in {"price_rub", "credits"}:
            raise KeyError("package")
        old_value = package[field]
        package[field] = value
        preset_manager.update_price_config(price_config)
        return old_value

    if target == "image":
        image_models = price_config["costs_reference"]["image_models"]
        from bot.services.nano_banana_3_settings import QUALITY_PRICE_KEYS

        if key in QUALITY_PRICE_KEYS.values():
            if type(value) not in (int, float) or not 0 < value < float("inf"):
                raise ValueError("Нужна конечная положительная стоимость")
            old_value = image_models.get(key)
            image_models[key] = value
            if not preset_manager.update_price_config(price_config):
                raise RuntimeError("price config reload failed")
            return old_value
        if key not in image_models:
            # Production price.json is volume-backed. New Seedream 5.5 price
            # cells are provided in memory on startup to preserve admin edits,
            # so their first edit must materialize them in the persisted file.
            # Do not seed unrelated/unknown model keys.
            from bot.services.seedream55_pricing import (
                INPUT_PRICE_KEY,
                QUALITY_PRICE_KEYS,
            )

            seedream55_keys = (*QUALITY_PRICE_KEYS.values(), INPUT_PRICE_KEY)
            if key not in seedream55_keys:
                raise KeyError("image")
            live_models = (
                preset_manager.get_price_config()
                .get("costs_reference", {})
                .get("image_models", {})
            )
            if not all(cell in live_models for cell in seedream55_keys):
                raise KeyError("Seedream 5.5 tariff missing")
            for cell in seedream55_keys:
                image_models.setdefault(cell, live_models[cell])

        old_value = image_models[key]
        image_models[key] = value
        if not preset_manager.update_price_config(price_config):
            raise RuntimeError("price config reload failed")
        return old_value

    if target == "video":
        video_models = price_config["costs_reference"]["video_models"]
        model = video_models.get(key)
        seedance_spec = SEEDANCE_ADMIN_PRICE_MODELS.get(key)
        if key in AVATAR_ADMIN_PRICE_MODELS:
            if field != "5":
                raise KeyError("avatar_duration")
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < float("inf"):
                raise ValueError("Avatar price must be finite and positive")
            old_value = preset_manager.get_video_cost(key, 5)
            model = video_models.setdefault(key, {})
            model.setdefault("duration_costs", {})["5"] = value
            if not preset_manager.update_price_config(price_config):
                raise RuntimeError("price config reload failed")
            return old_value
        if not model and seedance_spec:
            model = {
                "default_duration": 5,
                "duration_min": seedance_spec["duration_min"],
                "duration_max": seedance_spec["duration_max"],
                "quality_costs": {},
            }
            video_models[key] = model
        if not model:
            raise KeyError("video")
        if field == "persec":
            # Пересчитываем все длительности по новой цене за секунду
            per_sec = float(value)
            duration_costs = model.get("duration_costs", {})
            if duration_costs:
                old_ref_dur = (
                    5 if "5" in duration_costs else int(min(duration_costs, key=int))
                )
                old_value = round(duration_costs[str(old_ref_dur)] / old_ref_dur, 2)
                new_durations = {}
                for dur_str in duration_costs:
                    new_durations[dur_str] = round(per_sec * int(dur_str))
                model["duration_costs"] = new_durations
                ref_dur = (
                    5 if "5" in new_durations else int(min(new_durations, key=int))
                )
                model["base"] = new_durations[str(ref_dur)]
            else:
                old_value = model.get("base", model.get("cost", 0))
                model["base"] = round(per_sec * 5)
        elif field == "base":
            target_key = "base" if "base" in model else "cost"
            old_value = model[target_key]
            model[target_key] = value
        elif field.startswith("q"):
            quality = field[1:]
            if seedance_spec and quality not in seedance_spec["resolutions"]:
                raise KeyError("video_quality")
            quality_costs = model.setdefault("quality_costs", {})
            if not seedance_spec and quality not in quality_costs:
                raise KeyError("video_quality")
            old_value = quality_costs.get(quality)
            quality_costs[quality] = value
        else:
            duration_costs = model.setdefault("duration_costs", {})
            old_value = duration_costs[field]
            duration_costs[field] = value
        preset_manager.update_price_config(price_config)
        return old_value

    if target == "partner_exchange":
        exchange_cfg = price_config.setdefault("partner_exchange", {})
        if field != "rub_per_credit":
            raise KeyError("partner_exchange")
        old_value = float(exchange_cfg.get("rub_per_credit", 10))
        exchange_cfg["rub_per_credit"] = float(value)
        preset_manager.update_price_config(price_config)
        return old_value

    if target == "service":
        service_prices = price_config.setdefault("service_prices", {})
        if key != "video_prompt" or field != "cost":
            raise KeyError("service")
        old_value = float(service_prices.get("video_prompt", 3))
        service_prices["video_prompt"] = float(value)
        preset_manager.update_price_config(price_config)
        return old_value

    raise KeyError(target)


def is_admin(user_id: int) -> bool:
    """Проверяет, является ли пользователь администратором"""
    return config.is_admin(user_id)


def _format_admin_partners_text(stats: dict) -> str:
    lines = [
        "🤝 <b>Партнёрская статистика</b>",
        "",
        f"• Партнёров всего: <code>{stats['total_partners']}</code>",
        f"• Активных партнёров: <code>{stats['active_partners']}</code>",
        f"• На балансах: <code>{stats['total_balance_rub']:.2f}</code> ₽",
        f"• Выведено: <code>{stats['total_withdrawn_rub']:.2f}</code> ₽",
        f"• Оборот рефералок: <code>{stats['total_partner_revenue_rub']:.2f}</code> ₽",
        f"• Burst autobans за 24ч: <code>{stats.get('burst_autobans_24h', 0)}</code>",
        f"• Burst autobans всего: <code>{stats.get('burst_autobans_total', 0)}</code>",
        "",
        "<b>Топ партнёров:</b>",
    ]

    top_partners = stats.get("top_partners") or []
    if not top_partners:
        lines.append("• Пока нет данных")
    else:
        for index, partner in enumerate(top_partners[:5], start=1):
            lines.append(
                f"{index}. <code>{partner['telegram_id']}</code> "
                f"• {partner['level1_count']} / {partner['level2_count']} реф. "
                f"• баланс <code>{partner['balance_rub']:.2f}</code> ₽"
            )

    lines.extend(["", "Можно открыть карточку партнёра по кнопке или ввести Telegram ID."])
    return "\n".join(lines)


def _format_admin_partner_burst_autobans_text(report: dict) -> str:
    lines = [
        "🚨 <b>Burst autobans</b>",
        "",
        f"• Всего событий: <code>{report.get('total', 0)}</code>",
        f"• За 24 часа: <code>{report.get('last_24h', 0)}</code>",
        f"• Последнее событие: <code>{report.get('latest_created_at') or '—'}</code>",
        "",
        "<b>Последние срабатывания:</b>",
    ]

    items = report.get("items") or []
    if not items:
        lines.append("• Нет событий burst_autoban")
    else:
        for item in items[:10]:
            lines.append(
                f"• <code>{item.get('referrer_telegram_id') or '—'}</code> "
                f"(user_id <code>{item.get('referrer_user_id') or '—'}</code>) "
                f"• код <code>{item.get('referral_code') or '—'}</code> "
                f"• visitor <code>{item.get('visitor_telegram_id') or '—'}</code> "
                f"• source <code>{html_utils.escape(item.get('source') or '—')}</code>"
            )
            lines.append(
                f"  <code>{item.get('created_at') or '—'}</code> "
                f"• start_param <code>{html_utils.escape(item.get('start_param') or '—')}</code> "
                f"• статус <code>{'banned' if item.get('referrer_is_banned') else 'not banned'}</code>"
            )

    return "\n".join(lines)


def _format_admin_partner_details_text(details: dict) -> str:
    overview = details["overview"]
    lines = [
        "👤 <b>Карточка партнёра</b>",
        "",
        f"🆔 Telegram ID: <code>{details['telegram_id']}</code>",
        f"📅 Дата регистрации: <code>{details.get('created_at') or '—'}</code>",
        f"🔗 Рефкод: <code>{details.get('referral_code') or '—'}</code>",
        f"🍌 Баланс пользователя: <code>{details['credits']}</code>",
        f"🤝 Партнёрский доступ: <code>{'открыт' if details['is_partner'] else 'недоступен'}</code>",
        f"📅 Прежняя активация: <code>{details.get('partner_agreed_at') or '—'}</code>",
        "",
        "<b>Показатели:</b>",
        f"• 1 уровень: <code>{overview.get('level1_count', 0)}</code>",
        f"• 2 уровень: <code>{overview.get('level2_count', 0)}</code>",
        f"• Баланс к выводу: <code>{overview.get('balance_rub', 0):.2f}</code> ₽",
        f"• Выведено: <code>{overview.get('withdrawn_rub', 0):.2f}</code> ₽",
        f"• Оборот: <code>{overview.get('total_revenue_rub', 0):.2f}</code> ₽",
        f"• Оплат по 1 уровню: <code>{overview.get('total_payments', 0)}</code>",
        f"• Выручка по оплатам 1 уровня: <code>{overview.get('monthly_revenue', 0):.2f}</code> ₽",
        f"• Активных за 7 дней: <code>{overview.get('active_7d', 0)}</code>",
        "",
        "<b>Прямые рефералы:</b>",
    ]

    referrals = details.get("referrals") or []
    if not referrals:
        lines.append("• Нет прямых рефералов")
    else:
        for ref in referrals:
            paid_label = "платил" if ref["has_paid"] else "без оплат"
            lines.append(
                f"• <code>{ref['telegram_id']}</code> "
                f"({paid_label}, {ref['payments_count']} оплат) "
                f"• потратил <code>{ref['spent_rub']:.2f}</code> ₽ "
                f"• 🍌 <code>{ref['credits']}</code> "
                f"• привёл <code>{ref['subrefs_count']}</code>"
            )

    return "\n".join(lines)


def _format_admin_withdrawals_text(withdrawals: list[dict]) -> str:
    lines = [
        "💸 <b>Заявки на вывод</b>",
        "",
        f"• Ожидают обработки: <code>{len(withdrawals)}</code>",
        "",
    ]

    if not withdrawals:
        lines.append("• Сейчас нет ожидающих заявок")
    else:
        for item in withdrawals[:12]:
            lines.append(
                f"• <code>#{item['id']}</code> "
                f"ID <code>{item['telegram_id']}</code> "
                f"— <code>{item['amount_rub']:.2f}</code> ₽ "
                f"(баланс <code>{item['current_balance_rub']:.2f}</code> ₽)"
            )

    return "\n".join(lines)


def _format_admin_withdrawal_detail_text(withdrawal: dict) -> str:
    return "\n".join(
        [
            "💸 <b>Заявка на вывод</b>",
            "",
            f"ID заявки: <code>{withdrawal['id']}</code>",
            f"Telegram ID: <code>{withdrawal['telegram_id']}</code>",
            f"Статус: <code>{withdrawal['status']}</code>",
            f"Сумма: <code>{withdrawal['amount_rub']:.2f}</code> ₽",
            f"Фактический баланс: <code>{withdrawal['current_balance_rub']:.2f}</code> ₽",
            f"Создана: <code>{withdrawal['created_at']}</code>",
            "",
            "Реквизиты:",
            f"<code>{withdrawal['requisites'] or '—'}</code>",
        ]
    )


def _html(value) -> str:
    return html_utils.escape("" if value is None else str(value))


def _code(value) -> str:
    text = "—" if value is None or value == "" else value
    return f"<code>{_html(text)}</code>"


def _short(value, limit: int = 72) -> str:
    if value is None or value == "":
        return "—"
    text = str(value).replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return f"{text[: limit - 1]}…"


def _truncate_plain(value: Any, limit: int = ADMIN_AI_RESULT_PREVIEW_LIMIT) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return f"{text[: max(0, limit - 20)].rstrip()}... [сокращено]"


def _format_admin_ai_help_text() -> str:
    return """📘 <b>Инструкция: ИИ-админ</b>

Как пользоваться:
1. Откройте /admin → 🤖 ИИ-админ.
2. Напишите задачу обычным текстом.
3. Если действие меняет данные, подтвердите выполнение.

Примеры:
• <code>сделай отчёт по боту</code>
• <code>проанализируй последние логи</code>
• <code>найди новые ИИ для генерации видео и фото</code>
• <code>проверь пользователя 123456789</code>
• <code>начисли 50 бананов пользователю 123456789</code>
• <code>создай промокод VIP20 скидка 20 лимит 100</code>
• <code>очисти контекст</code>"""


def _format_admin_ai_intro() -> str:
    return (
        "🤖 <b>ИИ-админ</b>\n\n"
        "Напишите задачу обычным текстом. Я построю безопасный план, "
        "а изменения данных выполню только после подтверждения.\n\n"
        "Например: <code>сделай отчёт по боту</code> или "
        "<code>проанализируй последние логи</code>."
    )


def _admin_ai_action_title(action: str) -> str:
    return {
        "stats": "статистика",
        "user_info": "карточка пользователя",
        "add_credits": "начислить бананы",
        "deduct_credits": "списать бананы",
        "ban_user": "забанить пользователя",
        "unban_user": "разбанить пользователя",
        "maintenance_status": "статус техрежима",
        "maintenance_set": "изменить техрежим",
        "create_promo": "создать промокод",
        "deactivate_promo": "отключить промокод",
        "list_promos": "список промокодов",
        "export_users": "экспорт пользователей",
        "bot_report": "отчёт по боту",
        "analyze_logs": "анализ логов",
        "research_ai": "research AI",
        "clear_context": "очистить контекст",
        "help": "инструкция",
    }.get(action, action)


def _format_admin_ai_params(params: dict[str, Any]) -> str:
    if not params:
        return "—"
    parts = []
    for key, value in params.items():
        parts.append(f"{_html(key)}={_code(value)}")
    return ", ".join(parts)


def _format_admin_ai_plan_preview(plan: dict[str, Any]) -> str:
    normalized = normalize_plan(plan)
    actions = normalized.get("actions") or []
    lines = [
        "🤖 <b>План ИИ-админа</b>",
        "",
        f"Описание: {_html(normalized.get('summary'))}",
        f"Уверенность: {_code(round(float(normalized.get('confidence', 0)) * 100))}%",
        "",
    ]
    if actions:
        lines.append("<b>Шаги:</b>")
        for index, item in enumerate(actions, start=1):
            lines.append(
                f"{index}. {_html(_admin_ai_action_title(item['action']))} "
                f"({_format_admin_ai_params(item.get('params') or {})})"
            )
    else:
        lines.extend(
            [
                f"Действие: <b>{_html(_admin_ai_action_title(normalized['action']))}</b>",
                f"Параметры: {_format_admin_ai_params(normalized.get('params') or {})}",
            ]
        )

    if normalized.get("requires_confirmation"):
        lines.extend(["", "⚠️ Действие изменяет данные или выгружает персональные данные."])
    return "\n".join(lines)


def _format_admin_ai_stats(stats: dict) -> str:
    return "\n".join(
        [
            "Статистика бота",
            f"Пользователей: {stats['total_users']}",
            f"Генераций: {stats['total_generations']}",
            f"Транзакций: {stats['total_transactions']}",
            f"Выручка: {float(stats['total_revenue'] or 0):.0f} ₽",
            f"Пакетных задач: {stats.get('total_batch_jobs', 0)}",
            f"Рефералов: {stats.get('total_referrals', 0)}",
        ]
    )


def _format_admin_ai_user_stats(telegram_id: int, stats: dict) -> str:
    status = "забанен" if stats.get("is_banned") else "активен"
    return "\n".join(
        [
            "Пользователь",
            f"Telegram ID: {telegram_id}",
            f"Статус: {status}",
            f"Баланс: {stats['credits']} бананов",
            f"Генераций: {stats['generations']}",
            f"Потрачено: {stats['total_spent']}",
            f"Регистрация: {stats['member_since']}",
            f"Рефералов: {stats['referrals_count']}",
            f"Заработано по рефке: {stats['referral_earned']} 🍌",
            f"Рефкод: {stats['referral_code'] or '—'}",
        ]
    )


def _format_admin_ai_promos(stats: dict) -> str:
    lines = [
        "Промокоды",
        f"Всего: {stats.get('total_codes', 0)}",
        f"Активных: {stats.get('active_codes', 0)}",
        f"Использований: {stats.get('usage_count', 0)}",
        f"Начислено бонусов: {stats.get('total_bonus_credits', 0)} 🍌",
    ]
    promocodes = stats.get("promocodes") or []
    if promocodes:
        lines.append("")
        lines.append("Последние/активные:")
        for promo in promocodes[:10]:
            status = "активен" if promo.get("is_active") else "выключен"
            lines.append(
                f"• {promo.get('code')} — {status}, использований: {promo.get('usage_count', 0)}"
            )
    return "\n".join(lines)


def _format_admin_ai_maintenance(enabled: bool) -> str:
    return f"Техрежим: {'включён' if enabled else 'выключен'}."


def _default_bot_report_actions() -> list[dict[str, Any]]:
    return [
        {"action": "stats", "params": {}, "summary": "Собрать статистику"},
        {"action": "maintenance_status", "params": {}, "summary": "Проверить техрежим"},
        {"action": "list_promos", "params": {}, "summary": "Показать промокоды"},
        {
            "action": "analyze_logs",
            "params": {"lines": 250},
            "summary": "Проанализировать последние логи",
        },
    ]


def _read_admin_ai_logs(lines: int = 250) -> tuple[str, dict[str, int]]:
    safe_lines = max(50, min(int(lines or 250), 1000))
    sections: list[str] = []
    metrics = {"ERROR": 0, "WARNING": 0, "WEBHOOK": 0, "RESTART": 0}

    for path in ADMIN_AI_LOG_PATHS:
        if not path.exists() or not path.is_file():
            continue
        try:
            with path.open("r", encoding="utf-8", errors="replace") as file_obj:
                tail = list(deque(file_obj, maxlen=safe_lines))
        except OSError as exc:
            sections.append(f"== {path} ==\nНе удалось прочитать: {exc}")
            continue

        text = "".join(tail)
        upper_text = text.upper()
        metrics["ERROR"] += upper_text.count("ERROR") + upper_text.count("EXCEPTION")
        metrics["WARNING"] += upper_text.count("WARNING")
        metrics["WEBHOOK"] += upper_text.count("WEBHOOK")
        metrics["RESTART"] += upper_text.count("RESTART")
        sections.append(f"== {path} ==\n{text[-8000:]}")

    if not sections:
        return "Лог-файлы из allowlist не найдены.", metrics
    return "\n\n".join(sections), metrics


def _build_users_csv(rows: list[dict[str, Any]]) -> bytes:
    output = io.StringIO()
    fieldnames = [
        "telegram_id",
        "username",
        "first_name",
        "last_name",
        "credits",
        "is_banned",
        "referral_code",
        "referred_by",
        "has_paid",
        "created_at",
        "updated_at",
    ]
    writer = csv.DictWriter(output, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: row.get(key, "") for key in fieldnames})
    return output.getvalue().encode("utf-8-sig")


async def _send_admin_ai_result(
    message: types.Message,
    result: str,
    *,
    title: str = "🤖 ИИ-админ",
) -> None:
    plain = _truncate_plain(result, ADMIN_AI_MESSAGE_LIMIT - 80)
    await message.answer(
        f"<b>{_html(title)}</b>\n\n{_html(plain)}",
        reply_markup=_admin_ai_keyboard(),
        parse_mode="HTML",
    )


async def _remember_admin_ai_context(
    state: FSMContext,
    *,
    request: str,
    plan: dict[str, Any],
    result: str,
) -> None:
    data = await state.get_data()
    memory = list(data.get("admin_ai_memory") or [])
    memory.append(
        {
            "request": _truncate_plain(request, 300),
            "plan": {
                "action": normalize_plan(plan).get("action"),
                "actions": summarize_plan_actions(plan),
            },
            "result": _truncate_plain(result, 500),
        }
    )
    await state.update_data(admin_ai_memory=memory[-ADMIN_AI_MEMORY_LIMIT:])


async def execute_admin_ai_action(
    action: str,
    params: dict[str, Any],
    *,
    admin_id: int,
    message: types.Message,
) -> str:
    params = params or {}

    if action == "stats":
        return _format_admin_ai_stats(await get_admin_stats())

    if action == "user_info":
        telegram_id = int(params["telegram_id"])
        stats = await get_existing_user_stats(telegram_id)
        if not stats:
            return f"Пользователь {telegram_id} не найден."
        return _format_admin_ai_user_stats(telegram_id, stats)

    if action == "add_credits":
        telegram_id = int(params["telegram_id"])
        amount = float(params["amount"])
        if not await get_existing_user_stats(telegram_id):
            return f"Пользователь {telegram_id} не найден."
        success = await add_credits(telegram_id, amount)
        stats = await get_existing_user_stats(telegram_id)
        if not success or not stats:
            return "Не удалось начислить бананы."
        return (
            f"Начислено {amount:g} бананов пользователю {telegram_id}.\n"
            f"Текущий баланс: {stats['credits']}."
        )

    if action == "deduct_credits":
        telegram_id = int(params["telegram_id"])
        amount = float(params["amount"])
        if not await get_existing_user_stats(telegram_id):
            return f"Пользователь {telegram_id} не найден."
        success = await deduct_credits(telegram_id, amount)
        stats = await get_existing_user_stats(telegram_id)
        if not success or not stats:
            return "Не удалось списать бананы. Возможно, недостаточно баланса."
        return (
            f"Списано {amount:g} бананов у пользователя {telegram_id}.\n"
            f"Текущий баланс: {stats['credits']}."
        )

    if action == "ban_user":
        telegram_id = int(params["telegram_id"])
        if await set_user_banned(telegram_id, True, admin_id=admin_id):
            return f"Пользователь {telegram_id} забанен."
        return f"Пользователь {telegram_id} не найден."

    if action == "unban_user":
        telegram_id = int(params["telegram_id"])
        if await set_user_banned(telegram_id, False, admin_id=admin_id):
            return f"Пользователь {telegram_id} разбанен."
        return f"Пользователь {telegram_id} не найден."

    if action == "maintenance_status":
        enabled = (await get_bot_setting("maintenance_mode", "0")) == "1"
        return _format_admin_ai_maintenance(enabled)

    if action == "maintenance_set":
        enabled = bool(params["enabled"])
        await set_maintenance_mode(enabled, updated_by_telegram_id=admin_id)
        return _format_admin_ai_maintenance(enabled)

    if action == "list_promos":
        return _format_admin_ai_promos(await get_admin_promo_stats())

    if action == "create_promo":
        code = str(params["code"])
        existing = await get_promo_code_by_code(code, active_only=False)
        if existing:
            return f"Промокод {existing.code} уже существует."
        promo = await create_promo_code(
            code,
            partner_name=params.get("partner_name") or code,
            partner_telegram_id=params.get("partner_telegram_id"),
            created_by_telegram_id=admin_id,
        )
        if not promo:
            return "Не удалось создать промокод."
        notes = []
        unsupported = [
            key
            for key in ("discount_percent", "limit", "bonus_credits")
            if params.get(key)
        ]
        if unsupported:
            notes.append(
                "Текущая схема промокодов хранит код и партнёра; скидка/лимит/фиксированный бонус не сохранялись."
            )
        suffix = f"\n{' '.join(notes)}" if notes else ""
        return f"Промокод {promo.code} создан и активен.{suffix}"

    if action == "deactivate_promo":
        promo = await get_promo_code_by_code(str(params["code"]), active_only=False)
        if not promo:
            return f"Промокод {params['code']} не найден."
        await set_promo_code_active(promo.id, False)
        return f"Промокод {promo.code} отключён."

    if action == "export_users":
        rows = await export_users_for_admin()
        file_bytes = _build_users_csv(rows)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        await message.answer_document(
            BufferedInputFile(file_bytes, filename=f"users_export_{stamp}.csv"),
            caption=f"Экспорт пользователей: {len(rows)} строк.",
        )
        return f"Экспорт пользователей подготовлен: {len(rows)} строк."

    if action == "analyze_logs":
        log_text, metrics = _read_admin_ai_logs(int(params.get("lines") or 250))
        return await admin_ai_service.analyze_logs(log_text, metrics)

    if action == "research_ai":
        return await admin_ai_service.research_ai(str(params.get("query") or ""))

    if action == "help":
        return "Открыта инструкция ИИ-админа."

    if action == "clear_context":
        return "Контекст ИИ-админа очищен."

    return f"Действие {action} не реализовано."


async def execute_admin_ai_plan(
    plan: dict[str, Any],
    *,
    admin_id: int,
    message: types.Message,
) -> str:
    normalized = normalize_plan(plan)
    actions = normalized.get("actions") or []
    if not actions and normalized["action"] == "bot_report":
        actions = [normalize_plan(item) for item in _default_bot_report_actions()]

    if not actions:
        return await execute_admin_ai_action(
            normalized["action"],
            normalized.get("params") or {},
            admin_id=admin_id,
            message=message,
        )

    sections = []
    for index, item in enumerate(actions, start=1):
        result = await execute_admin_ai_action(
            item["action"],
            item.get("params") or {},
            admin_id=admin_id,
            message=message,
        )
        sections.append(f"Шаг {index}: {_admin_ai_action_title(item['action'])}\n{result}")
    return "\n\n".join(sections)


def _format_admin_promocodes_text(stats: dict) -> str:
    total_amount = f"{float(stats.get('total_amount_rub') or 0):.2f}"
    lines = [
        "🎟 <b>Промокоды</b>",
        "",
        f"• Всего кодов: {_code(stats.get('total_codes', 0))}",
        f"• Активных: {_code(stats.get('active_codes', 0))}",
        f"• Использований: {_code(stats.get('usage_count', 0))}",
        f"• Начислено бонусов: {_code(stats.get('total_bonus_credits', 0))}🍌",
        f"• Оборот по промокодам: {_code(total_amount)} ₽",
        "",
        "<b>Бонусная сетка:</b>",
        *_promo_rules_lines(stats.get("bonus_by_credits")),
        "",
        "Код можно использовать много раз. Бонус считается автоматически по количеству бананов в пакете.",
    ]
    return "\n".join(lines)


def _format_admin_promo_details_text(details: dict) -> str:
    promo = details["promo"]
    status = "активен" if promo.get("is_active") else "выключен"
    partner_name = promo.get("partner_name") or "—"
    partner_tg = promo.get("partner_telegram_id") or promo.get(
        "linked_partner_telegram_id"
    )
    total_amount = f"{float(promo.get('total_amount_rub') or 0):.2f}"

    lines = [
        "🎟 <b>Промокод</b>",
        "",
        f"Код: {_code(promo.get('code'))}",
        f"Статус: {_code(status)}",
        f"Партнёр: {_code(partner_name)}",
        f"Telegram ID партнёра: {_code(partner_tg or '—')}",
        f"Использований: {_code(promo.get('usage_count', 0))}",
        f"Начислено бонусов: {_code(promo.get('total_bonus_credits', 0))}🍌",
        f"Оборот: {_code(total_amount)} ₽",
        f"Создан: {_code(_short(promo.get('created_at'), 19))}",
        "",
        "<b>Бонусная сетка:</b>",
        *_promo_rules_lines(details.get("bonus_by_credits")),
        "",
        "<b>Последние оплаты:</b>",
    ]

    redemptions = details.get("redemptions") or []
    if not redemptions:
        lines.append("• Пока нет использований")
    else:
        for row in redemptions:
            row_amount = f"{float(row.get('amount_rub') or 0):.2f}"
            lines.append(
                f"• ID {_code(row.get('telegram_id'))} "
                f"• {_code(row_amount)} ₽ "
                f"• +{_code(row.get('bonus_credits'))}🍌 "
                f"• {_code(_short(row.get('created_at'), 19))}"
            )

    return "\n".join(lines)


def _clip_multiline(value, limit: int = 1000) -> str:
    if value is None or value == "":
        return "—"
    text = str(value).strip()
    if len(text) <= limit:
        return text
    return f"{text[: limit - 1]}…"


def _prompt_author_label(prompt: dict) -> str:
    username = str(prompt.get("author_username") or "").strip()
    if username:
        return f"@{username}"

    name = " ".join(
        part
        for part in (
            str(prompt.get("author_first_name") or "").strip(),
            str(prompt.get("author_last_name") or "").strip(),
        )
        if part
    )
    if name:
        return name

    telegram_id = prompt.get("author_telegram_id")
    return f"ID {telegram_id}" if telegram_id else f"DB ID {prompt.get('author_id')}"


def _format_admin_prompts_overview(stats: dict) -> str:
    return "\n".join(
        [
            "📚 <b>Управление промптами</b>",
            "",
            f"• Всего: {_code(stats.get('total', 0))}",
            f"• На проверке: {_code(stats.get('pending', 0))}",
            f"• Опубликовано: {_code(stats.get('approved', 0))}",
            f"• Отклонено: {_code(stats.get('rejected', 0))}",
            f"• Скрыто: {_code(stats.get('deactivated', 0))}",
            f"• Публичных сейчас: {_code(stats.get('public', 0))}",
            "",
            "Выберите статус или откройте карточку по ID.",
        ]
    )


def _format_admin_prompts_list_text(
    status: str, prompts: list[dict], stats: dict, page: int
) -> str:
    title = ADMIN_PROMPT_STATUS_TITLES.get(status, status)
    total = stats.get("total" if status == "all" else status, 0)
    shown_from = ((page - 1) * ADMIN_PROMPTS_PREVIEW_LIMIT + 1) if prompts else 0
    shown_to = (page - 1) * ADMIN_PROMPTS_PREVIEW_LIMIT + len(prompts)
    lines = [
        f"📚 <b>{_html(title)}</b>",
        "",
        f"• Всего в разделе: {_code(total)}",
        f"• Страница: {_code(page)}",
        f"• Показано: {_code(f'{shown_from}-{shown_to}' if prompts else 0)}",
        "",
    ]

    if not prompts:
        lines.append("Промптов в этом разделе пока нет.")
    else:
        for prompt in prompts:
            badge = ADMIN_PROMPT_STATUS_BADGES.get(str(prompt.get("status")), "•")
            author = _prompt_author_label(prompt)
            lines.append(
                f"{badge} <code>#{prompt['id']}</code> "
                f"{_html(_short(prompt.get('title'), 44))}\n"
                f"   Автор: {_html(author)} • "
                f"категория {_code(prompt.get('category'))} • "
                f"👍 {_code(prompt.get('likes', 0))} • "
                f"исп. {_code(prompt.get('uses_count', 0))}"
            )

    return "\n".join(lines)


def _format_admin_prompt_detail_text(prompt: dict) -> str:
    status = str(prompt.get("status") or "pending")
    tags = ", ".join(str(tag) for tag in prompt.get("tags") or []) or "—"
    author = _prompt_author_label(prompt)
    preview_lines: list[str] = []
    if prompt.get("preview_url"):
        preview_lines.extend(["", f"Preview: {_code(prompt.get('preview_url'))}"])
    ai_lines: list[str] = []
    if prompt.get("ai_moderation_decision") or prompt.get("ai_moderation_reason"):
        ai_lines.extend(
            [
                "",
                "<b>AI-модерация:</b>",
                f"• Решение: {_code(prompt.get('ai_moderation_decision'))}",
                f"• Риск: {_code(prompt.get('ai_moderation_risk'))}",
                f"• Причина: {_html(_clip_multiline(prompt.get('ai_moderation_reason'), 400))}",
            ]
        )

    reject_lines: list[str] = []
    if prompt.get("reject_reason"):
        reject_lines.extend(
            [
                "",
                "<b>Причина отклонения:</b>",
                _html(_clip_multiline(prompt.get("reject_reason"), 400)),
            ]
        )

    lines = [
        "📚 <b>Карточка промпта</b>",
        "",
        f"ID: {_code(prompt.get('id'))}",
        f"Статус: {_code(status)}",
        f"Публичный: {_code('да' if prompt.get('is_public') else 'нет')}",
        f"Автор: {_html(author)}",
        f"Telegram ID: {_code(prompt.get('author_telegram_id'))}",
        f"Refcode: {_code(prompt.get('author_referral_code'))}",
        f"Создан: {_code(_short(prompt.get('created_at'), 19))}",
        "",
        f"<b>{_html(prompt.get('title') or 'Без названия')}</b>",
        _html(_clip_multiline(prompt.get("description"), 500)),
        "",
        f"Категория: {_code(prompt.get('category'))}",
        f"Модель: {_code(prompt.get('model'))}",
        f"Теги: {_html(tags)}",
        f"👍 {_code(prompt.get('likes', 0))} • использований {_code(prompt.get('uses_count', 0))}",
        *preview_lines,
        *reject_lines,
        *ai_lines,
        "",
        "<b>Prompt:</b>",
        _html(_clip_multiline(prompt.get("prompt_text"), ADMIN_PROMPT_TEXT_LIMIT)),
    ]
    return "\n".join(lines)


async def _notify_prompt_author(bot: Bot, prompt: dict, text: str) -> None:
    telegram_id = prompt.get("author_telegram_id")
    if not telegram_id:
        return
    try:
        await bot.send_message(int(telegram_id), text, parse_mode="HTML")
    except TelegramAPIError:
        logger.exception(
            "Failed to notify prompt author: prompt_id=%s telegram_id=%s",
            prompt.get("id"),
            telegram_id,
        )


def _as_float(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _money(value) -> str:
    return f"{_as_float(value):.2f}"


def _admin_finance_total_for_section(section: str, summary: dict) -> int:
    mapping = {
        "topups": "topups_count",
        "deductions": "deductions_count",
        "referrals_l1": "referrals_l1_count",
        "referrals_l2": "referrals_l2_count",
        "partner_commissions": "commission_rows_count",
        "withdrawals": "withdrawals_count",
    }
    return int(summary.get(mapping.get(section, ""), 0) or 0)


def _format_admin_finance_overview(report: dict) -> str:
    summary = report.get("summary") or {}
    promo_line = ""
    if int(summary.get("completed_promo_count", 0) or 0) > 0:
        promo_line = (
            f"• Промокоды: {_code(summary.get('completed_promo_count', 0))} оплат "
            f"на +{_code(summary.get('completed_promo_bonus_credits', 0))}🍌"
        )
    lines = [
        "📒 <b>Финансы и рефералы</b>",
        "",
        "<b>Пополнения:</b>",
        f"• Всего: {_code(summary.get('topups_count', 0))}",
        f"• Завершено: {_code(summary.get('completed_topups_count', 0))} "
        f"на {_code(_money(summary.get('completed_revenue_rub')))} ₽",
        f"• Ожидают: {_code(summary.get('pending_topups_count', 0))} "
        f"• ошибок/отмен: {_code(summary.get('failed_topups_count', 0))}",
        f"• Куплено бананов: {_code(summary.get('completed_credits', 0))}",
        "",
        "<b>Списания:</b>",
        f"• Операций: {_code(summary.get('deductions_count', 0))}",
        f"• Списано: {_code(_money(summary.get('deductions_cost')))} 🍌",
        "",
        "<b>Реферальные линии:</b>",
        f"• 1 линия: {_code(summary.get('referrals_l1_count', 0))} "
        f"(платящих: {_code(summary.get('paid_referrals_l1_count', 0))})",
        f"• 2 линия: {_code(summary.get('referrals_l2_count', 0))}",
        "",
        "<b>Партнёрские выводы:</b>",
        f"• Заявок всего: {_code(summary.get('withdrawals_count', 0))}",
        f"• В ожидании: {_code(_money(summary.get('withdrawals_requested_rub')))} ₽",
        f"• Выплачено: {_code(_money(summary.get('withdrawals_completed_rub')))} ₽",
        "",
        "Откройте нужный раздел для последних строк или скачайте XLS целиком.",
    ]
    if promo_line:
        lines.insert(7, promo_line)
    return "\n".join(lines)


def _format_admin_finance_preview_row(section: str, row: dict) -> str:
    if section == "topups":
        promo = ""
        if row.get("promo_code"):
            promo = (
                f" • 🎟 {_code(row.get('promo_code'))}"
                f" +{_code(row.get('promo_bonus_credits') or 0)}🍌"
            )
        return (
            f"• #{_html(row.get('id'))} "
            f"ID {_code(row.get('telegram_id'))} "
            f"• {_code(_money(row.get('amount_rub')))} ₽ "
            f"• {_code(row.get('credits'))}🍌 "
            f"• {_code(row.get('status'))} "
            f"• {_code(_short(row.get('created_at'), 19))}"
            f"{promo}"
        )
    if section == "deductions":
        model = row.get("model") or row.get("preset_id") or row.get("type") or row.get("source")
        return (
            f"• {_html(row.get('source'))} #{_html(row.get('id'))} "
            f"ID {_code(row.get('telegram_id'))} "
            f"• {_code(_money(row.get('cost')))}🍌 "
            f"• {_code(row.get('status'))} "
            f"• {_code(_short(model, 28))} "
            f"• {_code(_short(row.get('created_at'), 19))}"
        )
    if section == "referrals_l1":
        return (
            f"• {_code(row.get('referrer_telegram_id'))} → "
            f"{_code(row.get('referred_telegram_id'))} "
            f"• оплат {_code(row.get('payments_count'))} "
            f"• {_code(_money(row.get('paid_rub')))} ₽ "
            f"• 2 линия {_code(row.get('subrefs_count'))}"
        )
    if section == "referrals_l2":
        return (
            f"• {_code(row.get('root_partner_telegram_id'))} → "
            f"{_code(row.get('line1_telegram_id'))} → "
            f"{_code(row.get('line2_telegram_id'))} "
            f"• оплат {_code(row.get('payments_count'))} "
            f"• {_code(_money(row.get('paid_rub')))} ₽"
        )
    if section == "partner_commissions":
        return (
            f"• tx#{_html(row.get('transaction_id'))} "
            f"payer {_code(row.get('payer_telegram_id'))} "
            f"• {_code(_money(row.get('amount_rub')))} ₽ "
            f"• L1 {_code(row.get('level1_partner_telegram_id'))}: "
            f"{_code(_money(row.get('level1_commission_rub')))} ₽ "
            f"• L2 {_code(row.get('level2_partner_telegram_id') or '—')}: "
            f"{_code(_money(row.get('level2_commission_rub')))} ₽"
        )
    if section == "withdrawals":
        return (
            f"• #{_html(row.get('id'))} "
            f"ID {_code(row.get('telegram_id'))} "
            f"• {_code(_money(row.get('amount_rub')))} ₽ "
            f"• {_code(row.get('status'))} "
            f"• {_code(_short(row.get('method'), 24))} "
            f"• {_code(_short(row.get('created_at'), 19))}"
        )
    return f"• {_code(row)}"


def _format_admin_finance_section_text(section: str, report: dict) -> str:
    title = ADMIN_FINANCE_SECTION_TITLES.get(section, section)
    rows = report.get(section) or []
    summary = report.get("summary") or {}
    total = _admin_finance_total_for_section(section, summary)
    lines = [
        f"📒 <b>{_html(title)}</b>",
        "",
        f"• Всего строк: {_code(total)}",
        f"• Показано: {_code(min(len(rows), 10))} из {_code(len(rows))}",
        "",
    ]
    if section == "partner_commissions":
        lines.extend(
            [
                ("Начисления взяты из журнала; при отсутствии записи использованы "
                 "условия платежа или прежние 30%/7%."),
                "",
            ]
        )

    if not rows:
        lines.append("Нет данных в этом разделе.")
    else:
        for row in rows[:10]:
            lines.append(_format_admin_finance_preview_row(section, row))

    lines.extend(["", "Для полной детализации скачайте XLS раздела."])
    return "\n".join(lines)


def _xls_cell_limit(key: str) -> int:
    return ADMIN_FINANCE_LONG_CELL_LIMITS.get(key, 8000)


def _xls_safe(value, max_chars: int = 8000) -> str:
    if value is None:
        text = ""
    elif isinstance(value, float):
        text = f"{value:.2f}"
    else:
        text = str(value)
    text = text.replace("\x00", "")
    if len(text) > max_chars:
        text = f"{text[: max_chars - 3]}..."
    if text[:1] in {"=", "+", "-", "@"}:
        text = f"'{text}"
    return html_utils.escape(text)


def _build_admin_finance_xls(report: dict, section: str) -> tuple[bytes, str]:
    if section == "all":
        section_keys = ADMIN_FINANCE_SECTION_ORDER
        title = "Финансово-реферальный отчёт"
        file_suffix = "all"
    else:
        section_keys = [section]
        title = ADMIN_FINANCE_SECTION_TITLES.get(section, section)
        file_suffix = section

    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    parts = [
        "\ufeff<html><head><meta charset=\"utf-8\">",
        "<style>",
        "body{font-family:Arial,sans-serif;font-size:12px}",
        "table{border-collapse:collapse;margin-bottom:24px}",
        "th,td{border:1px solid #999;padding:4px;vertical-align:top}",
        "th{background:#e8eef7;font-weight:bold}",
        "td{mso-number-format:'\\@'}",
        "</style></head><body>",
        f"<h1>{_xls_safe(title)}</h1>",
        f"<p>Сформировано: {_xls_safe(generated_at)}. "
        f"Лимит строк на раздел: {_xls_safe(report.get('limit'))}.</p>",
    ]

    for section_key in section_keys:
        rows = report.get(section_key) or []
        columns = ADMIN_FINANCE_COLUMNS[section_key]
        parts.append(
            f"<h2>{_xls_safe(ADMIN_FINANCE_SECTION_TITLES[section_key])}</h2>"
        )
        parts.append("<table><thead><tr>")
        for _, label in columns:
            parts.append(f"<th>{_xls_safe(label)}</th>")
        parts.append("</tr></thead><tbody>")
        if not rows:
            parts.append(
                f"<tr><td colspan=\"{len(columns)}\">Нет данных</td></tr>"
            )
        else:
            for row in rows:
                parts.append("<tr>")
                for key, _ in columns:
                    parts.append(
                        f"<td>{_xls_safe(row.get(key), _xls_cell_limit(key))}</td>"
                    )
                parts.append("</tr>")
        parts.append("</tbody></table>")

    notes = report.get("notes") or []
    if notes:
        parts.append("<h2>Примечания</h2><ul>")
        for note in notes:
            parts.append(f"<li>{_xls_safe(note)}</li>")
        parts.append("</ul>")

    parts.append("</body></html>")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"admin_finance_{file_suffix}_{stamp}.xls"
    return "".join(parts).encode("utf-8"), filename


def _xls_yes_no(value: Any) -> str:
    return "да" if bool(value) else "нет"


def _build_admin_partner_xls(report: dict) -> tuple[bytes, str]:
    overview = report.get("overview") or {}
    payments_summary = report.get("payments_summary") or {}
    limits = report.get("limits") or {}
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    summary_rows = [
        ("Telegram ID партнёра", report.get("telegram_id")),
        ("Рефкод", report.get("referral_code") or "—"),
        ("Активировал партнёрку", _xls_yes_no(report.get("is_partner"))),
        ("Активирована", report.get("partner_agreed_at") or "—"),
        ("1 уровень", overview.get("level1_count", 0)),
        ("2 уровень", overview.get("level2_count", 0)),
        ("Оплат по 1 уровню", payments_summary.get("payments_count", 0)),
        ("Выручка по оплатам 1 уровня, ₽", payments_summary.get("paid_rub", 0)),
        ("Куплено бананов 1 уровнем", payments_summary.get("paid_credits", 0)),
        ("Баланс к выводу, ₽", overview.get("balance_rub", 0)),
        ("Выведено, ₽", overview.get("withdrawn_rub", 0)),
        ("Оборот партнёра, ₽", overview.get("total_revenue_rub", 0)),
        ("Лимит рефералов в файле", limits.get("referrals", "")),
        ("Лимит оплат в файле", limits.get("payments", "")),
    ]

    parts = [
        "\ufeff<html><head><meta charset=\"utf-8\">",
        "<style>",
        "body{font-family:Arial,sans-serif;font-size:12px}",
        "table{border-collapse:collapse;margin-bottom:24px}",
        "th,td{border:1px solid #999;padding:4px;vertical-align:top}",
        "th{background:#e8eef7;font-weight:bold}",
        "td{mso-number-format:'\\@'}",
        "</style></head><body>",
        f"<h1>Отчёт по партнёру {_xls_safe(report.get('telegram_id'))}</h1>",
        f"<p>Сформировано: {_xls_safe(generated_at)}.</p>",
        "<h2>Сводка</h2><table><tbody>",
    ]
    for label, value in summary_rows:
        parts.append(
            f"<tr><th>{_xls_safe(label)}</th><td>{_xls_safe(value)}</td></tr>"
        )
    parts.append("</tbody></table>")

    referrals = report.get("referrals") or []
    parts.append("<h2>Прямые рефералы</h2><table><thead><tr>")
    for _, label in ADMIN_PARTNER_REFERRAL_XLS_COLUMNS:
        parts.append(f"<th>{_xls_safe(label)}</th>")
    parts.append("</tr></thead><tbody>")
    if not referrals:
        parts.append(
            f"<tr><td colspan=\"{len(ADMIN_PARTNER_REFERRAL_XLS_COLUMNS)}\">Нет прямых рефералов</td></tr>"
        )
    else:
        for referral in referrals:
            parts.append("<tr>")
            for key, _ in ADMIN_PARTNER_REFERRAL_XLS_COLUMNS:
                value = _xls_yes_no(referral.get(key)) if key == "has_paid" else referral.get(key)
                parts.append(f"<td>{_xls_safe(value)}</td>")
            parts.append("</tr>")
    parts.append("</tbody></table>")

    payments = report.get("payments") or []
    parts.append("<h2>Оплаты 1 уровня</h2><table><thead><tr>")
    for _, label in ADMIN_PARTNER_PAYMENT_XLS_COLUMNS:
        parts.append(f"<th>{_xls_safe(label)}</th>")
    parts.append("</tr></thead><tbody>")
    if not payments:
        parts.append(
            f"<tr><td colspan=\"{len(ADMIN_PARTNER_PAYMENT_XLS_COLUMNS)}\">Нет оплат 1 уровня</td></tr>"
        )
    else:
        for payment in payments:
            parts.append("<tr>")
            for key, _ in ADMIN_PARTNER_PAYMENT_XLS_COLUMNS:
                parts.append(f"<td>{_xls_safe(payment.get(key), _xls_cell_limit(key))}</td>")
            parts.append("</tr>")
    parts.append("</tbody></table>")

    parts.append("</body></html>")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"partner_{report.get('telegram_id')}_level1_payments_{stamp}.xls"
    return "".join(parts).encode("utf-8"), filename


def _caption_admin_message(message: types.Message | None) -> bool:
    return bool(message and message.from_user and message.chat.type == "private"
                and message.chat.id == message.from_user.id and is_admin(message.from_user.id))


async def _show_share_caption(message: types.Message, *, saved: bool = False) -> None:
    from bot.services.feed_share_caption import get_share_caption

    title = "Текст публикаций сохранён. Новые посты будут использовать его.\n\n" if saved else ""
    await message.answer(
        title + "Текущий текст публикаций:\n\n" + await get_share_caption(),
        parse_mode=None,
        reply_markup=types.InlineKeyboardMarkup(inline_keyboard=[[
            types.InlineKeyboardButton(text="✏️ Изменить текст", callback_data="admin_share_caption_edit"),
        ]]),
    )


@router.callback_query(F.data == "admin_share_caption")
async def admin_share_caption(callback: types.CallbackQuery):
    if (not isinstance(callback.message, types.Message) or callback.message.chat.type != "private"
            or callback.message.chat.id != callback.from_user.id or not is_admin(callback.from_user.id)):
        await callback.answer("Только для администратора", show_alert=True)
        return
    await _show_share_caption(callback.message)
    await callback.answer()


@router.callback_query(F.data == "admin_share_caption_edit")
async def edit_admin_share_caption(callback: types.CallbackQuery, state: FSMContext):
    from bot.services.feed_share_caption import MAX_CAPTION

    if (not isinstance(callback.message, types.Message) or callback.message.chat.type != "private"
            or callback.message.chat.id != callback.from_user.id or not is_admin(callback.from_user.id)):
        await callback.answer("Только для администратора", show_alert=True)
        return
    await state.set_state(AdminStates.waiting_share_caption)
    prompt = await callback.message.answer(
        f"Ответьте на это сообщение новым текстом публикации (до {MAX_CAPTION} символов). "
        "Переносы строк сохранятся. Для отмены отправьте /share_caption cancel.",
        parse_mode=None,
        reply_markup=types.ForceReply(input_field_placeholder="Новый текст публикаций"),
    )
    await state.update_data(share_caption_prompt_id=prompt.message_id)
    await callback.answer()


async def _save_admin_share_caption(message: types.Message, value: str, *, state: FSMContext | None = None):
    from bot.services.feed_share_caption import save_share_caption

    try:
        if not await save_share_caption(value, message.from_user.id):
            await message.answer("Текст не сохранился. Попробуйте ещё раз.", parse_mode=None)
            return
    except ValueError as exc:
        await message.answer(f"{exc} Попробуйте ещё раз.", parse_mode=None)
        return
    if state is not None and await state.get_state() == AdminStates.waiting_share_caption.state:
        await state.clear()
    await _show_share_caption(message, saved=True)


@router.message(Command("share_caption"))
async def cmd_share_caption(message: types.Message, state: FSMContext | None = None):
    from bot.services.feed_share_caption import DEFAULT_CAPTION

    if not _caption_admin_message(message):
        return
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) == 1:
        await _show_share_caption(message)
    elif len(parts) == 2 and parts[1] == "cancel":
        if state is not None and await state.get_state() == AdminStates.waiting_share_caption.state:
            await state.clear()
        await _show_share_caption(message)
    elif len(parts) == 2 and parts[1] == "reset":
        await _save_admin_share_caption(message, DEFAULT_CAPTION, state=state)
    elif len(parts) == 3 and parts[1] == "set":
        await _save_admin_share_caption(message, parts[2], state=state)
    else:
        await message.answer("Нажмите «Изменить текст» и ответьте новым текстом.", parse_mode=None)
        await _show_share_caption(message)


@router.message(AdminStates.waiting_share_caption, F.text, F.reply_to_message)
async def receive_admin_share_caption(message: types.Message, state: FSMContext):
    if not _caption_admin_message(message):
        return
    reply = message.reply_to_message
    state_data = await state.get_data()
    if (not reply or not reply.from_user or reply.from_user.id != message.bot.id
            or reply.message_id != state_data.get("share_caption_prompt_id")):
        await message.answer("Ответьте на последнее сообщение с запросом текста.", parse_mode=None)
        return
    await _save_admin_share_caption(message, message.text or "", state=state)


@router.message(Command("referral_notifications_config"))
async def cmd_referral_notifications_config(message: types.Message) -> None:
    """Manage validated referral notification settings through the admin router."""
    if not message.from_user or not is_admin(message.from_user.id):
        await message.answer("⛔ Только для администратора.")
        return
    from dataclasses import asdict
    from io import BytesIO

    from bot.referral_notifications import (
        get_referral_notification_settings,
        reset_referral_notification_settings,
        save_referral_notification_settings,
    )

    usage = (
        "/referral_notifications_config — скачать текущие настройки JSON\n"
        "/referral_notifications_config set JSON — сохранить настройки\n"
        "Или ответьте командой с set на текст или JSON-файл (до 12000 символов).\n"
        "/referral_notifications_config reset — вернуть стандартные настройки.\n"
        "Поля: poll_seconds, batch_delay_seconds, lease_seconds, max_attempts, "
        "attached_template, bonus_template.\n"
        "В шаблонах разрешены только {identity} и {bonus}. "
        "Тексты уже поставленных в очередь уведомлений не изменятся."
    )
    parts = str(message.text or "").split(maxsplit=2)
    action = parts[1].lower() if len(parts) > 1 else ""
    try:
        if not action:
            current = await get_referral_notification_settings()
            payload = json.dumps(asdict(current), ensure_ascii=False, indent=2, allow_nan=False)
            await message.answer_document(
                document=BufferedInputFile(
                    payload.encode("utf-8"), filename="referral-notifications-config.json"
                ),
                caption="Текущие настройки реферальных уведомлений.",
            )
            await message.answer(usage, parse_mode=None)
            return
        if action == "reset" and len(parts) == 2:
            await reset_referral_notification_settings(admin_id=message.from_user.id)
        elif action == "set":
            reply = message.reply_to_message
            if len(parts) == 3:
                payload = parts[2]
            elif reply and getattr(reply, "document", None):
                payload = ""  # Documents use the bounded streaming branch below.
            else:
                payload = str(reply.text or reply.caption or "") if reply else ""
            document = getattr(reply, "document", None) if reply else None
            if not payload and document is not None:
                size = getattr(document, "file_size", None)
                if type(size) is not int or not 0 < size <= 48_000:
                    raise ValueError("JSON document is too large or has no bounded size")

                class BoundedConfigBuffer(BytesIO):
                    def write(self, data):
                        if self.tell() + len(data) > 48_000:
                            raise ValueError("JSON document exceeds its byte limit")
                        return super().write(data)

                with BoundedConfigBuffer() as destination:
                    await message.bot.download(document, destination=destination, timeout=10)
                    payload = destination.getvalue().decode("utf-8")
            if not payload.strip() or len(payload) > 12_000:
                await message.answer(
                    "Передайте JSON настроек длиной от 1 до 12000 символов.\n\n" + usage,
                    parse_mode=None,
                )
                return
            await save_referral_notification_settings(payload, admin_id=message.from_user.id)
        else:
            await message.answer(usage, parse_mode=None)
            return
    except ValueError:
        await message.answer(
            "Некорректные настройки: проверьте JSON, поля, диапазоны значений "
            "и шаблоны уведомлений.\n\n" + usage,
            parse_mode=None,
        )
        return
    except Exception as exc:  # noqa: BLE001 - admin boundary logs sanitized error types only
        logger.error(
            "Referral notification settings command failed: admin_id=%s action=%s error_type=%s",
            message.from_user.id,
            action if action in {"set", "reset"} else "read" if not action else "usage",
            type(exc).__name__,
        )
        await message.answer("Не удалось обработать настройки. Попробуйте позже.")
        return
    logger.info(
        "Referral notification settings updated: admin_id=%s action=%s",
        message.from_user.id, action,
    )
    await message.answer("Настройки реферальных уведомлений сохранены.")


@router.message(Command("seedance25_edit_prompt"))
async def cmd_seedance25_edit_prompt(message: types.Message) -> None:
    """Manage the direct-edit default through the existing audited settings store."""
    if not message.from_user or not is_admin(message.from_user.id):
        await message.answer("⛔ Только для администратора.")
        return
    from bot.services.seedance25_identity import (
        get_identity_edit_template,
        reset_identity_edit_template,
        save_identity_edit_template,
    )

    usage = (
        "/seedance25_edit_prompt — скачать шаблон прямой замены\n"
        "/seedance25_edit_prompt set ТЕКСТ — сохранить шаблон\n"
        "Можно ответить этой командой с set на сообщение с шаблоном.\n"
        "/seedance25_edit_prompt reset — вернуть стандартный шаблон.\n"
        "В шаблоне нужны @Video1 и {identity_images}. Полные промпты пользователей не оборачиваются."
    )
    parts = str(message.text or "").split(maxsplit=2)
    action = parts[1].lower() if len(parts) > 1 else ""
    try:
        if not action:
            current = await get_identity_edit_template()
            await message.answer_document(
                document=BufferedInputFile(current.encode("utf-8"), filename="seedance25-direct-edit.txt"),
                caption="Прямая замена: фото + исходное видео. Без генерации промежуточных кадров.",
            )
            await message.answer(usage)
            return
        if action == "reset" and len(parts) == 2:
            await reset_identity_edit_template(admin_id=message.from_user.id)
        elif action == "set":
            reply = message.reply_to_message
            content = parts[2] if len(parts) == 3 else (
                str(reply.text or reply.caption or "") if reply else ""
            )
            await save_identity_edit_template(content, admin_id=message.from_user.id)
        else:
            await message.answer(usage)
            return
    except ValueError as exc:
        await message.answer(str(exc) + "\n\n" + usage, parse_mode=None)
        return
    logger.info("Seedance direct edit template updated: admin_id=%s action=%s", message.from_user.id, action)
    await message.answer("Шаблон сохранён. Применится к следующим запускам прямой замены.")


@router.message(Command("wan3_edit_prompt"))
async def cmd_wan3_edit_prompt(message: types.Message) -> None:
    """Manage the Wan 3.0 edit prompt wrapper through audited bot settings."""
    if not message.from_user or not is_admin(message.from_user.id):
        await message.answer("⛔ Только для администратора.")
        return
    from bot.services.wan3_prime_service import (
        WAN3_EDIT_TEMPLATE_VERSION,
        get_wan3_edit_template,
        reset_wan3_edit_template,
        save_wan3_edit_template,
    )

    usage = (
        "/wan3_edit_prompt — скачать текущий шаблон правки видео\n"
        "/wan3_edit_prompt set ТЕКСТ — сохранить шаблон\n"
        "Можно ответить этой командой с set на сообщение с шаблоном.\n"
        "/wan3_edit_prompt reset — вернуть стандартный шаблон.\n"
        "В шаблоне нужны Video1 и {instruction}. Сырой пользовательский текст хранится отдельно."
    )
    parts = str(message.text or "").split(maxsplit=2)
    action = parts[1].lower() if len(parts) > 1 else ""
    try:
        if not action:
            current = await get_wan3_edit_template()
            await message.answer_document(
                document=BufferedInputFile(current.encode("utf-8"), filename=f"wan3-edit-{WAN3_EDIT_TEMPLATE_VERSION}.txt"),
                caption="Wan 3.0 Video Prime: шаблон правки исходного Video1.",
            )
            await message.answer(usage)
            return
        if action == "reset" and len(parts) == 2:
            await reset_wan3_edit_template(admin_id=message.from_user.id)
        elif action == "set":
            reply = message.reply_to_message
            content = parts[2] if len(parts) == 3 else (
                str(reply.text or reply.caption or "") if reply else ""
            )
            await save_wan3_edit_template(content, admin_id=message.from_user.id)
        else:
            await message.answer(usage)
            return
    except ValueError as exc:
        await message.answer(str(exc) + "\n\n" + usage, parse_mode=None)
        return
    logger.info("Wan 3.0 edit template updated: admin_id=%s action=%s", message.from_user.id, action)
    await message.answer("Шаблон Wan 3.0 сохранён. Применится к следующим запускам правки видео.")


@router.message(Command("gemini_photo_prompt"))
async def cmd_gemini_photo_prompt(message: types.Message) -> None:
    """Inspect or edit Gemini-only photo instructions with an audited setting."""
    if not message.from_user or not is_admin(message.from_user.id):
        await message.answer("⛔ Только для администратора.")
        return
    from bot.services.gemini_photo_instructions import (
        get_photo_instructions,
        reset_photo_instructions,
        save_photo_instructions,
    )

    usage = (
        "/gemini_photo_prompt — скачать текущие инструкции\n"
        "/gemini_photo_prompt set ТЕКСТ — заменить инструкции\n"
        "Или ответьте командой /gemini_photo_prompt set на сообщение с инструкциями.\n"
        "/gemini_photo_prompt reset — вернуть стандартные инструкции."
    )
    parts = str(message.text or "").split(maxsplit=2)
    action = parts[1].lower() if len(parts) > 1 else ""
    if not action:
        current = await get_photo_instructions()
        await message.answer_document(
            document=BufferedInputFile(
                current.encode("utf-8"), filename="gemini-photo-instructions.txt"
            ),
            caption="Инструкции Gemini для анализа фото. Формат JSON задаётся отдельно.",
        )
        await message.answer(usage)
        return
    if action == "reset" and len(parts) == 2:
        await reset_photo_instructions(admin_id=message.from_user.id)
    elif action == "set":
        reply = message.reply_to_message
        content = parts[2] if len(parts) == 3 else (
            str(reply.text or reply.caption or "") if reply else ""
        )
        try:
            await save_photo_instructions(content, admin_id=message.from_user.id)
        except ValueError as exc:
            await message.answer(str(exc) + "\n\n" + usage)
            return
    else:
        await message.answer(usage)
        return
    logger.info(
        "Gemini photo instructions updated: admin_id=%s action=%s",
        message.from_user.id,
        action,
    )
    await message.answer("Инструкции Gemini сохранены. Применятся к следующему анализу фото.")


@router.message(Command("analysis_provider"))
async def cmd_analysis_provider(message: types.Message) -> None:
    """Inspect or change the shared photo/video analyzer without a release."""
    if not message.from_user or not is_admin(message.from_user.id):
        await message.answer("⛔ Только для администратора.")
        return
    from bot.database import set_bot_setting
    from bot.services.kie_gemini31_service import (
        MEDIA_ANALYSIS_PROVIDERS,
        media_analysis_provider,
    )

    parts = str(message.text or "").split()
    if len(parts) > 1:
        provider = parts[1].lower()
        if len(parts) != 2 or provider not in MEDIA_ANALYSIS_PROVIDERS:
            await message.answer(
                "Используйте /analysis_provider kie_gemini31 или /analysis_provider qwen38"
            )
            return
        await set_bot_setting(
            "media_analysis_provider",
            provider,
            updated_by_telegram_id=message.from_user.id,
        )
        logger.info(
            "Media analysis provider updated: admin_id=%s provider=%s",
            message.from_user.id,
            provider,
        )
    current = await media_analysis_provider()
    await message.answer(
        f"Анализ фото и видео: {current}\n"
        "/analysis_provider kie_gemini31 — Gemini 3.1 Pro через KIE\n"
        "/analysis_provider qwen38 — Qwen через OpenRouter"
    )


@router.message(Command("admin"))
async def cmd_admin(message: types.Message):
    """Открывает админ-панель"""
    if not is_admin(message.from_user.id):
        await message.answer(
            "⛔ У вас нет доступа к админ-панели.",
            reply_markup=get_main_menu_button_keyboard(),
        )
        return

    stats = await get_admin_stats()
    subscription_required = await is_channel_subscription_required()
    text = _format_admin_panel_text(stats, subscription_required)

    await message.answer(
        text,
        reply_markup=get_admin_keyboard(subscription_required),
        parse_mode="HTML",
    )


@router.message(Command("admin_ai"))
async def cmd_admin_ai(message: types.Message, state: FSMContext):
    """Открывает ИИ-админа."""
    if not is_admin(message.from_user.id):
        await message.answer(
            "⛔ У вас нет доступа к ИИ-админу.",
            reply_markup=get_main_menu_button_keyboard(),
        )
        return

    await state.set_state(AdminStates.waiting_ai_request)
    await message.answer(
        _format_admin_ai_intro(),
        reply_markup=_admin_ai_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "admin_ai")
async def admin_ai_open(callback: types.CallbackQuery, state: FSMContext):
    """Открывает ИИ-админа из панели."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await state.set_state(AdminStates.waiting_ai_request)
    await callback.message.edit_text(
        _format_admin_ai_intro(),
        reply_markup=_admin_ai_keyboard(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "admin_ai_help")
async def admin_ai_help(callback: types.CallbackQuery, state: FSMContext):
    """Показывает инструкцию ИИ-админа."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await state.set_state(AdminStates.waiting_ai_request)
    await callback.message.edit_text(
        _format_admin_ai_help_text(),
        reply_markup=_admin_ai_keyboard(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(AdminStates.waiting_ai_request)
async def admin_ai_process_request(message: types.Message, state: FSMContext):
    """Строит и выполняет безопасный план по текстовому запросу админа."""
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа")
        await state.clear()
        return

    request = (message.text or "").strip()
    if not request:
        await message.answer(
            "Напишите задачу текстом.",
            reply_markup=_admin_ai_keyboard(),
        )
        return

    await message.bot.send_chat_action(message.chat.id, "typing")
    data = await state.get_data()
    memory = list(data.get("admin_ai_memory") or [])
    plan = await admin_ai_service.plan_action(
        request,
        context={
            "admin_id": message.from_user.id,
            "session_memory": memory[-6:],
            "maintenance_mode": await get_bot_setting("maintenance_mode", "0"),
        },
    )
    plan = normalize_plan(plan)
    error = validate_plan(plan)
    if error:
        await message.answer(
            f"⚠️ {_html(error)}",
            reply_markup=_admin_ai_keyboard(),
            parse_mode="HTML",
        )
        return

    if plan["action"] == "clear_context":
        await state.update_data(admin_ai_memory=[], admin_ai_plan=None)
        await message.answer(
            "✅ Контекст ИИ-админа очищен.",
            reply_markup=_admin_ai_keyboard(),
        )
        return

    if plan["action"] == "help":
        await message.answer(
            _format_admin_ai_help_text(),
            reply_markup=_admin_ai_keyboard(),
            parse_mode="HTML",
        )
        return

    if plan.get("requires_confirmation"):
        await state.update_data(admin_ai_plan=plan, admin_ai_request=request)
        await state.set_state(AdminStates.confirming_ai_action)
        await message.answer(
            _format_admin_ai_plan_preview(plan),
            reply_markup=_admin_ai_confirm_keyboard(),
            parse_mode="HTML",
        )
        return

    result = await execute_admin_ai_plan(
        plan,
        admin_id=message.from_user.id,
        message=message,
    )
    await _remember_admin_ai_context(
        state,
        request=request,
        plan=plan,
        result=result,
    )
    await state.set_state(AdminStates.waiting_ai_request)
    await _send_admin_ai_result(message, result)


@router.callback_query(F.data == "admin_ai_confirm")
async def admin_ai_confirm(callback: types.CallbackQuery, state: FSMContext):
    """Выполняет подтверждённый план ИИ-админа."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    data = await state.get_data()
    plan = normalize_plan(data.get("admin_ai_plan"))
    request = str(data.get("admin_ai_request") or "")
    if not plan or plan.get("action") == "unknown":
        await callback.message.edit_text(
            "❌ План не найден. Напишите задачу заново.",
            reply_markup=_admin_ai_keyboard(),
        )
        await state.set_state(AdminStates.waiting_ai_request)
        await callback.answer()
        return

    error = validate_plan(plan)
    if error:
        await callback.message.edit_text(
            f"⚠️ {_html(error)}",
            reply_markup=_admin_ai_keyboard(),
            parse_mode="HTML",
        )
        await state.set_state(AdminStates.waiting_ai_request)
        await callback.answer()
        return

    await state.update_data(admin_ai_plan=None)
    await state.set_state(AdminStates.waiting_ai_request)
    await callback.message.edit_text("🤖 Выполняю план ИИ-админа...")
    result = await execute_admin_ai_plan(
        plan,
        admin_id=callback.from_user.id,
        message=callback.message,
    )
    await _remember_admin_ai_context(
        state,
        request=request,
        plan=plan,
        result=result,
    )
    await callback.message.edit_text(
        f"<b>🤖 ИИ-админ</b>\n\n{_html(_truncate_plain(result, ADMIN_AI_MESSAGE_LIMIT - 80))}",
        reply_markup=_admin_ai_keyboard(),
        parse_mode="HTML",
    )
    await callback.answer("Готово")


@router.callback_query(F.data == "admin_ai_cancel")
async def admin_ai_cancel(callback: types.CallbackQuery, state: FSMContext):
    """Отменяет сохранённый план ИИ-админа."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await state.update_data(admin_ai_plan=None, admin_ai_request=None)
    await state.set_state(AdminStates.waiting_ai_request)
    await callback.message.edit_text(
        "❌ План отменён. Можно написать новую задачу.",
        reply_markup=_admin_ai_keyboard(),
    )
    await callback.answer("Отменено")


@router.callback_query(F.data == "admin_reload")
async def admin_reload_presets(callback: types.CallbackQuery):
    """Перезагружает пресеты из JSON"""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    success = preset_manager.reload()
    if success:
        refresh_live_image_pricing()
    await callback.answer(
        (
            "✅ Прайс и конфиг перезагружены"
            if success
            else "❌ Не удалось перезагрузить конфиг"
        ),
        show_alert=True,
    )


@router.callback_query(F.data == "admin_required_subscription_toggle")
async def admin_required_subscription_toggle(callback: types.CallbackQuery):
    """Toggle required subscription to the public prompt channel."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    current = await is_channel_subscription_required()
    enabled = not current
    updated = await set_channel_subscription_required(
        enabled,
        updated_by_telegram_id=callback.from_user.id,
    )
    if not updated:
        await callback.answer("Не удалось обновить настройку", show_alert=True)
        return

    if not enabled:
        clear_required_subscription_cache()

    stats = await get_admin_stats()
    await callback.message.edit_text(
        _format_admin_panel_text(stats, enabled),
        reply_markup=get_admin_keyboard(enabled),
        parse_mode="HTML",
    )
    await callback.answer(
        "Проверка подписки включена" if enabled else "Проверка подписки выключена",
        show_alert=True,
    )


@router.callback_query(F.data.in_({
    "admin_christmas", "admin_christmas_enable", "admin_christmas_disable",
}))
async def admin_christmas_theme(callback: types.CallbackQuery, state: FSMContext):
    """Manage seasonal visuals without a redeploy or payment-side effects."""
    actor = callback.from_user.id
    if not is_admin(actor):
        await callback.answer("⛔ Нет доступа", show_alert=True)
        return
    await state.clear()
    action = callback.data
    try:
        if action in ("admin_christmas_enable", "admin_christmas_disable"):
            enabled = action == "admin_christmas_enable"
            if not await set_christmas_theme_enabled(actor, enabled):
                await callback.answer("Не удалось сохранить настройку", show_alert=True)
                return
        else:
            enabled = await read_christmas_theme_enabled()
    except Exception:
        logger.exception("Christmas theme admin setting failed: actor=%s", actor)
        await callback.answer("Настройка недоступна", show_alert=True)
        return

    markup = types.InlineKeyboardMarkup(inline_keyboard=[
        [types.InlineKeyboardButton(text="✅ Включить", callback_data="admin_christmas_enable")],
        [types.InlineKeyboardButton(text="⏸ Выключить", callback_data="admin_christmas_disable")],
        [types.InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")],
    ])
    await _safe_admin_edit(
        callback,
        "🎄 <b>Новогоднее оформление</b>\n\n"
        f"Статус: <b>{'включено' if enabled else 'выключено'}</b>\n"
        "Mini App и браузерная версия обновятся при следующей синхронизации.",
        reply_markup=markup,
    )
    await callback.answer("Сохранено" if action != "admin_christmas" else "")


@router.callback_query(F.data == "admin_prices")
async def admin_prices_menu(callback: types.CallbackQuery, state: FSMContext):
    """Меню управления ценами."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await state.clear()
    await callback.message.edit_text(
        "💸 <b>Управление ценами</b>\n\n" "Выберите раздел, который нужно обновить.",
        reply_markup=_admin_price_menu_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "admin_prices_packages")
async def admin_prices_packages(callback: types.CallbackQuery):
    """Список пакетов пополнения."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await callback.message.edit_text(
        "📦 <b>Пакеты пополнения</b>\n\n"
        "Выберите пакет, чтобы поменять цену в рублях или количество бананов.",
        reply_markup=_admin_packages_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "admin_prices_images")
async def admin_prices_images(callback: types.CallbackQuery):
    """Список цен на фото-модели."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await callback.message.edit_text(
        "🖼 <b>Цены на фото</b>\n\n"
        "Выберите модель и отправьте новую стоимость в бананах.",
        reply_markup=_admin_image_prices_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "admin_nb3_toggle")
async def admin_nb3_toggle(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return
    from bot.services.nano_banana_3_settings import image_ui_enabled, quality_prices
    from bot.services.neironych_nano_banana_admin_service import NanoLabError
    from bot.services.neironych_nano_banana_provider import nano_banana_3_provider

    if not image_ui_enabled():
        await callback.answer("Модель скрыта в интерфейсе.", show_alert=True)
        return
    price_config = _read_price_config()
    enabled = price_config.get("nano_banana_3", {}).get("enabled") is True
    if not enabled:
        try:
            quality_prices()
            if "nano-banana-3" not in await asyncio.wait_for(
                nano_banana_3_provider.api.available_models(), timeout=10,
            ):
                raise ValueError("model unavailable")
        except (NanoLabError, TimeoutError, ValueError, TypeError):
            await callback.answer("Задайте все три цены и убедитесь, что модель доступна.", show_alert=True)
            return
    # Re-read after the network boundary to avoid overwriting unrelated edits.
    price_config = _read_price_config()
    current = price_config.get("nano_banana_3", {}).get("enabled") is True
    if current != enabled:
        await callback.answer("Настройки изменились. Откройте раздел снова.", show_alert=True)
        return
    price_config.setdefault("nano_banana_3", {})["enabled"] = not enabled
    if not preset_manager.update_price_config(price_config):
        await callback.answer("Не удалось сохранить настройки.", show_alert=True)
        return
    logger.info("nano_banana_3_availability actor=%s enabled=%s", callback.from_user.id, not enabled)
    await callback.answer("Настройки сохранены")
    await admin_prices_images(callback)


@router.callback_query(F.data == "admin_prices_videos")
async def admin_prices_videos(callback: types.CallbackQuery):
    """Список видео-моделей с ценой за секунду."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await callback.message.edit_text(
        "🎬 <b>Цены на видео</b>\n\n"
        "Цена указана за <b>1 секунду</b>. Выберите модель для редактирования.",
        reply_markup=_admin_video_prices_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("admin_prices_videos_g_"))
async def admin_prices_videos_group(callback: types.CallbackQuery):
    """Grouped/paginated video model price list with stale page clamping."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    payload = str(callback.data or "").replace("admin_prices_videos_g_", "", 1)
    group, _, page_part = payload.partition("_p")
    try:
        page = int(page_part)
    except (TypeError, ValueError):
        page = 0
    await callback.message.edit_text(
        "🎬 <b>Цены на видео</b>\n\n"
        "Модели сгруппированы, неизвестные остаются в Other.",
        reply_markup=_admin_video_prices_keyboard(group, page),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "admin_prices_astro")
async def admin_prices_astro(callback: types.CallbackQuery, state: FSMContext):
    """Admin-only catalog of prices for the seven Astro report services."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return
    await state.clear()
    await callback.message.edit_text(
        "🪐 <b>Тарифы Astro</b>\n\n"
        "Выберите услугу и установите цену в бананах.\n\n"
        "⚠️ Пока Astro доступен только администраторам, "
        "списание баланса за отчёты отключено. "
        "Здесь настраивается прайс для будущего платного запуска.",
        reply_markup=_admin_astro_prices_keyboard(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin_price_astro_"))
async def admin_astro_price_edit(callback: types.CallbackQuery, state: FSMContext):
    """Start existing price-entry FSM; revalidate the service id server-side."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return
    service_id = str(callback.data or "").removeprefix("admin_price_astro_")
    if service_id not in ASTRO_SERVICE_LABELS:
        await callback.answer("Неизвестная услуга", show_alert=True)
        return
    old_price = get_astro_service_price(preset_manager.get_price_config(), service_id)
    await state.set_state(AdminStates.waiting_price_value)
    await state.update_data(
        price_target="astro", price_key=service_id, price_field="cost",
        current_price_value=old_price, return_to="admin_prices_astro",
    )
    title = ASTRO_SERVICE_LABELS[service_id]
    current = f"{old_price:g} 🍌" if old_price is not None else "не настроена"
    await callback.message.edit_text(
        f"🪐 <b>{title}</b>\n\n"
        f"Текущая стоимость: <code>{current}</code>\n\n"
        "Введите новую цену в бананах. Допустимы две цифры после запятой.\n"
        "Это только настройка прайса — автоматическое списание Astro отключено.",
        reply_markup=get_back_keyboard("admin_prices_astro"),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "admin_prices_partner_exchange")
async def admin_prices_partner_exchange(callback: types.CallbackQuery, state: FSMContext):
    """Экран настройки курса обмена партнёрского баланса в бананы."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await state.clear()
    current_value = preset_manager.get_partner_exchange_rub_per_credit()
    await state.set_state(AdminStates.waiting_price_value)
    await state.update_data(
        price_target="partner_exchange",
        price_key="partner_exchange",
        price_field="rub_per_credit",
        current_price_value=current_value,
        return_to="admin_prices_partner_exchange",
    )
    await callback.message.edit_text(
        "🤝 <b>Обмен партнёрского баланса</b>\n\n"
        f"Текущий курс: <code>{current_value:g}</code> ₽ → <code>1</code> 🍌\n\n"
        "Отправьте новую цену одного банана в рублях.\n"
        "Например: <code>10</code> — это 10 ₽ за 1 🍌.",
        reply_markup=get_back_keyboard("admin_prices"),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "admin_prices_video_prompt")
async def admin_prices_video_prompt(callback: types.CallbackQuery, state: FSMContext):
    """Экран настройки стоимости сервиса «видео-промпт»."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await state.clear()
    current_value = preset_manager.get_video_prompt_cost()
    await state.set_state(AdminStates.waiting_price_value)
    await state.update_data(
        price_target="service",
        price_key="video_prompt",
        price_field="cost",
        current_price_value=current_value,
        return_to="admin_prices_video_prompt",
    )
    await callback.message.edit_text(
        "🎞 <b>Видео-промпт</b>\n\n"
        f"Текущая стоимость: <code>{current_value:g}</code> 🍌\n\n"
        "Отправьте новую стоимость одним сообщением.",
        reply_markup=get_back_keyboard("admin_prices"),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("admin_video_model_"))
async def admin_video_model(callback: types.CallbackQuery):
    """Детальный экран модели: все длительности + кнопка цены/с."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    model_key = callback.data.replace("admin_video_model_", "", 1)
    video_models = _admin_video_price_models()
    model_cfg = video_models.get(model_key)
    seedance_spec = SEEDANCE_ADMIN_PRICE_MODELS.get(model_key)
    if not model_cfg and not seedance_spec and model_key not in {"kling_4", *happywan_settings.MODEL_KEYS}:
        await callback.answer("Модель не найдена", show_alert=True)
        return

    model_cfg = model_cfg or {}
    label = VIDEO_MODEL_LABELS.get(model_key, model_key)
    per_sec = _model_per_sec(model_cfg) if model_cfg else "не настроено"
    quality_costs = model_cfg.get("quality_costs", {})
    duration_costs = model_cfg.get("duration_costs", {})
    quality_order = {"480p": 0, "720p": 1, "1080p": 2, "4k": 3}

    if model_key in happywan_settings.MODEL_KEYS:
        lines = "\n".join(
            f"• {label} → {value:g}🍌/с" if value is not None else f"• {label} → не настроено"
            for _field, _quality, _direction, label, value in happywan_admin.admin_rate_rows(model_key, model_cfg)
        )
        detail = ("Ставки за секунду.\n" + lines + "\n\n"
                  + ("Пользователям открыта." if model_cfg.get("public_enabled") else "Пользователям закрыта. Для открытия заполните все ставки."))
    elif model_key == "kling_4":
        lines = "\n".join(
            f"• {label} → <code>{value}</code>🍌/с"
            if value is not None
            else f"• {label} → <i>не настроено</i>"
            for _field, _category, _quality, label, value in admin_rate_rows(model_cfg)
        )
        detail = (
            "Ставки за одну реально тарифицируемую секунду:\n"
            f"{lines}\n\n"
            "Запуск доступен после настройки всех шести ставок."
        )
    elif model_key in AVATAR_ADMIN_PRICE_MODELS:
        detail = (
            f"Расчётный слот 5с → <code>{duration_costs['5']}</code>🍌"
            "\nДлительность результата задаётся аудио. Это не тариф за секунду."
        )
    elif seedance_spec:
        lines = "\n".join(
            (
                f"• {quality} → <code>{quality_costs[quality]}</code>🍌/с"
                if quality in quality_costs
                else f"• {quality} → <i>не настроено</i>"
            )
            for quality in seedance_spec["resolutions"]
        )
        detail = f"Цены по качеству за 1 секунду:\n{lines}"
    elif quality_costs:
        lines = "\n".join(
            f"• {quality} → <code>{cost}</code>🍌/с"
            for quality, cost in sorted(
                quality_costs.items(),
                key=lambda item: (
                    quality_order.get(str(item[0]).lower(), 99),
                    str(item[0]),
                ),
            )
        )
        detail = f"Цены по качеству за 1 секунду:\n{lines}"
    elif duration_costs:
        lines = "\n".join(
            f"• {dur}с → <code>{cost}</code>🍌"
            for dur, cost in sorted(duration_costs.items(), key=lambda x: int(x[0]))
        )
        detail = (
            f"Текущие длительности:\n{lines}\n\nЦена за 1с: <code>{per_sec}</code>🍌"
        )
    else:
        base = model_cfg.get("base", model_cfg.get("cost"))
        detail = f"Базовая стоимость: <code>{base}</code>🍌"

    await callback.message.edit_text(
        f"🎬 <b>{label}</b>\n\n{detail}\n\n" "Выберите параметр для изменения:",
        reply_markup=_admin_video_model_keyboard(model_key),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.regexp(r"^admin_price_package_[a-z0-9-]+$"))
async def admin_price_package(callback: types.CallbackQuery):
    """Выбор полей пакета для редактирования."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    package_id = callback.data.replace("admin_price_package_", "", 1)
    package = preset_manager.get_package(package_id)
    if not package:
        await callback.answer("Пакет не найден", show_alert=True)
        return

    await callback.message.edit_text(
        "📦 <b>Редактирование пакета</b>\n\n"
        f"Пакет: <code>{package['name']}</code>\n"
        f"Цена: <code>{package['price_rub']}</code> ₽\n"
        f"Бананы: <code>{package['credits']}</code> 🍌\n\n"
        "Что хотите изменить?",
        reply_markup=_admin_package_fields_keyboard(package_id),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("admin_price_package_field_"))
async def admin_price_package_field(callback: types.CallbackQuery, state: FSMContext):
    """Запрашивает новое значение для поля пакета."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    prefix = "admin_price_package_field_"
    payload = callback.data[len(prefix) :]
    if payload.endswith("_price_rub"):
        package_id = payload[: -len("_price_rub")]
        field = "price_rub"
    elif payload.endswith("_credits"):
        package_id = payload[: -len("_credits")]
        field = "credits"
    else:
        package_id = payload
        field = ""
    package = preset_manager.get_package(package_id)
    if not package or field not in {"price_rub", "credits"}:
        await callback.answer("Некорректное поле", show_alert=True)
        return

    field_label = "цену в ₽" if field == "price_rub" else "количество бананов"
    current_value = package[field]
    await state.set_state(AdminStates.waiting_price_value)
    await state.update_data(
        price_target="package",
        price_key=package_id,
        price_field=field,
        current_price_value=current_value,
        return_to="admin_prices_packages",
    )

    await callback.message.edit_text(
        f"✏️ <b>Изменение пакета {package['name']}</b>\n\n"
        f"Текущее значение за {field_label}: <code>{current_value}</code>\n"
        "Отправьте новое число одним сообщением.",
        reply_markup=get_back_keyboard("admin_prices_packages"),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("admin_price_image_"))
async def admin_price_image(callback: types.CallbackQuery, state: FSMContext):
    """Запрашивает новую цену для фото-модели."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    model_key = callback.data.replace("admin_price_image_", "", 1)
    image_models = (
        preset_manager.get_price_config()
        .get("costs_reference", {})
        .get("image_models", {})
    )
    from bot.services.nano_banana_3_settings import QUALITY_PRICE_KEYS, image_ui_enabled

    if model_key in QUALITY_PRICE_KEYS.values() and not image_ui_enabled():
        await callback.answer("Модель скрыта в интерфейсе.", show_alert=True)
        return

    current_value = image_models.get(model_key)
    if current_value is None and model_key not in QUALITY_PRICE_KEYS.values():
        await callback.answer("Модель не найдена", show_alert=True)
        return

    model_label = next((f"Nano Banana 3 — {q}" for q, key in QUALITY_PRICE_KEYS.items() if key == model_key), model_key)
    current_label = current_value if current_value is not None else "не задана"
    await state.set_state(AdminStates.waiting_price_value)
    await state.update_data(
        price_target="image",
        price_key=model_key,
        price_field="cost",
        current_price_value=current_value,
        return_to="admin_prices_images",
    )

    await callback.message.edit_text(
        f"🖼 <b>Изменение цены фото-модели</b>\n\n"
        f"Модель: <code>{model_label}</code>\n"
        f"Текущая стоимость: <code>{current_label}</code> 🍌\n\n"
        "Отправьте новую стоимость одним сообщением.",
        reply_markup=get_back_keyboard("admin_prices_images"),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("admin_price_video_"))
async def admin_price_video(callback: types.CallbackQuery, state: FSMContext):
    """Запрашивает новую цену для видео-модели (конкретная длительность, base или persec)."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    payload = callback.data.replace("admin_price_video_", "", 1)
    model_key, field = payload.rsplit("_", 1)
    video_models = _admin_video_price_models()
    model = video_models.get(model_key)
    seedance_spec = SEEDANCE_ADMIN_PRICE_MODELS.get(model_key)
    if not model and not seedance_spec and model_key not in {"kling_4", *happywan_settings.MODEL_KEYS}:
        await callback.answer("Модель не найдена", show_alert=True)
        return
    model = model or {}

    model_label = VIDEO_MODEL_LABELS.get(model_key, model_key)
    return_to = f"admin_video_model_{model_key}"

    if model_key in happywan_settings.MODEL_KEYS:
        row = next((row for row in happywan_admin.admin_rate_rows(model_key, model) if row[0] == field), None)
        if row is None:
            await callback.answer("Параметр тарифа не поддерживается", show_alert=True)
            return
        _field, _quality, _direction, param_label, current_value = row
        hint_text = "Введите новую положительную ставку за секунду."
    elif model_key == "kling_4":
        row = next((row for row in admin_rate_rows(model) if row[0] == field), None)
        if row is None:
            await callback.answer("Параметр тарифа не поддерживается", show_alert=True)
            return
        _field, category, quality, label, current_value = row
        hint_text = (
            f"Введите ставку для <b>{label}</b> за одну реально тарифицируемую секунду.\n"
            f"Категория: <code>{category}</code>, качество: <code>{quality}</code>."
        )
        param_label = label
    elif model_key in AVATAR_ADMIN_PRICE_MODELS and field != "5":
        await callback.answer("Этот тарифный слот не поддерживается", show_alert=True)
        return
    elif field == "persec":
        current_value = float(_model_per_sec(model))
        hint_text = (
            "Введите новую цену за <b>1 секунду</b>.\n"
            "Все длительности будут пересчитаны автоматически."
        )
        param_label = "цена/с"
    elif field == "base":
        current_value = model.get("base", model.get("cost"))
        hint_text = "Введите новую базовую стоимость."
        param_label = "базовая цена"
    elif field.startswith("q"):
        quality = field[1:]
        if seedance_spec and quality not in seedance_spec["resolutions"]:
            await callback.answer("Это качество не поддерживается моделью", show_alert=True)
            return
        quality_costs = model.get("quality_costs") or {}
        current_value = quality_costs.get(quality)
        hint_text = f"Введите стоимость качества <b>{quality}</b> за <b>1 секунду</b>."
        param_label = f"качество {quality}"
    else:
        current_value = (model.get("duration_costs") or {}).get(field)
        hint_text = f"Введите новую стоимость для длительности <b>{field} сек</b>."
        param_label = f"{field} сек"

    if current_value is None and not (
        model_key in {"kling_4", *happywan_settings.MODEL_KEYS} or (seedance_spec and field.startswith("q"))
    ):
        await callback.answer("Цена не найдена", show_alert=True)
        return

    await state.set_state(AdminStates.waiting_price_value)
    await state.update_data(
        price_target="video",
        price_key=model_key,
        price_field=field,
        current_price_value=current_value,
        return_to=return_to,
    )

    current_text = (
        f"<code>{current_value}</code>🍌"
        if current_value is not None
        else "<i>не настроено</i>"
    )
    await callback.message.edit_text(
        f"🎬 <b>{model_label}</b> — {param_label}\n\n"
        f"Текущее значение: {current_text}\n\n"
        f"{hint_text}",
        reply_markup=get_back_keyboard(return_to),
        parse_mode="HTML",
    )


@router.message(AdminStates.waiting_price_value)
async def admin_process_price_value(message: types.Message, state: FSMContext):
    """Сохраняет новое значение цены."""
    if not is_admin(message.from_user.id):
        await state.clear()
        await message.answer("⛔ Нет доступа")
        return
    data = await state.get_data()
    target = data.get("price_target")
    key = data.get("price_key")
    field = data.get("price_field")
    current_value = data.get("current_price_value")
    return_to = data.get("return_to", "admin_prices")

    from bot.services.nano_banana_3_settings import QUALITY_PRICE_KEYS, image_ui_enabled

    if target == "image" and key in QUALITY_PRICE_KEYS.values() and not image_ui_enabled():
        await state.clear()
        await message.answer("Модель скрыта в интерфейсе. Откройте раздел цен заново.")
        return

    try:
        # Astro accepts fractional prices even when the previous price is an integer.
        new_value = _parse_price_value(
            message.text or "",
            None if target == "astro" or (target == "image" and key in QUALITY_PRICE_KEYS.values()) else current_value,
        )
        if target == "astro":
            old_value = await update_astro_service_price(
                preset_manager, key, new_value, expected_old=current_value,
            )
            logger.info(
                "astro_admin_price_changed actor_id=%s service=%s old=%s new=%s",
                message.from_user.id, key, old_value, new_value,
            )
        elif target == "video" and key in happywan_settings.MODEL_KEYS:
            old_value = await happywan_admin.update_model_config(preset_manager, key, field=field, value=new_value, expected_old=current_value)
            logger.info("HappyWan rate updated: actor=%s model=%s field=%s old=%s new=%s", message.from_user.id, key, field, old_value, new_value)
        else:
            old_value = _update_price_value(target, key, field, new_value)
        if target == "video" and key == "kling_4" and field in ADMIN_RATE_FIELDS:
            category, quality, _label = ADMIN_RATE_FIELDS[field]
            logger.info(
                "Kling4 retail rate updated: actor=%s category=%s quality=%s old=%s new=%s",
                message.from_user.id,
                category,
                quality,
                old_value,
                new_value,
            )
    except ValueError as exc:
        is_stale = (target == "astro" or (target == "video" and key in happywan_settings.MODEL_KEYS)) and "changed" in str(exc)
        error_text = "❌ Неверное значение. Отправьте положительное число."
        if is_stale and target == "video":
            error_text = "⚠️ Цена уже изменилась. Откройте модель снова."
        if target == "astro":
            error_text = (
                "⚠️ Цена уже изменилась в другой сессии. Откройте услугу снова."
                if is_stale else
                "❌ Неверная цена. Введите положительное число не более чем с двумя знаками после запятой."
            )
        await message.answer(error_text, reply_markup=get_back_keyboard(return_to))
        if is_stale:
            await state.clear()
        return
    except Exception as e:
        logger.exception("Failed to update price: %s", e)
        await message.answer(
            "❌ Не удалось обновить цену.",
            reply_markup=get_back_keyboard(return_to),
        )
        await state.clear()
        return

    field = data.get("price_field", "")
    if field == "persec":
        success_text = (
            "✅ <b>Цена за секунду обновлена</b>\n\n"
            f"Было: <code>{old_value}</code>🍌/с\n"
            f"Стало: <code>{new_value}</code>🍌/с\n\n"
            "Все длительности пересчитаны автоматически."
        )
    else:
        old_text = (
            f"<code>{old_value}</code>"
            if old_value is not None
            else "<i>не настроено</i>"
        )
        success_text = (
            "✅ <b>Цена обновлена</b>\n\n"
            f"Было: {old_text}\n"
            f"Стало: <code>{new_value}</code>"
        )

    if target == "astro":
        success_text += "\n\nЦена сохранена. Списания за Astro пока выключены."

    await message.answer(
        success_text,
        reply_markup=get_back_keyboard(return_to),
        parse_mode="HTML",
    )
    await state.clear()


@router.callback_query(F.data == "admin_promocodes")
async def admin_promocodes_menu(callback: types.CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await state.clear()
    stats = await get_admin_promo_stats()
    await callback.message.edit_text(
        _format_admin_promocodes_text(stats),
        reply_markup=_admin_promocodes_keyboard(stats.get("promocodes", [])),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "admin_promo_create")
async def admin_promo_create_prompt(callback: types.CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await state.set_state(AdminStates.waiting_promo_code_value)
    await state.update_data(promo_admin_action="create")
    await callback.message.edit_text(
        "➕ <b>Создание промокода</b>\n\n"
        "Отправьте данные в формате:\n"
        "<code>CODE | Имя партнёра | Telegram ID</code>\n\n"
        "Telegram ID можно не указывать:\n"
        "<code>MARIA | Мария</code>\n\n"
        "Код будет многоразовым, а бонусы начислятся по количеству бананов в пакете автоматически.",
        reply_markup=get_back_keyboard("admin_promocodes"),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "admin_promo_lookup")
async def admin_promo_lookup_prompt(callback: types.CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await state.set_state(AdminStates.waiting_promo_code_value)
    await state.update_data(promo_admin_action="lookup")
    await callback.message.edit_text(
        "🔎 <b>Поиск промокода</b>\n\nОтправьте код одним сообщением.",
        reply_markup=get_back_keyboard("admin_promocodes"),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(AdminStates.waiting_promo_code_value)
async def admin_process_promo_code_value(message: types.Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа")
        await state.clear()
        return

    data = await state.get_data()
    action = data.get("promo_admin_action")

    if action == "lookup":
        promo = await get_promo_code_by_code(message.text or "", active_only=False)
        if not promo:
            await message.answer(
                "❌ Промокод не найден.",
                reply_markup=get_back_keyboard("admin_promocodes"),
            )
            return
        details = await get_promo_code_details(promo.id)
        await message.answer(
            _format_admin_promo_details_text(details),
            reply_markup=_admin_promo_detail_keyboard(details["promo"]),
            parse_mode="HTML",
        )
        await state.clear()
        return

    try:
        code, partner_name, partner_telegram_id = _parse_promo_create_payload(
            message.text or ""
        )
    except (TypeError, ValueError):
        await message.answer(
            "❌ Не получилось разобрать данные.\n\n"
            "Используйте формат: <code>CODE | Имя партнёра | Telegram ID</code>",
            reply_markup=get_back_keyboard("admin_promocodes"),
            parse_mode="HTML",
        )
        return

    existing = await get_promo_code_by_code(code, active_only=False)
    if existing:
        await message.answer(
            f"❌ Промокод <code>{existing.code}</code> уже существует.",
            reply_markup=get_back_keyboard("admin_promocodes"),
            parse_mode="HTML",
        )
        await state.clear()
        return

    promo = await create_promo_code(
        code,
        partner_name=partner_name,
        partner_telegram_id=partner_telegram_id,
        created_by_telegram_id=message.from_user.id,
    )
    if not promo:
        await message.answer(
            "❌ Не удалось создать промокод.",
            reply_markup=get_back_keyboard("admin_promocodes"),
        )
        await state.clear()
        return

    details = await get_promo_code_details(promo.id)
    await message.answer(
        "✅ <b>Промокод создан</b>\n\n"
        + _format_admin_promo_details_text(details),
        reply_markup=_admin_promo_detail_keyboard(details["promo"]),
        parse_mode="HTML",
    )
    await state.clear()


@router.callback_query(F.data.startswith("admin_promo_view_"))
async def admin_promo_view(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    promo_id = int(callback.data.replace("admin_promo_view_", ""))
    details = await get_promo_code_details(promo_id)
    if not details:
        await callback.answer("Промокод не найден", show_alert=True)
        return

    await callback.message.edit_text(
        _format_admin_promo_details_text(details),
        reply_markup=_admin_promo_detail_keyboard(details["promo"]),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin_promo_toggle_"))
async def admin_promo_toggle(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    promo_id = int(callback.data.replace("admin_promo_toggle_", ""))
    promo = await get_promo_code_by_id(promo_id)
    if not promo:
        await callback.answer("Промокод не найден", show_alert=True)
        return

    updated = await set_promo_code_active(promo_id, not promo.is_active)
    if not updated:
        await callback.answer("Не удалось обновить промокод", show_alert=True)
        return

    details = await get_promo_code_details(promo_id)
    await callback.message.edit_text(
        _format_admin_promo_details_text(details),
        reply_markup=_admin_promo_detail_keyboard(details["promo"]),
        parse_mode="HTML",
    )
    await callback.answer("Готово")


@router.callback_query(F.data == "admin_stats")
async def admin_show_stats(callback: types.CallbackQuery):
    """Показывает детальную статистику"""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    stats = await get_admin_stats()

    text = f"""
📊 <b>Детальная статистика</b>

👥 <b>Пользователи:</b>
• Всего: <code>{stats['total_users']}</code>

🎨 <b>Генерации:</b>
• Всего: <code>{stats['total_generations']}</code>

💳 <b>Платежи:</b>
• Транзакций: <code>{stats['total_transactions']}</code>
• Выручка: <code>{stats['total_revenue']:.0f}</code> ₽
"""

    await callback.message.edit_text(
        text, reply_markup=get_back_keyboard("admin_back"), parse_mode="HTML"
    )


@router.callback_query(F.data == "admin_finance")
async def admin_finance_menu(callback: types.CallbackQuery, state: FSMContext):
    """Сводка по пополнениям, списаниям и реферальным линиям."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await state.clear()
    report = await get_admin_finance_report(ADMIN_FINANCE_PREVIEW_LIMIT)
    await callback.message.edit_text(
        _format_admin_finance_overview(report),
        reply_markup=_admin_finance_keyboard(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin_finance_xls_"))
async def admin_finance_xls(callback: types.CallbackQuery):
    """Отправляет Excel-совместимый XLS по финансовому разделу."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    section = callback.data.replace("admin_finance_xls_", "", 1)
    if section != "all" and section not in ADMIN_FINANCE_SECTION_TITLES:
        await callback.answer("Раздел не найден", show_alert=True)
        return

    await callback.answer("Готовлю XLS...")
    report = await get_admin_finance_report(ADMIN_FINANCE_XLS_LIMIT)
    file_bytes, filename = _build_admin_finance_xls(report, section)
    limited_by_size = False
    if len(file_bytes) > ADMIN_FINANCE_TELEGRAM_MAX_BYTES:
        logger.warning(
            "Admin finance XLS too large before send: section=%s size=%s, retrying with limit=%s",
            section,
            len(file_bytes),
            ADMIN_FINANCE_XLS_FALLBACK_LIMIT,
        )
        report = await get_admin_finance_report(ADMIN_FINANCE_XLS_FALLBACK_LIMIT)
        file_bytes, filename = _build_admin_finance_xls(report, section)
        limited_by_size = True

    title = (
        "весь финансово-реферальный отчёт"
        if section == "all"
        else ADMIN_FINANCE_SECTION_TITLES[section]
    )
    caption = f"📤 XLS: {title}"
    if limited_by_size:
        caption += "\nФайл был уменьшен до 1000 строк на раздел, чтобы пройти лимит Telegram."

    try:
        await callback.message.answer_document(
            BufferedInputFile(file_bytes, filename=filename),
            caption=caption,
        )
    except TelegramEntityTooLarge:
        logger.exception(
            "Admin finance XLS is still too large: section=%s size=%s",
            section,
            len(file_bytes),
        )
        await callback.message.answer(
            "❌ XLS всё ещё слишком большой для Telegram. "
            "Скачайте отдельные разделы или напишите мне — уменьшу выгрузку ещё сильнее.",
            reply_markup=_admin_finance_keyboard(),
        )
    except TelegramAPIError:
        logger.exception("Failed to send admin finance XLS: section=%s", section)
        await callback.message.answer(
            "❌ Не удалось отправить XLS. Ошибка Telegram уже записана в лог.",
            reply_markup=_admin_finance_keyboard(),
        )


@router.callback_query(F.data.startswith("admin_finance_"))
async def admin_finance_section(callback: types.CallbackQuery, state: FSMContext):
    """Показывает предпросмотр выбранного финансового раздела."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    section = callback.data.replace("admin_finance_", "", 1)
    if section not in ADMIN_FINANCE_SECTION_TITLES:
        await callback.answer("Раздел не найден", show_alert=True)
        return

    await state.clear()
    report = await get_admin_finance_report(ADMIN_FINANCE_PREVIEW_LIMIT)
    await callback.message.edit_text(
        _format_admin_finance_section_text(section, report),
        reply_markup=_admin_finance_section_keyboard(section),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "admin_prompts")
async def admin_prompts_menu(callback: types.CallbackQuery, state: FSMContext):
    """Меню управления пользовательскими промптами."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await state.clear()
    stats = await get_admin_prompt_stats()
    await callback.message.edit_text(
        _format_admin_prompts_overview(stats),
        reply_markup=_admin_prompts_menu_keyboard(stats),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin_prompts_status_"))
async def admin_prompts_status(callback: types.CallbackQuery, state: FSMContext):
    """Показывает список промптов по выбранному статусу."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    payload = callback.data.replace("admin_prompts_status_", "", 1)
    status = payload
    page = 1
    maybe_status, separator, maybe_page = payload.rpartition("_")
    if separator and maybe_page.isdigit() and maybe_status in ADMIN_PROMPT_STATUS_TITLES:
        status = maybe_status
        page = max(int(maybe_page), 1)
    if status not in ADMIN_PROMPT_STATUS_TITLES:
        await callback.answer("Раздел не найден", show_alert=True)
        return

    await state.clear()
    stats = await get_admin_prompt_stats()
    total = int(stats.get("total" if status == "all" else status, 0) or 0)
    max_page = max((total - 1) // ADMIN_PROMPTS_PREVIEW_LIMIT + 1, 1)
    if page > max_page:
        page = max_page
    prompts = await get_admin_prompts(
        status,
        limit=ADMIN_PROMPTS_PREVIEW_LIMIT,
        offset=(page - 1) * ADMIN_PROMPTS_PREVIEW_LIMIT,
    )
    await callback.message.edit_text(
        _format_admin_prompts_list_text(status, prompts, stats, page),
        reply_markup=_admin_prompts_list_keyboard(status, prompts, page, total),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "admin_prompt_lookup")
async def admin_prompt_lookup(callback: types.CallbackQuery, state: FSMContext):
    """Запрашивает ID промпта для открытия карточки."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await state.set_state(AdminStates.waiting_prompt_id)
    await callback.message.edit_text(
        "🔎 <b>Поиск промпта</b>\n\nВведите ID промпта из библиотеки.",
        reply_markup=get_back_keyboard("admin_prompts"),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(AdminStates.waiting_prompt_id)
async def admin_process_prompt_id(message: types.Message, state: FSMContext):
    """Открывает карточку промпта по введённому ID."""
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа")
        await state.clear()
        return

    try:
        prompt_id = int((message.text or "").strip())
    except ValueError:
        await message.answer(
            "❌ Неверный формат ID. Введите число.",
            reply_markup=get_back_keyboard("admin_prompts"),
        )
        return

    prompt = await get_admin_prompt_details(prompt_id)
    if not prompt:
        await message.answer(
            f"❌ Промпт #{prompt_id} не найден.",
            reply_markup=get_back_keyboard("admin_prompts"),
        )
        return

    await message.answer(
        _format_admin_prompt_detail_text(prompt),
        reply_markup=_admin_prompt_detail_keyboard(prompt),
        parse_mode="HTML",
    )
    await state.clear()


@router.callback_query(F.data.startswith("admin_prompt_view_"))
async def admin_prompt_view(callback: types.CallbackQuery, state: FSMContext):
    """Показывает детальную карточку промпта."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    prompt_id = int(callback.data.replace("admin_prompt_view_", "", 1))
    prompt = await get_admin_prompt_details(prompt_id)
    if not prompt:
        await callback.answer("Промпт не найден", show_alert=True)
        return

    await state.clear()
    await callback.message.edit_text(
        _format_admin_prompt_detail_text(prompt),
        reply_markup=_admin_prompt_detail_keyboard(prompt),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin_prompt_approve_"))
async def admin_prompt_approve(
    callback: types.CallbackQuery, state: FSMContext, bot: Bot
):
    """Публикует или восстанавливает промпт."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    prompt_id = int(callback.data.replace("admin_prompt_approve_", "", 1))
    prompt = await approve_prompt(prompt_id)
    if not prompt:
        await callback.answer("Промпт не найден", show_alert=True)
        return

    prompt = await get_admin_prompt_details(prompt_id)
    await _notify_prompt_author(
        bot,
        prompt,
        "✅ <b>Ваш промпт опубликован</b>\n\n"
        f"Промпт <code>#{prompt_id}</code> теперь доступен в библиотеке.",
    )
    await state.clear()
    await callback.message.edit_text(
        _format_admin_prompt_detail_text(prompt),
        reply_markup=_admin_prompt_detail_keyboard(prompt),
        parse_mode="HTML",
    )
    await callback.answer("✅ Промпт опубликован")


@router.callback_query(F.data.startswith("admin_prompt_deactivate_"))
async def admin_prompt_deactivate(
    callback: types.CallbackQuery, state: FSMContext, bot: Bot
):
    """Скрывает промпт из публичной библиотеки."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    prompt_id = int(callback.data.replace("admin_prompt_deactivate_", "", 1))
    prompt = await deactivate_prompt(prompt_id)
    if not prompt:
        await callback.answer("Промпт не найден", show_alert=True)
        return

    prompt = await get_admin_prompt_details(prompt_id)
    await _notify_prompt_author(
        bot,
        prompt,
        "🗄 <b>Промпт скрыт</b>\n\n"
        f"Промпт <code>#{prompt_id}</code> больше не показывается в библиотеке.",
    )
    await state.clear()
    await callback.message.edit_text(
        _format_admin_prompt_detail_text(prompt),
        reply_markup=_admin_prompt_detail_keyboard(prompt),
        parse_mode="HTML",
    )
    await callback.answer("🗄 Промпт скрыт")


@router.callback_query(F.data.startswith("admin_prompt_reject_"))
async def admin_prompt_reject_prompt(callback: types.CallbackQuery, state: FSMContext):
    """Запрашивает причину отклонения промпта."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    prompt_id = int(callback.data.replace("admin_prompt_reject_", "", 1))
    prompt = await get_admin_prompt_details(prompt_id)
    if not prompt:
        await callback.answer("Промпт не найден", show_alert=True)
        return

    await state.set_state(AdminStates.waiting_prompt_reject_reason)
    await state.update_data(admin_prompt_id=prompt_id)
    await callback.message.edit_text(
        "🚫 <b>Отклонение промпта</b>\n\n"
        f"Промпт: <code>#{prompt_id}</code> — {_html(_short(prompt.get('title'), 80))}\n\n"
        "Отправьте причину отклонения одним сообщением. "
        "Если причина не нужна, отправьте <code>-</code>.",
        reply_markup=get_back_keyboard(f"admin_prompt_view_{prompt_id}"),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(AdminStates.waiting_prompt_reject_reason)
async def admin_process_prompt_reject_reason(
    message: types.Message, state: FSMContext, bot: Bot
):
    """Отклоняет промпт с причиной от администратора."""
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа")
        await state.clear()
        return

    data = await state.get_data()
    prompt_id = int(data.get("admin_prompt_id") or 0)
    reason = (message.text or "").strip()
    if reason == "-":
        reason = ""

    prompt = await reject_prompt(prompt_id, reason)
    if not prompt:
        await message.answer(
            "❌ Промпт не найден.",
            reply_markup=get_back_keyboard("admin_prompts"),
        )
        await state.clear()
        return

    prompt = await get_admin_prompt_details(prompt_id)
    reason_text = (
        f"\n\nПричина: {_html(reason)}"
        if reason
        else ""
    )
    await _notify_prompt_author(
        bot,
        prompt,
        "🚫 <b>Промпт отклонён</b>\n\n"
        f"Промпт <code>#{prompt_id}</code> не был опубликован.{reason_text}",
    )
    await message.answer(
        _format_admin_prompt_detail_text(prompt),
        reply_markup=_admin_prompt_detail_keyboard(prompt),
        parse_mode="HTML",
    )
    await state.clear()


@router.callback_query(F.data == "admin_partners")
async def admin_partners_menu(callback: types.CallbackQuery, state: FSMContext):
    """Сводка по партнёрам и реферальной статистике."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    logger.info("admin_partners pressed by %s", callback.from_user.id)
    try:
        await callback.answer("Открываю партнёров…")
    except TelegramAPIError as exc:
        error_msg = str(exc).lower()
        if "query is too old" not in error_msg and "query id is invalid" not in error_msg:
            raise
        logger.info(
            "Ignoring stale admin_partners callback for user_id=%s: %s",
            callback.from_user.id,
            exc,
        )

    user_id = callback.from_user.id

    async def _send_partners_menu() -> None:
        try:
            await state.clear()
            stats = await get_admin_partner_stats()
            await callback.bot.send_message(
                user_id,
                _format_admin_partners_text(stats),
                reply_markup=_admin_partners_keyboard(stats.get("top_partners", [])),
                parse_mode="HTML",
            )
        except Exception:
            logger.exception("admin_partners failed for %s", user_id)
            await callback.bot.send_message(
                user_id,
                "❌ Не удалось открыть партнёров. Ошибку уже поймал в лог.",
                reply_markup=get_back_keyboard("admin_back"),
            )

    asyncio.create_task(_send_partners_menu())


@router.callback_query(F.data == "admin_partner_withdrawals")
async def admin_partner_withdrawals(callback: types.CallbackQuery, state: FSMContext):
    """Показывает очередь заявок на вывод партнёров."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await state.clear()
    withdrawals = await get_pending_partner_withdrawals()
    await _safe_admin_edit(
        callback,
        _format_admin_withdrawals_text(withdrawals),
        reply_markup=_admin_withdrawals_keyboard(withdrawals),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin_partner_applications"))
async def admin_partner_applications(callback: types.CallbackQuery, state: FSMContext):
    """Показывает очередь заявок на активацию партнёрских ссылок."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await state.clear()
    page = 0
    if callback.data and ":" in callback.data:
        try:
            page = max(0, int(callback.data.rsplit(":", 1)[1]))
        except (TypeError, ValueError):
            page = 0
    total_count = await count_pending_partner_applications()
    max_page = max(0, (total_count - 1) // ADMIN_PARTNER_APPLICATIONS_PAGE_SIZE)
    page = min(page, max_page)
    applications = await get_pending_partner_applications(
        limit=ADMIN_PARTNER_APPLICATIONS_PAGE_SIZE,
        offset=page * ADMIN_PARTNER_APPLICATIONS_PAGE_SIZE,
    )
    await _safe_admin_edit(
        callback,
        _format_admin_partner_applications_text(
            applications,
            total_count=total_count,
            page=page,
        ),
        reply_markup=_admin_partner_applications_keyboard(
            applications,
            total_count=total_count,
            page=page,
        ),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )
    await callback.answer()


@router.callback_query(F.data == "admin_partner_burst_autobans")
async def admin_partner_burst_autobans(callback: types.CallbackQuery, state: FSMContext):
    """Показывает отдельный экран со срабатываниями burst_autoban."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await state.clear()
    report = await get_admin_referral_burst_autobans()
    await _safe_admin_edit(
        callback,
        _format_admin_partner_burst_autobans_text(report),
        reply_markup=_admin_partner_burst_autobans_keyboard(report.get("items", [])),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin_partner_withdrawal_"))
async def admin_partner_withdrawal_detail(
    callback: types.CallbackQuery, state: FSMContext
):
    """Показывает детальную карточку заявки на вывод."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    withdrawal_id = int(callback.data.replace("admin_partner_withdrawal_", ""))
    withdrawal = await get_partner_withdrawal_request(withdrawal_id)
    if not withdrawal:
        await callback.answer("Заявка не найдена", show_alert=True)
        return

    await state.clear()
    await _safe_admin_edit(
        callback,
        _format_admin_withdrawal_detail_text(withdrawal),
        reply_markup=_admin_withdrawal_detail_keyboard(withdrawal_id),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "admin_partner_lookup")
async def admin_partner_lookup(callback: types.CallbackQuery, state: FSMContext):
    """Запрашивает Telegram ID партнёра для просмотра статистики."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    logger.info("admin_partner_lookup pressed by %s", callback.from_user.id)
    await callback.answer("Открываю поиск…")
    try:
        await state.set_state(AdminStates.waiting_partner_user_id)
        await _safe_admin_edit(
            callback,
            "🤝 <b>Поиск партнёра</b>\n\n"
            "Введите Telegram ID пользователя, чтобы открыть его реферальную статистику и баланс.",
            reply_markup=get_back_keyboard("admin_partners"),
            parse_mode="HTML",
        )
    except Exception:
        logger.exception("admin_partner_lookup failed for %s", callback.from_user.id)
        await callback.bot.send_message(
            callback.from_user.id,
            "❌ Не удалось открыть поиск партнёра.",
            reply_markup=get_back_keyboard("admin_back"),
        )


@router.callback_query(F.data.startswith("admin_partner_xls_"))
async def admin_partner_xls(callback: types.CallbackQuery, state: FSMContext):
    """Отправляет XLS с оплатами прямых рефералов конкретного партнёра."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    try:
        telegram_id = int(callback.data.replace("admin_partner_xls_", "", 1))
    except (TypeError, ValueError):
        await callback.answer("Партнёр не найден", show_alert=True)
        return

    await state.clear()
    await callback.answer("Готовлю XLS...")
    report = await get_admin_partner_payment_report(
        telegram_id,
        referrals_limit=ADMIN_PARTNER_XLS_REFERRALS_LIMIT,
        payments_limit=ADMIN_PARTNER_XLS_PAYMENTS_LIMIT,
    )
    if not report:
        await callback.message.answer(
            f"❌ Пользователь с ID {telegram_id} не найден.",
            reply_markup=get_back_keyboard("admin_partners"),
        )
        return

    file_bytes, filename = _build_admin_partner_xls(report)
    limited_by_size = False
    if len(file_bytes) > ADMIN_FINANCE_TELEGRAM_MAX_BYTES:
        logger.warning(
            "Admin partner XLS too large before send: partner=%s size=%s, retrying with limit=%s",
            telegram_id,
            len(file_bytes),
            ADMIN_PARTNER_XLS_FALLBACK_LIMIT,
        )
        report = await get_admin_partner_payment_report(
            telegram_id,
            referrals_limit=ADMIN_PARTNER_XLS_FALLBACK_LIMIT,
            payments_limit=ADMIN_PARTNER_XLS_FALLBACK_LIMIT,
        )
        file_bytes, filename = _build_admin_partner_xls(report)
        limited_by_size = True

    payments_summary = report.get("payments_summary") or {}
    caption = (
        f"📤 XLS по партнёру {telegram_id}\n"
        f"Оплат 1 уровня: {payments_summary.get('payments_count', 0)}, "
        f"сумма: {_money(payments_summary.get('paid_rub', 0))} ₽"
    )
    if limited_by_size:
        caption += "\nФайл был уменьшен до 1000 строк, чтобы пройти лимит Telegram."

    try:
        await callback.message.answer_document(
            BufferedInputFile(file_bytes, filename=filename),
            caption=caption,
        )
    except TelegramEntityTooLarge:
        logger.exception(
            "Admin partner XLS is still too large: partner=%s size=%s",
            telegram_id,
            len(file_bytes),
        )
        await callback.message.answer(
            "❌ XLS всё ещё слишком большой для Telegram. "
            "Напишите мне — уменьшу выгрузку ещё сильнее.",
            reply_markup=_admin_partner_detail_keyboard(telegram_id),
        )
    except TelegramAPIError:
        logger.exception("Failed to send admin partner XLS: partner=%s", telegram_id)
        await callback.message.answer(
            "❌ Не удалось отправить XLS. Ошибка Telegram уже записана в лог.",
            reply_markup=_admin_partner_detail_keyboard(telegram_id),
        )


@router.callback_query(F.data.startswith("admin_partner_view_"))
async def admin_partner_view(callback: types.CallbackQuery, state: FSMContext):
    """Показывает детальную партнёрскую карточку."""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    logger.info("admin_partner_view pressed by %s data=%s", callback.from_user.id, callback.data)
    await callback.answer("Открываю карточку…")
    try:
        telegram_id = int(callback.data.replace("admin_partner_view_", ""))
        details = await get_admin_partner_details(telegram_id)
        if not details:
            await callback.bot.send_message(callback.from_user.id, "❌ Пользователь не найден")
            return

        await state.clear()
        await _safe_admin_edit(
            callback,
            _format_admin_partner_details_text(details),
            reply_markup=_admin_partner_detail_keyboard(telegram_id),
            parse_mode="HTML",
        )
    except Exception:
        logger.exception("admin_partner_view failed for %s data=%s", callback.from_user.id, callback.data)
        await callback.bot.send_message(
            callback.from_user.id,
            "❌ Не удалось открыть карточку партнёра.",
            reply_markup=get_back_keyboard("admin_partners"),
        )


@router.message(AdminStates.waiting_partner_user_id)
async def admin_process_partner_user_id(message: types.Message, state: FSMContext):
    """Открывает партнёрскую статистику по введённому Telegram ID."""
    try:
        telegram_id = int((message.text or "").strip())
    except ValueError:
        await message.answer(
            "❌ Неверный формат ID. Введите число.",
            reply_markup=get_back_keyboard("admin_partners"),
        )
        return

    details = await get_admin_partner_details(telegram_id)
    if not details:
        await message.answer(
            f"❌ Пользователь с ID {telegram_id} не найден.",
            reply_markup=get_back_keyboard("admin_partners"),
        )
        return

    await message.answer(
        _format_admin_partner_details_text(details),
        reply_markup=_admin_partner_detail_keyboard(telegram_id),
        parse_mode="HTML",
    )
    await state.clear()


@router.callback_query(F.data == "admin_users")
async def admin_users_menu(callback: types.CallbackQuery, state: FSMContext):
    """Меню управления пользователями"""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await callback.message.edit_text(
        "👥 <b>Управление пользователями</b>\n\nВведите Telegram ID пользователя:",
        reply_markup=get_back_keyboard("admin_back"),
        parse_mode="HTML",
    )

    await state.set_state(AdminStates.waiting_user_id)


@router.message(AdminStates.waiting_user_id)
async def admin_process_user_id(message: types.Message, state: FSMContext):
    """Обрабатывает ввод ID пользователя"""
    try:
        user_id = int(message.text)
    except ValueError:
        await message.answer(
            "❌ Неверный формат ID. Введите число:",
            reply_markup=get_back_keyboard("admin_back"),
        )
        return

    # Получаем статистику пользователя
    try:
        stats = await get_user_stats(user_id)
    except Exception as e:
        logger.warning(f"User {user_id} not found: {e}")
        await message.answer(
            f"❌ Пользователь с ID {user_id} не найден.",
            reply_markup=get_back_keyboard("admin_back"),
        )
        return

    await state.update_data(target_user_id=user_id)

    text = f"""
👤 <b>Пользователь</b>

🆔 ID: <code>{user_id}</code>
💰 Кредитов: <code>{stats['credits']}</code>
📊 Генераций: <code>{stats['generations']}</code>
💸 Потрачено: <code>{stats['total_spent']}</code>
📅 Регистрация: <code>{stats['member_since']}</code>
🤝 Рефералов: <code>{stats['referrals_count']}</code>
🎁 Заработано по рефке: <code>{stats['referral_earned']}</code> 🍌
🔗 Рефкод: <code>{stats['referral_code'] or '—'}</code>

Выберите действие:
"""

    await message.answer(
        text,
        reply_markup=types.InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    types.InlineKeyboardButton(
                        text="➕ Добавить кредиты",
                        callback_data=f"admin_add_credits_{user_id}",
                    )
                ],
                [
                    types.InlineKeyboardButton(
                        text="➖ Списать кредиты",
                        callback_data=f"admin_deduct_credits_{user_id}",
                    )
                ],
                [
                    types.InlineKeyboardButton(
                        text="🤝 Реферальная статистика",
                        callback_data=f"admin_partner_view_{user_id}",
                    )
                ],
                [
                    types.InlineKeyboardButton(
                        text="🔙 Назад", callback_data="admin_back"
                    )
                ],
            ]
        ),
        parse_mode="HTML",
    )

    await state.clear()


@router.callback_query(F.data.startswith("admin_add_credits_"))
async def admin_add_credits_prompt(callback: types.CallbackQuery, state: FSMContext):
    """Запрашивает количество кредитов для добавления"""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    user_id = int(callback.data.replace("admin_add_credits_", ""))
    await state.update_data(target_user_id=user_id, action="add")

    await callback.message.edit_text(
        f"➕ <b>Добавление кредитов</b>\n\n"
        f"Пользователь ID: <code>{user_id}</code>\n"
        f"Введите количество кредитов для добавления:",
        reply_markup=get_back_keyboard("admin_back"),
        parse_mode="HTML",
    )

    await state.set_state(AdminStates.waiting_credits_amount)


@router.callback_query(F.data.startswith("admin_deduct_credits_"))
async def admin_deduct_credits_prompt(callback: types.CallbackQuery, state: FSMContext):
    """Запрашивает количество кредитов для списания"""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    user_id = int(callback.data.replace("admin_deduct_credits_", ""))
    await state.update_data(target_user_id=user_id, action="deduct")

    await callback.message.edit_text(
        f"➖ <b>Списание кредитов</b>\n\n"
        f"Пользователь ID: <code>{user_id}</code>\n"
        f"Введите количество кредитов для списания:",
        reply_markup=get_back_keyboard("admin_back"),
        parse_mode="HTML",
    )

    await state.set_state(AdminStates.waiting_credits_amount)


@router.message(AdminStates.waiting_credits_amount)
async def admin_process_credits_amount(message: types.Message, state: FSMContext):
    """Обрабатывает ввод количества кредитов"""
    try:
        amount = int(message.text)
        if amount <= 0:
            raise ValueError
    except ValueError:
        await message.answer("❌ Неверное количество. Введите положительное число:")
        return

    data = await state.get_data()
    user_id = data.get("target_user_id")
    action = data.get("action")

    if action == "add":
        success = await add_credits(user_id, amount)
        action_text = f"добавлено <code>{amount}</code> кредитов"
    else:
        # Для списания нужно реализовать deduct_credits_by_admin
        from bot.database import deduct_credits

        success = await deduct_credits(user_id, amount)
        action_text = f"списано <code>{amount}</code> кредитов"

    if success:
        stats = await get_user_stats(user_id)
        await message.answer(
            f"✅ <b>Успешно!</b>\n\n"
            f"Пользователь ID: <code>{user_id}</code>\n"
            f"Действие: {action_text}\n"
            f"Текущий баланс: <code>{stats['credits']}</code> кредитов",
            reply_markup=get_admin_keyboard(),
            parse_mode="HTML",
        )
    else:
        await message.answer(
            f"❌ Ошибка! Возможно, недостаточно кредитов для списания.",
            reply_markup=get_admin_keyboard(),
        )

    await state.clear()


@router.callback_query(F.data == "admin_broadcast")
async def admin_broadcast_prompt(callback: types.CallbackQuery, state: FSMContext):
    """Open durable promo drafts from the existing Telegram admin entry."""
    await promo_admin.open_promos(callback, state)


@router.message(AdminStates.waiting_broadcast_text)
async def admin_process_broadcast_text(message: types.Message, state: FSMContext):
    """Retired FSM input cannot create an untested mass campaign."""
    if not message.from_user or not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа")
        return
    await state.clear()
    await message.answer(
        "Редактор рассылок обновлён. Откройте сохранённые промо и создайте черновик. "
        "Перед массовой отправкой обязателен «Тест на админах».",
        reply_markup=types.InlineKeyboardMarkup(inline_keyboard=[[
            types.InlineKeyboardButton(text="📢 Открыть промо", callback_data="admin_broadcast")
        ]]),
    )


@router.callback_query(F.data == "admin_broadcast_confirm")
async def admin_execute_broadcast(
    callback: types.CallbackQuery, state: FSMContext, bot: Bot
):
    """Historical buttons always reopen the editor, never bypass the test gate."""
    await promo_admin.open_promos(callback, state)


async def _create_admin_broadcast_campaign(
    *,
    bot: Bot,
    created_by: int,
    broadcast_text: str | None,
    broadcast_media_type: str | None,
    broadcast_media_file_id: str | None,
) -> tuple[int, int]:
    from bot.internal_admin_notification_schema import (
        ensure_internal_admin_notification_schema,
    )
    from bot.notification_service import ensure_notification_campaign_worker

    await ensure_internal_admin_notification_schema()
    ensure_notification_campaign_worker(bot)

    segment = {"type": "all"}
    message_payload = {
        "text": broadcast_text or "",
        "media_type": broadcast_media_type,
        "media_file_id": broadcast_media_file_id,
        "parse_mode": "HTML" if broadcast_text else None,
        "disable_web_page_preview": True,
    }
    reason = "Telegram admin broadcast"
    request_id = f"telegram-admin-{created_by}-{datetime.utcnow().timestamp()}"

    async with db_backend.connect() as connection:
        connection.row_factory = db_backend.Row
        count_cursor = await connection.execute(
            """
            SELECT COUNT(*) AS audience_count
            FROM users
            WHERE COALESCE(is_banned, 0) = 0
              AND telegram_id IS NOT NULL
            """
        )
        count_row = await count_cursor.fetchone()
        audience_count = int(count_row["audience_count"] or 0) if count_row else 0

        campaign_cursor = await connection.execute(
            """
            INSERT INTO notification_campaigns (
                name, channel, status, segment, message, audience_count,
                queued_count, created_by, reason, request_id,
                idempotency_key, started_at
            ) VALUES (?, 'telegram', ?, CAST(? AS JSONB), CAST(? AS JSONB), ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            RETURNING id
            """,
            (
                "Telegram admin broadcast",
                "running" if audience_count else "completed",
                json.dumps(segment, ensure_ascii=False),
                json.dumps(message_payload, ensure_ascii=False),
                audience_count,
                audience_count,
                str(created_by),
                reason,
                request_id,
                request_id,
            ),
        )
        campaign = await campaign_cursor.fetchone()
        campaign_id = int(campaign["id"])

        if audience_count:
            await connection.execute(
                """
                INSERT INTO notification_deliveries (campaign_id, user_id, telegram_id)
                SELECT ?, u.id, u.telegram_id
                FROM users u
                WHERE COALESCE(u.is_banned, 0) = 0
                  AND u.telegram_id IS NOT NULL
                ON CONFLICT (campaign_id, telegram_id) DO NOTHING
                """,
                (campaign_id,),
            )
        await connection.commit()

    return campaign_id, audience_count


async def _watch_admin_broadcast_campaign(
    status_message: types.Message,
    campaign_id: int,
) -> None:
    for _ in range(240):
        await asyncio.sleep(30)
        try:
            async with db_backend.connect() as connection:
                connection.row_factory = db_backend.Row
                cursor = await connection.execute(
                    """
                    SELECT status, audience_count, queued_count, sent_count,
                           failed_count, blocked_count, cancelled_count
                    FROM notification_campaigns
                    WHERE id = ?
                    """,
                    (campaign_id,),
                )
                row = await cursor.fetchone()
            if not row:
                return
            await status_message.edit_text(
                f"📢 <b>Рассылка #{campaign_id}</b>\n\n"
                f"Статус: <code>{row['status']}</code>\n"
                f"📬 Всего: <code>{int(row['audience_count'] or 0)}</code>\n"
                f"⏳ Очередь: <code>{int(row['queued_count'] or 0)}</code>\n"
                f"✅ Отправлено: <code>{int(row['sent_count'] or 0)}</code>\n"
                f"⛔ Заблокировали/чат недоступен: <code>{int(row['blocked_count'] or 0)}</code>\n"
                f"❌ Ошибок: <code>{int(row['failed_count'] or 0)}</code>",
                parse_mode="HTML",
            )
            if str(row["status"]) in {"completed", "cancelled", "failed"}:
                return
        except Exception:
            logger.exception("Failed to update broadcast campaign status")
            return


async def _run_admin_broadcast(
    *,
    bot: Bot,
    status_message: types.Message,
    broadcast_text: str | None,
    broadcast_media_type: str | None,
    broadcast_media_file_id: str | None,
) -> None:
    """Выполняет рассылку с throttling и корректной обработкой ошибок."""

    from aiogram.exceptions import (
        TelegramBadRequest,
        TelegramForbiddenError,
        TelegramRetryAfter,
    )

    async with db_backend.connect() as db:
        db.row_factory = db_backend.Row
        cursor = await db.execute("SELECT telegram_id FROM users WHERE telegram_id IS NOT NULL")
        users = await cursor.fetchall()

    BATCH_SIZE = 25
    BATCH_SLEEP = 0.75
    MESSAGE_SLEEP = 0.02
    PROGRESS_INTERVAL = 250

    success_count = 0
    error_count = 0
    blocked_count = 0
    total = len(users)
    logger.info("Broadcast background started: total=%s media_type=%s", total, broadcast_media_type)

    for idx, user in enumerate(users):
        tid = user["telegram_id"]
        if not tid:
            continue

        try:
            if broadcast_media_type == "photo":
                await bot.send_photo(
                    tid,
                    photo=broadcast_media_file_id,
                    caption=broadcast_text or None,
                    parse_mode="HTML" if broadcast_text else None,
                )
            elif broadcast_media_type == "video":
                await bot.send_video(
                    tid,
                    video=broadcast_media_file_id,
                    caption=broadcast_text or None,
                    parse_mode="HTML" if broadcast_text else None,
                )
            else:
                await bot.send_message(tid, broadcast_text, parse_mode="HTML")
            success_count += 1
        except TelegramForbiddenError:
            blocked_count += 1
        except TelegramBadRequest as e:
            if "bot was blocked" in str(e).lower() or "user is deactivated" in str(e).lower():
                blocked_count += 1
            else:
                logger.warning("Broadcast bad request for %s: %s", tid, e)
                error_count += 1
        except TelegramRetryAfter as e:
            retry_after = e.retry_after if hasattr(e, "retry_after") else 10
            logger.warning("Broadcast rate limit: sleeping %.1f seconds", retry_after)
            await asyncio.sleep(retry_after)
            try:
                if broadcast_media_type == "photo":
                    await bot.send_photo(
                        tid,
                        photo=broadcast_media_file_id,
                        caption=broadcast_text or None,
                        parse_mode="HTML" if broadcast_text else None,
                    )
                elif broadcast_media_type == "video":
                    await bot.send_video(
                        tid,
                        video=broadcast_media_file_id,
                        caption=broadcast_text or None,
                        parse_mode="HTML" if broadcast_text else None,
                    )
                else:
                    await bot.send_message(tid, broadcast_text, parse_mode="HTML")
                success_count += 1
            except Exception as e_retry:
                logger.warning("Broadcast retry failed for %s: %s", tid, e_retry)
                error_count += 1
        except Exception as e:
            logger.warning("Broadcast failed for %s: %s", tid, e)
            error_count += 1

        await asyncio.sleep(MESSAGE_SLEEP)

        if (idx + 1) % BATCH_SIZE == 0:
            await asyncio.sleep(BATCH_SLEEP)

        if (idx + 1) % PROGRESS_INTERVAL == 0 or idx == total - 1:
            try:
                await status_message.edit_text(
                    f"📢 <b>Рассылка...</b>\n"
                    f"📨 Обработано: <code>{idx + 1}/{total}</code>\n"
                    f"✅ Успешно: <code>{success_count}</code>\n"
                    f"⛔ Заблокировали: <code>{blocked_count}</code>\n"
                    f"❌ Ошибок: <code>{error_count}</code>",
                    parse_mode="HTML",
                )
            except Exception:
                pass

    try:
        await status_message.edit_text(
            f"📢 <b>Рассылка завершена!</b>\n\n"
            f"✅ Успешно: <code>{success_count}</code>\n"
            f"⛔ Заблокировали бота: <code>{blocked_count}</code>\n"
            f"❌ Ошибок: <code>{error_count}</code>\n"
            f"📬 Всего: <code>{total}</code>",
            reply_markup=get_admin_keyboard(),
            parse_mode="HTML",
        )
    except Exception:
        logger.exception("Broadcast final status update failed")
    logger.info(
        "Broadcast background finished: total=%s success=%s blocked=%s errors=%s",
        total,
        success_count,
        blocked_count,
        error_count,
    )


@router.callback_query(F.data == "admin_back")
async def admin_back_to_menu(callback: types.CallbackQuery, state: FSMContext):
    """Возврат в админ-меню"""
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа")
        return

    await state.clear()
    stats = await get_admin_stats()
    subscription_required = await is_channel_subscription_required()
    text = _format_admin_panel_text(stats, subscription_required)

    await _safe_admin_edit(
        callback,
        text,
        reply_markup=get_admin_keyboard(subscription_required),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("admin_hw_public:"))
async def admin_happywan_public(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа", show_alert=True)
        return
    try:
        _, key, raw = callback.data.split(":")
        if key not in happywan_settings.MODEL_KEYS or raw not in {"0", "1"}:
            raise ValueError("Invalid rollout action")
        enabled = raw == "1"
        await happywan_admin.update_model_config(preset_manager, key, enabled=enabled)
    except ValueError:
        await callback.answer("Заполните все ставки перед открытием модели.", show_alert=True)
        return
    except Exception:
        logger.exception("HappyWan admin rollout failed")
        await callback.answer("Не удалось сохранить настройку", show_alert=True)
        return
    logger.info("HappyWan availability updated: actor=%s model=%s public=%s", callback.from_user.id, key, enabled)
    await callback.message.edit_text(
        f"{VIDEO_MODEL_LABELS[key]}: {'открыта пользователям' if enabled else 'закрыта пользователям'}",
        reply_markup=_admin_video_model_keyboard(key),
    )
    await callback.answer("Сохранено")
