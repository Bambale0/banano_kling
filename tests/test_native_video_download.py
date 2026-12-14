"""iPhone download launch is scoped; existing direct links still work."""
import html
import re
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlsplit

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from bot.config import config
from bot.services import media_storage
from bot.services import original_download as download


def _setup(monkeypatch, backend):
    monkeypatch.setattr(config, "MINI_APP_URL", "https://neuromixbot.com/mini-app/")
    monkeypatch.setattr(config, "STATIC_BASE_URL", "https://neuromixbot.com")
    monkeypatch.setattr(config, "BOT_TOKEN", "test-token")
    monkeypatch.setattr(config, "MEDIA_STORAGE_BACKEND", backend)
    app = web.Application()
    download.setup_original_download_routes(app)
    return app


def test_native_button_does_not_wrap_unsigned_external_or_private_links(monkeypatch):
    _setup(monkeypatch, "local")
    from bot.keyboards import get_video_result_keyboard
    from bot.services.wan3_prime_delivery import _markup

    managed = "https://neuromixbot.com/uploads/results/clip.mp4"
    for keyboard in (get_video_result_keyboard(managed), _markup("task", managed)):
        native, direct = [row[0] for row in keyboard.inline_keyboard[:2]]
        assert "?native=page" in native.web_app.url
        assert direct.url == "https://neuromixbot.com/api/media-download/results/clip.mp4"
    for source in (
        "https://elsewhere.test/uploads/results/clip.mp4",
        managed + "?signature=private",
        "https://neuromixbot.com/genjutsu/media/clip.mp4?signature=private",
        "https://neuromixbot.com/uploads/results/image.png",
    ):
        assert download.video_download_mini_app_url(source) is None


@pytest.mark.asyncio
async def test_local_ios_page_and_range_preserve_signed_scope(monkeypatch, tmp_path):
    app = _setup(monkeypatch, "local")
    monkeypatch.setattr(media_storage, "LOCAL_UPLOAD_ROOT", tmp_path)
    (tmp_path / "clip.mp4").write_bytes(b"0123456789")
    managed = "https://neuromixbot.com/uploads/clip.mp4"
    parts = urlsplit(download.video_download_mini_app_url(managed))
    page = f"{parts.path}?{parts.query}"
    async with TestClient(TestServer(app)) as client:
        response = await client.get(page)
        assert response.status == 200
        body = await response.text()
        assert "app.downloadFile" in body and "Открыть в браузере" in body
        assert "script-src 'nonce-" in response.headers["Content-Security-Policy"]
        stream = html.unescape(re.search(r'data-native="([^"]+)"', body)[1])
        assert f'id="browser" href="{html.escape(stream, quote=True)}"' in body
        assert (await client.get(stream.replace("clip.mp4", "other.mp4"))).status == 404
        assert (await client.get(page.replace("native=page", "native=stream"))).status == 404
        head = await client.head(stream)
        assert head.headers["Access-Control-Allow-Origin"] == "https://web.telegram.org"
        assert head.headers["Content-Disposition"].startswith("attachment;")
        chunk = await client.get(stream, headers={"Range": "bytes=2-5"})
        assert chunk.status == 206 and await chunk.read() == b"2345"
        assert chunk.headers["Content-Range"] == "bytes 2-5/10"
        assert (await client.get(parts.path + "?native=stream")).status == 404


@pytest.mark.asyncio
async def test_s3_signed_transfer_keeps_native_cors_range_and_storage_key(monkeypatch):
    app = _setup(monkeypatch, "s3")
    monkeypatch.setattr(media_storage.S3Settings, "from_config",
                        lambda: SimpleNamespace(bucket="only-bucket", key_prefix="uploads"))
    body = BytesIO(b"2345")
    s3 = Mock()
    s3.get_object.return_value = {"Body": body, "ContentLength": 4,
                                  "ContentType": "video/mp4", "ContentRange": "bytes 2-5/10"}
    monkeypatch.setattr(media_storage, "_s3_client", lambda settings: s3)
    path = "/api/media-download/folder/clip.mp4"
    stream = f"{path}?{download._native_query('stream', 'folder/clip.mp4', 15)}"
    async with TestClient(TestServer(app)) as client:
        response = await client.get(stream, headers={"Range": "bytes=2-5"})
        assert response.status == 206 and await response.read() == b"2345"
        assert response.headers["Content-Length"] == "4"
        assert response.headers["Content-Disposition"].startswith("attachment;")
        assert response.headers["Access-Control-Allow-Origin"] == "https://web.telegram.org"
        assert "Location" not in response.headers
        s3.get_object.assert_called_once_with(Bucket="only-bucket", Key="uploads/folder/clip.mp4", Range="bytes=2-5")
        bad = await client.get(stream, headers={"Range": "bytes=1-2,3-4"})
        assert bad.status == 416
        assert (await client.get(path + "?native=stream")).status == 404
    assert body.closed


@pytest.mark.asyncio
async def test_studio_result_uses_owned_task_and_downloads_without_bot_message(monkeypatch, tmp_path):
    from unittest.mock import AsyncMock

    from bot import miniapp, trend_task_privacy

    app = _setup(monkeypatch, "local")
    monkeypatch.setattr(media_storage, "LOCAL_UPLOAD_ROOT", tmp_path)
    (tmp_path / "clip.mp4").write_bytes(b"0123456789")
    managed = "https://neuromixbot.com/uploads/clip.mp4"
    owner = AsyncMock(return_value=(123, {}))
    detail = AsyncMock(return_value={"type": "video", "status": "completed", "result_url": managed})
    monkeypatch.setattr(miniapp, "_get_user_context", owner)
    monkeypatch.setattr(miniapp, "_fetch_task_detail", detail)
    monkeypatch.setattr(miniapp, "_repeat_personalization_allowed", lambda _: False)
    monkeypatch.setattr(trend_task_privacy, "sanitize_task_api_payload", AsyncMock(side_effect=lambda p: p))
    app.router.add_post("/task", miniapp.miniapp_task_detail)
    async with TestClient(TestServer(app)) as client:
        response = await client.post("/task", json={"task_id": "job"})
        task = (await response.json())["task"]
        detail.assert_awaited_once_with(123, "job")
        assert response.headers["Cache-Control"] == "private, no-store"
        assert task["result_url"] == managed
        assert task["video_download"]["file_name"] == "clip.mp4"
        parts = urlsplit(task["video_download"]["native_url"])
        result = await client.get(f"{parts.path}?{parts.query}", headers={"Range": "bytes=2-5"})
        assert result.status == 206 and await result.read() == b"2345"
        assert result.headers["Content-Disposition"].startswith("attachment;")
        detail.return_value = None
        assert (await client.post("/task", json={"task_id": "not-owned"})).status == 404


@pytest.mark.parametrize("kind,status,url", [
    ("video", "pending", "https://neuromixbot.com/uploads/clip.mp4"),
    ("image", "completed", "https://neuromixbot.com/uploads/clip.mp4"),
    ("video", "completed", "https://provider.test/uploads/clip.mp4"),
    ("video", "completed", "https://neuromixbot.com/uploads/clip.mp4?signature=private"),
])
def test_studio_refuses_non_result_and_external_or_private_links(monkeypatch, kind, status, url):
    _setup(monkeypatch, "local")
    assert download.studio_video_download({"type": kind, "status": status, "result_url": url}) is None
