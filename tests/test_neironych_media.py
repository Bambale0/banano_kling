import json
from unittest.mock import AsyncMock

import pytest


@pytest.mark.asyncio
async def test_media_uses_dedicated_credentials_and_replays_same_operation(monkeypatch):
    from bot.services.neironych_media import NeironychMedia

    monkeypatch.setenv("NEIRONYCH_API_KEY", "media-test")
    monkeypatch.setenv("NEIRONYCH_API_BASE_URL", "https://gateway.test/")
    monkeypatch.setenv("NEIRONYCH_MEDIA_MODEL", "qwen-test")
    client = NeironychMedia()
    calls = []

    class Session:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        def post(self, url, **kwargs):
            calls.append((url, kwargs))
            self.status = 503 if len(calls) == 1 else 200
            return self

        async def text(self):
            return json.dumps({"choices": [{"message": {"content": "ok"}}]})

    monkeypatch.setattr("aiohttp.ClientSession", Session)
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    for _ in range(2):
        assert await client.analyze_image(
            image_url="https://example.test/a.jpg", system_prompt="sys", user_instruction="photo"
        ) == "ok"
    keys = [opts["headers"]["Idempotency-Key"] for _, opts in calls]
    assert keys[0] == keys[1] != keys[2]
    for url, opts in calls:
        assert url == "https://gateway.test/v1/chat/completions"
        assert opts["headers"]["Authorization"] == "Bearer media-test"
        assert opts["allow_redirects"] is False
        body = opts["json"]
        assert body["model"] == "qwen-test" and "reasoning" not in body
        assert body["messages"][-1]["content"][-1]["image_url"]["url"].endswith("a.jpg")


def test_no_openrouter_credential_fallback(monkeypatch):
    from bot.services.neironych_media import NeironychMedia

    monkeypatch.delenv("NEIRONYCH_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "unrelated")
    assert not NeironychMedia().enabled


@pytest.mark.asyncio
async def test_timeline_contains_only_timestamped_images(monkeypatch):
    from bot.services.neironych_media import NeironychMedia

    client = NeironychMedia()
    send = AsyncMock(return_value="ok")
    monkeypatch.setattr(client, "_send", send)
    frames = ["data:image/jpeg;base64,QQ==", "data:image/jpeg;base64,Qg=="]
    await client.analyze_video(frames=frames, duration=4, user_instruction="timeline")
    content = send.await_args.args[0][0]["content"]
    assert [b["type"] for b in content] == ["text", "text", "image_url", "text", "image_url"]
    assert [b["image_url"]["url"] for b in content[2::2]] == frames
    assert "1.00" in content[1]["text"] and "3.00" in content[3]["text"]
    assert not send.await_args.kwargs["as_json"]
    with pytest.raises(ValueError):
        await client.analyze_video(frames=[], duration=4, user_instruction="timeline")
    send.assert_awaited_once()
