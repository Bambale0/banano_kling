from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.handlers.trend_text_upload import (
    TREND_IMAGE_MODELS,
    _add_admin_upload_button,
    _trend_model_keyboard,
)
from bot.handlers.trends_compat import (
    TREND_TAG,
    _replace_prompt_buttons,
    is_trend_prompt,
)
from bot.keyboards import get_main_menu_keyboard


def test_only_system_tag_marks_prompt_as_trend() -> None:
    assert is_trend_prompt({"tags": [TREND_TAG]}) is True
    assert is_trend_prompt({"tags": ["Trend", "photo"]}) is True
    assert is_trend_prompt({"tags": ["portrait"]}) is False
    assert is_trend_prompt(None) is False


def test_prompt_buttons_are_replaced_with_trends() -> None:
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📚 Библиотека промптов",
                    callback_data="menu_prompts",
                )
            ],
            [
                InlineKeyboardButton(
                    text="📚 Промпты",
                    callback_data="admin_prompts",
                ),
                InlineKeyboardButton(text="Лента", callback_data="menu_feed"),
            ],
        ]
    )

    updated = _replace_prompt_buttons(markup)

    assert updated.inline_keyboard[0][0].text == "🔥 Тренды"
    assert updated.inline_keyboard[0][0].callback_data == "menu_trends"
    assert updated.inline_keyboard[1][0].text == "🔥 Тренды"
    assert updated.inline_keyboard[1][0].callback_data == "menu_trends"
    assert updated.inline_keyboard[1][1].callback_data == "menu_feed"


def test_main_menu_places_trends_and_feed_on_the_same_row() -> None:
    updated = _replace_prompt_buttons(get_main_menu_keyboard())

    assert any(
        [button.callback_data for button in row] == ["menu_trends", "menu_feed"]
        for row in updated.inline_keyboard
    )


def test_original_markup_is_not_mutated() -> None:
    original = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Промпты", callback_data="menu_prompts")]
        ]
    )

    updated = _replace_prompt_buttons(original)

    assert original.inline_keyboard[0][0].callback_data == "menu_prompts"
    assert updated.inline_keyboard[0][0].callback_data == "menu_trends"


def test_admin_upload_button_is_added_once_near_top() -> None:
    original = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Навигация", callback_data="noop")],
            [InlineKeyboardButton(text="Повторить", callback_data="repeat")],
            [InlineKeyboardButton(text="Главное меню", callback_data="back_main")],
        ]
    )

    updated = _add_admin_upload_button(original)
    repeated = _add_admin_upload_button(updated)

    assert updated.inline_keyboard[1][0].text == "➕ Загрузить тренд"
    assert updated.inline_keyboard[1][0].callback_data == "trend_add"
    assert sum(
        button.callback_data == "trend_add"
        for row in repeated.inline_keyboard
        for button in row
    ) == 1
    assert all(
        button.callback_data != "trend_add"
        for row in original.inline_keyboard
        for button in row
    )


@pytest.mark.parametrize("enabled", [False, True])
def test_text_upload_model_keyboard_keeps_hidden_model_out_for_both_execution_settings(monkeypatch, enabled) -> None:
    monkeypatch.setattr("bot.services.nano_banana_3_settings.public_enabled", lambda: enabled)
    keyboard = _trend_model_keyboard()
    callbacks = [
        button.callback_data
        for row in keyboard.inline_keyboard
        for button in row
        if str(button.callback_data or "").startswith("trend_model:")
    ]

    assert callbacks == [
        f"trend_model:{model_id}" for model_id, _ in TREND_IMAGE_MODELS
        if model_id != "banana_3"
    ]
    assert "trend_model:banana_3" not in callbacks
    assert "trend_model:nanobanana" not in callbacks
    assert keyboard.inline_keyboard[-1][0].callback_data == "trend_add_cancel"


@pytest.mark.asyncio
@pytest.mark.parametrize("actor_id,is_admin", [(999999999, True), (8311004, False)])
async def test_telegram_trend_caption_counters_require_admin(monkeypatch, actor_id, is_admin):
    from bot.handlers import trends_compat

    trend = {"id": 42, "tags": ["trend"], "title": "Test trend", "model": "banana_pro",
             "description": "✅ Успешных запусков: 7 · Keep this description",
             "successful_runs_count": 7, "uses_count": 99}
    monkeypatch.setattr(trends_compat, "_get_trends", AsyncMock(return_value=[trend]))
    message = SimpleNamespace(answer=AsyncMock(), photo=None, video=None)
    await trends_compat._render_trends(message, admin_telegram_id=actor_id)
    caption = message.answer.await_args.args[0]
    assert ("Успешных запусков: 7" in caption) is is_admin
    assert "Keep this description" in caption
    assert "Banana Pro" in caption
    assert "Успешных запусков: 7" in trend["description"]


@pytest.mark.asyncio
async def test_disabled_banana_3_rejects_stale_admin_trend_callback(monkeypatch):
    from bot.handlers import trend_text_upload

    monkeypatch.setattr(trend_text_upload, "_is_admin_user", lambda user: True)
    monkeypatch.setattr("bot.services.nano_banana_3_settings.public_enabled", lambda: False)
    callback = SimpleNamespace(
        from_user=SimpleNamespace(id=1), data="trend_model:banana_3",
        message=None, answer=AsyncMock(),
    )
    state = SimpleNamespace(update_data=AsyncMock(), set_state=AsyncMock())
    await trend_text_upload.select_trend_model(callback, state)
    state.update_data.assert_not_awaited()
    state.set_state.assert_not_awaited()
    callback.answer.assert_awaited_once_with("Модель пока недоступна", show_alert=True)
