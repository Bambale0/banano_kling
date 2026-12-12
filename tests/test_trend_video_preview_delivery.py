import pytest

from bot import browser_auth


@pytest.mark.asyncio
async def test_public_trend_video_uses_compatible_preview(monkeypatch) -> None:
    calls: list[str] = []

    async def fake_preview(url: str | None) -> dict:
        calls.append(str(url or ""))
        return {"preview_url": "https://example.test/uploads/trend-previews/compatible.mp4"}

    monkeypatch.setattr(
        browser_auth,
        "ensure_trend_preview_assets",
        fake_preview,
    )
    payload = {
        "prompts": [
            {
                "id": 1126,
                "tags": ["trend", "trend-video"],
                "preview_url": "/uploads/refs/video/source.mov",
            },
            {
                "id": 7,
                "tags": ["portrait"],
                "preview_url": "/uploads/ordinary.mp4",
            },
        ]
    }

    result = await browser_auth._with_compatible_trend_previews(payload)

    assert calls == ["/uploads/refs/video/source.mov"]
    assert result["prompts"][0]["preview_url"].endswith("compatible.mp4")
    assert result["prompts"][1]["preview_url"] == "/uploads/ordinary.mp4"


@pytest.mark.asyncio
async def test_trend_without_preview_is_left_untouched(monkeypatch) -> None:
    async def should_not_run(url: str | None) -> dict:
        raise AssertionError("preview service should not run")

    monkeypatch.setattr(
        browser_auth,
        "ensure_trend_preview_assets",
        should_not_run,
    )
    payload = {"prompt": {"id": 1, "tags": ["trend"], "preview_url": ""}}
    assert await browser_auth._with_compatible_trend_previews(payload) == payload


@pytest.mark.asyncio
async def test_conflicting_preview_upload_keeps_original_and_other_cards(monkeypatch):
    from boto3.exceptions import S3UploadFailedError

    calls = []

    async def assets(url):
        calls.append(url)
        if url == "/first.mov":
            raise S3UploadFailedError("OperationAborted")
        return {"preview_url": "/small.mp4", "preview_poster_url": "/poster.jpg"}

    monkeypatch.setattr(browser_auth, "ensure_trend_preview_assets", assets)
    bad = {"id": 1, "tags": ["trend", "trend-video"], "preview_url": "/first.mov"}
    good = {**bad, "id": 2, "preview_url": "/second.mov"}
    payload = {"prompts": [bad, good, dict(bad)]}
    result = await browser_auth._with_compatible_trend_previews(payload)
    first, second, third = result["prompts"]
    assert first == third == bad
    assert second["preview_url"] == "/small.mp4"
    assert second["preview_poster_url"] == "/poster.jpg"
    assert sorted(calls) == ["/first.mov", "/second.mov"]
    assert good["preview_url"] == "/second.mov"
