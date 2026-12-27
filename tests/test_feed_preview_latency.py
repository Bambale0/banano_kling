"""Latency contracts for public feed cards and stable S3 thumbnails."""

import asyncio
import threading
import time

import pytest

from bot import database
from bot.services import feed_persist


@pytest.mark.asyncio
async def test_public_feed_card_serialization_keeps_telegram_loop_responsive(monkeypatch):
    start = time.monotonic()
    loop = asyncio.get_running_loop()
    callback_delays = []

    def slow_s3_card(row, **_kwargs):
        time.sleep(0.20)
        return {"id": row["id"]}

    monkeypatch.setattr(database, "_generation_row_to_card", slow_s3_card)
    timer = threading.Timer(
        0.02,
        lambda: loop.call_soon_threadsafe(
            lambda: callback_delays.append(time.monotonic() - start)
        ),
    )
    timer.start()
    try:
        cards = await database._serialize_feed_cards_nonblocking(
            [{"id": 1}, {"id": 2}, {"id": 3}], viewer_user_id=123, include_unavailable=True
        )
    finally:
        timer.join(timeout=1)
    assert [card["id"] for card in cards] == [1, 2, 3]
    assert callback_delays and callback_delays[0] < 0.11


def test_positive_s3_thumbnail_is_cached_without_rechecking_remote(monkeypatch, tmp_path):
    from bot.services import media_storage

    source = tmp_path / "positive-feed-photo.png"
    thumbnail = tmp_path / "positive-feed-photo.jpg"
    calls = []
    monkeypatch.setattr(feed_persist, "_local_feed_upload_path", lambda _: source)
    monkeypatch.setattr(feed_persist, "_thumbnail_paths", lambda _: (thumbnail, tmp_path / "old.webp"))
    monkeypatch.setattr(media_storage, "is_s3_enabled", lambda: True)
    monkeypatch.setattr(media_storage, "upload_exists", lambda relative: calls.append(relative) or True)
    monkeypatch.setattr(media_storage, "public_upload_url", lambda relative: f"https://example.test/uploads/{relative}")
    monkeypatch.setattr(feed_persist, "ensure_feed_thumbnail", lambda _: None)

    one = feed_persist.feed_thumbnail_url_for("https://example.test/uploads/feed/positive-feed-photo.png")
    two = feed_persist.feed_thumbnail_url_for("https://example.test/uploads/feed/positive-feed-photo.png")
    assert one == two
    assert len(calls) == 1


def test_missing_s3_thumbnail_retries_on_next_request(monkeypatch, tmp_path):
    from bot.services import media_storage

    source = tmp_path / "missed-feed-photo.png"
    thumbnail = tmp_path / "missed-feed-photo.jpg"
    calls = []
    monkeypatch.setattr(feed_persist, "_local_feed_upload_path", lambda _: source)
    monkeypatch.setattr(feed_persist, "_thumbnail_paths", lambda _: (thumbnail, tmp_path / "old.webp"))
    monkeypatch.setattr(media_storage, "is_s3_enabled", lambda: True)
    monkeypatch.setattr(media_storage, "upload_exists", lambda _: calls.append(1) or len(calls) > 1)
    monkeypatch.setattr(media_storage, "public_upload_url", lambda relative: f"https://example.test/uploads/{relative}")
    monkeypatch.setattr(feed_persist, "ensure_feed_thumbnail", lambda _: None)

    one = feed_persist.feed_thumbnail_url_for("https://example.test/uploads/feed/missed-feed-photo.png")
    two = feed_persist.feed_thumbnail_url_for("https://example.test/uploads/feed/missed-feed-photo.png")
    assert one is None
    assert two and two.endswith("/feed/thumbs/missed-feed-photo.jpg")
    assert len(calls) == 2


