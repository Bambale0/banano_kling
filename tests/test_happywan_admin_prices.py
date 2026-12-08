"""Telegram admin rates and activation over the live manager reload boundary."""
import json

import pytest

from bot.handlers import admin
from bot.services.happywan_admin import admin_rate_rows, update_model_config
from bot.services.happywan_settings import is_public_enabled, quote_from_config


class Manager:
    def __init__(self, path):
        self.price_path = path
        path.write_text(json.dumps({"costs_reference": {"video_models": {"wan_3": {"base": 7}}}}))
        self.reload()

    def reload(self):
        self.config = json.loads(self.price_path.read_text())
        return True

    def get_price_config(self):
        return self.config


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["happywan", "happywan_prime"])
async def test_admin_rate_updates_and_public_switch(tmp_path, monkeypatch, key):
    manager = Manager(tmp_path / "price.json")
    monkeypatch.setattr(admin, "preset_manager", manager)
    monkeypatch.setattr(manager, "get_video_cost", lambda *args: 1, raising=False)
    menu = admin._admin_video_prices_keyboard("wan")
    assert f"admin_video_model_{key}" in {button.callback_data for row in menu.inline_keyboard for button in row}
    details = admin._admin_video_model_keyboard(key)
    assert f"admin_hw_public:{key}:1" in {button.callback_data for row in details.inline_keyboard for button in row}
    with pytest.raises(ValueError):
        await update_model_config(manager, key, enabled=True)
    for field, _, _, _, old in admin_rate_rows(key, {}):
        await update_model_config(manager, key, field=field, value=2.5, expected_old=old)
    assert not is_public_enabled(manager.get_price_config(), key)
    await update_model_config(manager, key, enabled=True)
    assert is_public_enabled(manager.get_price_config(), key)
    args = {"key": key, "resolution": "480P", "duration": 2, "video_durations": ()}
    original = quote_from_config(manager.get_price_config(), **args)
    assert original.reserve == 5
    await update_model_config(manager, key, field="o480P", value=4, expected_old=2.5)
    changed = quote_from_config(manager.get_price_config(), **args)
    assert changed.reserve == 8 and changed.revision != original.revision
    with pytest.raises(ValueError, match="changed"):
        await update_model_config(manager, key, field="o480P", value=9, expected_old=2.5)
    await update_model_config(manager, key, enabled=False)
    assert not is_public_enabled(manager.get_price_config(), key)
    assert manager.config["costs_reference"]["video_models"]["wan_3"]["base"] == 7
