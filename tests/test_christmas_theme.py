from unittest.mock import AsyncMock

import pytest

from bot import christmas_theme


@pytest.mark.asyncio
async def test_theme_is_disabled_without_explicit_setting(monkeypatch):
    read = AsyncMock(return_value="0")
    monkeypatch.setattr(christmas_theme, "get_bot_setting", read)
    assert await christmas_theme.is_christmas_theme_enabled() is False
    read.assert_awaited_once_with("miniapp_christmas_theme", "0")


@pytest.mark.asyncio
async def test_theme_reads_enabled_setting_and_fails_closed(monkeypatch):
    read = AsyncMock(side_effect=["1", RuntimeError("setting unavailable")])
    monkeypatch.setattr(christmas_theme, "get_bot_setting", read)
    assert await christmas_theme.is_christmas_theme_enabled() is True
    assert await christmas_theme.is_christmas_theme_enabled() is False


@pytest.mark.asyncio
async def test_only_admin_can_set_explicit_theme_state(monkeypatch):
    monkeypatch.setattr(christmas_theme, "is_admin", lambda actor: actor == 42)
    write = AsyncMock(return_value=True)
    monkeypatch.setattr(christmas_theme, "set_bot_setting", write)
    with pytest.raises(PermissionError):
        await christmas_theme.set_christmas_theme_enabled(7, True)
    write.assert_not_awaited()
    assert await christmas_theme.set_christmas_theme_enabled(42, True) is True
    write.assert_awaited_once_with(
        "miniapp_christmas_theme", True, updated_by_telegram_id=42
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [True, False])
async def test_public_seasonal_flag_exposes_only_appearance(monkeypatch, enabled):
    import json

    from bot import miniapp

    monkeypatch.setattr(miniapp, "is_christmas_theme_enabled", AsyncMock(return_value=enabled))
    response = await miniapp.miniapp_seasonal_theme(None)
    assert response.status == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert json.loads(response.text) == {"christmas_theme_enabled": enabled}