@pytest.mark.parametrize("viewer_id", [42, 99])
def test_feed_card_does_not_download_originals_or_references(monkeypatch, viewer_id):
    import json

    from bot.services import media_input_utils

    base = "https://neuromixbot.com/uploads/"
    result = base + "feed/result.png"
    ref = base + "refs/image/ref.png"
    missing = base + "refs/image/missing.png"
    probes = []
    downloads = []
    monkeypatch.setattr(media_input_utils, "is_local_upload_source", lambda url: url.startswith(base))
    monkeypatch.setattr(media_input_utils, "local_upload_presence_without_download",
                        lambda url: probes.append(url) or url != missing)
    monkeypatch.setattr(media_input_utils, "resolve_local_upload_path",
                        lambda url: downloads.append(url) or "/fake/media")
    monkeypatch.setattr(feed_persist, "feed_thumbnail_url_for", lambda url: None)
    row = {"id": 1, "task_id": "test", "user_id": 42, "model": "nano_banana_2",
           "preset_id": "", "type": "image", "result_url": result, "result_urls": "[]",
           "request_data": json.dumps({"reference_images": [ref, missing]}),
           "prompt": "test", "likes_count": 0, "shares_count": 0, "aspect_ratio": "1:1",
           "created_at": "2026-11-28 10:00:00", "is_public_feed": 1,
           "feed_prompt_visible": 1, "feed_references_visible": 1}
    card = database._generation_row_to_card(row, viewer_user_id=viewer_id)
    assert card["result_url"] == result
    assert card["reference_images"] == ([ref] if viewer_id == 42 else [])
    assert not downloads
    assert result in probes and ref in probes and missing in probes


@pytest.mark.asyncio
@pytest.mark.parametrize("lookup", ["profile_list", "feed_card", "profile_card", "compat_list", "compat_card"])
async def test_profile_and_repeat_card_resolution_runs_off_event_loop(monkeypatch, lookup):
    """Slow object-store HEAD/thumbnail work must not block other updates."""
    from contextlib import asynccontextmanager

    from bot import trend_task_privacy
    from bot.handlers import publication_scope_compat

    rows = [{"id": 1, "is_public_feed": 1}, {"id": 2}, {"id": 3, "is_profile_visible": 1}]
    event_loop_thread = threading.get_ident()
    calls = []

    class Cursor:
        async def fetchall(self):
            return rows

        async def fetchone(self):
            return rows[0]

    class Connection:
        async def execute(self, *_args):
            return Cursor()

    @asynccontextmanager
    async def connect(*_args, **_kwargs):
        yield Connection()

    async def privacy(values):
        return values

    async def schema_ready():
        return None

    def slow_card(row, *, viewer_user_id, include_unavailable):
        assert threading.get_ident() != event_loop_thread
        assert viewer_user_id == 42
        assert include_unavailable is True
        calls.append(row["id"])
        return {"id": row["id"]} if row["id"] != 2 else None

    monkeypatch.setattr(database.db_backend, "connect", connect)
    monkeypatch.setattr(publication_scope_compat, "_ensure_publication_scope_schema", schema_ready)
    monkeypatch.setattr(trend_task_privacy, "recipe_privacy_rows", privacy)
    monkeypatch.setattr(database, "_generation_row_to_card", slow_card)
    if lookup in ("profile_list", "compat_list"):
        get_list = (database.get_user_feed_generations if lookup == "profile_list"
                    else publication_scope_compat.get_user_profile_generations)
        result = await get_list(42, include_unavailable=True)
        assert [card["id"] for card in result] == [1, 3]
        if lookup == "compat_list":
            assert [card["publication_scope"] for card in result] == ["feed", "profile"]
        assert sorted(calls) == [1, 2, 3]
    elif lookup == "compat_card":
        async def fetch_row(*_args, **_kwargs):
            return rows[0]

        monkeypatch.setattr(publication_scope_compat, "_fetch_generation_with_author", fetch_row)
        result = await publication_scope_compat._profile_card(1, viewer_user_id=42)
        assert result["id"] == 1 and result["publication_scope"] == "feed"
        assert calls == [1]
    else:
        get_card = (database.get_feed_generation_card if lookup == "feed_card"
                    else database.get_profile_generation_card)
        result = await get_card(1, viewer_user_id=42, include_unavailable=True)
        assert result["id"] == 1
        assert calls == [1]
