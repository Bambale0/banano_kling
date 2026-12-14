import asyncio
import base64
import threading
from unittest.mock import AsyncMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from bot import miniapp


@pytest.mark.asyncio
async def test_slow_video_storage_allows_other_miniapp_requests(monkeypatch):
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()

    def save(raw, extension):
        loop.call_soon_threadsafe(started.set)
        if not release.wait(timeout=2):
            return None
        assert raw == video
        assert extension == "mp4"
        return "/uploads/test.mp4"

    monkeypatch.setattr(miniapp, "_get_user_context", AsyncMock(return_value=(123, {})))
    monkeypatch.setattr(miniapp, "save_reference_file", AsyncMock(return_value=(None, None)))
    monkeypatch.setattr(miniapp, "_save_uploaded_file_lazy", save)
    app = web.Application()
    app.router.add_post("/mini-app/api/upload", miniapp.miniapp_upload)

    async def health(_request):
        return web.json_response({"status": "ok"})

    app.router.add_get("/health", health)
    video = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 12
    async with TestClient(TestServer(app)) as client:
        upload = asyncio.create_task(client.post("/mini-app/api/upload", json={
            "init_data": "fixture",
            "file_kind": "trend_video_preview",
            "filename": "test.mp4",
            "content_type": "video/mp4",
            "data_base64": base64.b64encode(video).decode(),
        }))
        try:
            await asyncio.wait_for(started.wait(), timeout=3)
            assert not upload.done(), "Video storage must still be waiting"
            ready = await asyncio.wait_for(client.get("/health"), timeout=1)
            assert ready.status == 200
        finally:
            release.set()
            response = await asyncio.wait_for(upload, timeout=3)
        assert response.status == 200, await response.text()
        assert (await response.json())["url"] == "/uploads/test.mp4"


@pytest.mark.asyncio
async def test_multipart_failure_logs_reason_and_upload_id_without_body(caplog):
    app = web.Application()
    app.router.add_post("/mini-app/api/upload", miniapp.miniapp_upload)
    upload_id = "a" * 32

    async with TestClient(TestServer(app)) as client:
        response = await client.post(
            f"/mini-app/api/upload?upload_id={upload_id}",
            data=b"private fixture content",
            headers={"Content-Type": "multipart/form-data; boundary=fixture"},
        )
        assert response.status == 400
        assert (await response.json())["code"] == "invalid_multipart"

    assert f"upload_id={upload_id} code=invalid_multipart reason=missing_start_boundary" in caplog.text
    assert "private fixture content" not in caplog.text
