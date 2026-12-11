from bot.keyboards import get_image_model_selection_keyboard
from bot.services import nano_banana_3_settings


def test_nano_banana_3_hot_badge_does_not_change_availability(monkeypatch):
    def model_buttons():
        keyboard = get_image_model_selection_keyboard(tariff="standard")
        return {
            button.callback_data: button.text
            for row in keyboard.inline_keyboard
            for button in row
        }

    monkeypatch.setattr(nano_banana_3_settings, "public_enabled", lambda: False)
    closed = model_buttons()
    assert "model_banana_3" not in closed

    monkeypatch.setattr(nano_banana_3_settings, "public_enabled", lambda: True)
    monkeypatch.setattr(nano_banana_3_settings, "_HIDDEN_FROM_UI", frozenset())
    monkeypatch.setattr(nano_banana_3_settings, "quality_prices", lambda: {"1K": 2, "2K": 2, "4K": 3})
    opened = model_buttons()
    assert opened.pop("model_banana_3") == "🍌 Nano Banana 3 🔥 HOT • 2🍌"
    assert opened == closed
