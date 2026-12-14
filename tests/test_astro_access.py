"""Server-side Astro role protection does not trust UI-only admin flags."""

import pytest
from aiohttp import web

from bot import astro_api


def test_missing_data_or_vk_session_are_never_authorized():
    for init_data in ("", None, "vk_session:" + "a" * 43):
        with pytest.raises(web.HTTPUnauthorized):
            astro_api.assert_admin_astro_access(init_data, 1, "telegram")


def test_non_admin_and_vk_are_forbidden(monkeypatch):
    monkeypatch.setattr(astro_api.config, "is_admin", lambda user_id: user_id == 5)
    with pytest.raises(web.HTTPForbidden):
        astro_api.assert_admin_astro_access("signed", 4, "telegram")
    with pytest.raises(web.HTTPForbidden):
        astro_api.assert_admin_astro_access("signed", 5, "vk")
    astro_api.assert_admin_astro_access("signed", 5, "telegram")


def test_public_facts_flag_does_not_open_admin_reports(monkeypatch):
    monkeypatch.setenv("ASTRO_PUBLIC_FACTS_ENABLED", "1")
    monkeypatch.setattr(astro_api.config, "is_admin", lambda uid: False)
    astro_api.assert_astro_facts_access("signed", 123, "telegram")
    with pytest.raises(web.HTTPForbidden):
        astro_api.assert_admin_astro_access("signed", 123, "telegram")
    with pytest.raises(web.HTTPForbidden):
        astro_api.assert_astro_facts_access("signed", 123, "vk")
    with pytest.raises(web.HTTPUnauthorized):
        astro_api.assert_astro_facts_access("", 123, "telegram")
    monkeypatch.setenv("ASTRO_PUBLIC_FACTS_ENABLED", "0")
    with pytest.raises(web.HTTPForbidden):
        astro_api.assert_astro_facts_access("signed", 123, "telegram")


@pytest.mark.asyncio
async def test_actual_threads_remain_bounded_after_caller_timeout(monkeypatch):
    import asyncio
    from threading import Event

    monkeypatch.setenv("ASTRO_PUBLIC_FACTS_ENABLED", "1")
    monkeypatch.setattr(astro_api, "_FACTS_CONCURRENCY", 1)
    entered = Event()
    release = Event()

    def slow():
        entered.set()
        return release.wait(2)

    first = asyncio.create_task(astro_api.astro_to_thread(slow))
    try:
        assert await asyncio.to_thread(entered.wait, 1)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        with pytest.raises(web.HTTPTooManyRequests):
            await astro_api.astro_to_thread(lambda: 1)
    finally:
        release.set()
        if astro_api._facts_tasks:
            await asyncio.gather(*tuple(astro_api._facts_tasks))
        await asyncio.sleep(0)
    assert await astro_api.astro_to_thread(lambda: 1) == 1
