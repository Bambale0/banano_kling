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


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["photo", "video"])
async def test_qwen4_fallback_after_confirmed_uncharged_primary_failure(monkeypatch, kind):
    from bot.services.neironych_media import NeironychMedia

    monkeypatch.setenv("NEIRONYCH_API_KEY", "media-test")
    monkeypatch.setenv("NEIRONYCH_API_BASE_URL", "https://gateway.test/")
    monkeypatch.setenv("NEIRONYCH_MEDIA_MODEL", "qwen3.8-max")
    monkeypatch.setenv("NEIRONYCH_MEDIA_FALLBACK_MODEL", "qwen4-max")
    client = NeironychMedia()
    posts, lookups = [], []

    class Response:
        def __init__(self, status, data):
            self.status, self.data = status, data

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def text(self):
            return json.dumps(self.data)

    class Session(Response):
        def __init__(self, **kwargs):
            pass

        def post(self, url, **kwargs):
            posts.append((url, kwargs))
            if kwargs["json"]["model"] == "qwen3.8-max":
                return Response(503, {
                    "error": {"type": "provider_temporarily_unavailable"},
                    "request_id": "fba736d2-5187-40bd-8f5e-2c78a928fad7",
                })
            return Response(200, {"choices": [{"message": {"content": "ok"}}]})

        def get(self, url, **kwargs):
            lookups.append((url, kwargs))
            return Response(200, {
                "id": "fba736d2-5187-40bd-8f5e-2c78a928fad7",
                "idempotency_key": posts[0][1]["headers"]["Idempotency-Key"],
                "model_slug": "qwen3.8-max", "status": "failed",
                "actual_charge_rub": None,
                "public_error_code": "provider_temporarily_unavailable",
            })

    monkeypatch.setattr("aiohttp.ClientSession", Session)
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    if kind == "photo":
        result = await client.analyze_image(image_url="https://example.test/a.jpg",
                                           system_prompt="sys", user_instruction="photo")
    else:
        result = await client.analyze_video(frames=["data:image/jpeg;base64,QQ==",
                                                   "data:image/jpeg;base64,Qg=="],
                                            duration=4, user_instruction="timeline")
    assert result == "ok"
    assert len(posts) == 2 and len(lookups) == 1
    primary, fallback = [call[1] for call in posts]
    assert primary["headers"]["Idempotency-Key"] != fallback["headers"]["Idempotency-Key"]
    assert lookups[0][0] == ("https://gateway.test/api/v1/generations/by-client-request-id/"
                            + primary["headers"]["Idempotency-Key"])
    assert lookups[0][1]["headers"]["Authorization"] == "Bearer media-test"
    assert lookups[0][1]["allow_redirects"] is False
    assert fallback["json"] == {**primary["json"], "model": "qwen4-max", "enable_thinking": False}


@pytest.mark.asyncio
@pytest.mark.parametrize("state", [
    "missing", "unknown", "charged", "wrong_key", "wrong_model", "wrong_receipt", "wrong_code",
])
async def test_media_never_uses_fallback_when_primary_finality_is_unconfirmed(monkeypatch, state):
    from bot.services.neironych_media import NeironychMedia

    monkeypatch.setenv("NEIRONYCH_API_KEY", "media-test")
    monkeypatch.setenv("NEIRONYCH_API_BASE_URL", "https://gateway.test/")
    monkeypatch.setenv("NEIRONYCH_MEDIA_MODEL", "qwen3.8-max")
    monkeypatch.setenv("NEIRONYCH_MEDIA_FALLBACK_MODEL", "qwen4-max")
    client = NeironychMedia()
    posts, lookups = [], []

    class Response:
        def __init__(self, status, data):
            self.status, self.data = status, data

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def text(self):
            return json.dumps(self.data)

    class Session(Response):
        def __init__(self, **kwargs):
            pass

        def post(self, url, **kwargs):
            posts.append(kwargs)
            return Response(503, {
                "error": {"type": "provider_temporarily_unavailable"},
                "request_id": "fba736d2-5187-40bd-8f5e-2c78a928fad7",
            })

        def get(self, url, **kwargs):
            lookups.append(url)
            data = {
                "id": "fba736d2-5187-40bd-8f5e-2c78a928fad7",
                "idempotency_key": posts[0]["headers"]["Idempotency-Key"],
                "model_slug": "qwen3.8-max", "status": "failed",
                "actual_charge_rub": None,
                "public_error_code": "provider_temporarily_unavailable",
            }
            changes = {
                "unknown": {"status": "processing"},
                "charged": {"actual_charge_rub": "0.02"},
                "wrong_key": {"idempotency_key": "unrelated"},
                "wrong_model": {"model_slug": "qwen4-max"},
                "wrong_receipt": {"id": "another-request"},
                "wrong_code": {"public_error_code": "insufficient_balance"},
            }
            return Response(404 if state == "missing" else 200, {**data, **changes.get(state, {})})

    monkeypatch.setattr("aiohttp.ClientSession", Session)
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    with pytest.raises(RuntimeError, match="503"):
        await client.analyze_image(image_url="https://example.test/a.jpg",
                                   system_prompt="sys", user_instruction="photo")
    assert posts and lookups
    assert all(p["json"]["model"] == "qwen3.8-max" for p in posts)
    assert len({p["headers"]["Idempotency-Key"] for p in posts}) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [401, 402, "timeout", "bare503"])
async def test_media_no_paid_fallback_when_no_matching_terminal_receipt(monkeypatch, failure):
    from bot.services.neironych_media import NeironychMedia

    monkeypatch.setenv("NEIRONYCH_API_KEY", "media-test")
    monkeypatch.setenv("NEIRONYCH_API_BASE_URL", "https://gateway.test/")
    monkeypatch.setenv("NEIRONYCH_MEDIA_MODEL", "qwen3.8-max")
    monkeypatch.setenv("NEIRONYCH_MEDIA_FALLBACK_MODEL", "qwen4-max")
    client = NeironychMedia()
    posts = []

    class Session:
        def __init__(self, **kwargs):
            self.status = 503 if failure == "bare503" else failure

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        def post(self, url, **kwargs):
            posts.append(kwargs)
            if failure == "timeout":
                raise TimeoutError()
            return self

        async def text(self):
            return "{}"

        def get(self, *_args, **_kwargs):
            raise AssertionError("No matching primary failure receipt")

    monkeypatch.setattr("aiohttp.ClientSession", Session)
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    with pytest.raises(RuntimeError):
        await client.analyze_image(image_url="https://example.test/a.jpg",
                                   system_prompt="sys", user_instruction="photo")
    assert posts and len({p["headers"]["Idempotency-Key"] for p in posts}) == 1
    assert {p["json"]["model"] for p in posts} == {"qwen3.8-max"}


@pytest.mark.asyncio
async def test_video_does_not_send_third_legacy_paid_request_after_media_failure(monkeypatch):
    from bot.services import video_prompt_service as video_module
    from bot.services.video_prompt_service import VideoPromptService

    monkeypatch.setattr(video_module, "media_analysis_provider", AsyncMock(return_value="qwen38"))
    monkeypatch.setattr(video_module.neironych_media, "enabled", True)
    monkeypatch.setattr(video_module.neironych_media, "analyze_video", AsyncMock(side_effect=RuntimeError("503")))
    monkeypatch.setattr(video_module, "_probe_video_duration_sync", lambda _: 2)
    monkeypatch.setattr(video_module, "_extract_frame_data_urls_sync", lambda *_, **_k: [
        "data:image/jpeg;base64,QQ==",
    ])
    service = VideoPromptService(api_key="test-key")
    legacy = AsyncMock(side_effect=AssertionError("Must not call third paid route"))
    monkeypatch.setattr(service, "_analyze_with_gpt55", legacy)
    with pytest.raises(RuntimeError, match="Media analysis unavailable"):
        await service.analyze_video(video_url="https://example.test/video.mp4", video_bytes=b"test")
    legacy.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["photo", "video"])
async def test_default_media_gpt62_responses_contract(monkeypatch, kind):
    from bot.services.neironych_media import NeironychMedia

    monkeypatch.setenv("NEIRONYCH_API_KEY", "media-test")
    monkeypatch.setenv("NEIRONYCH_API_BASE_URL", "https://gateway.test/")
    monkeypatch.delenv("NEIRONYCH_MEDIA_MODEL", raising=False)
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
            return json.dumps({
                "status": "completed",
                "output": [
                    {"type": "reasoning", "summary": []},
                    {"type": "message", "role": "assistant", "content": [
                        {"type": "output_text", "text": "first"},
                        {"type": "output_text", "text": "second"},
                    ]},
                ],
            })

    monkeypatch.setattr("aiohttp.ClientSession", Session)
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    frames = ["data:image/jpeg;base64,QQ==", "data:image/jpeg;base64,Qg=="]
    if kind == "photo":
        result = await client.analyze_image(image_url=frames[0], system_prompt="sys",
                                           user_instruction="Return JSON")
    else:
        result = await client.analyze_video(frames=frames, duration=4, user_instruction="timeline")
    assert result == "first\nsecond"
    assert len(calls) == 2
    assert calls[0][1]["headers"]["Idempotency-Key"] == calls[1][1]["headers"]["Idempotency-Key"]
    for url, opts in calls:
        assert url == "https://gateway.test/v1/responses"
        assert opts["headers"]["Authorization"] == "Bearer media-test"
        assert opts["allow_redirects"] is False
        body = opts["json"]
        assert body["model"] == "gpt-6.2-sol"
        assert body["stream"] is False
        assert body["reasoning"] == {"effort": "low"}
        assert "max_output_tokens" in body and "max_tokens" not in body
        assert "messages" not in body and "enable_thinking" not in body
        content = body["input"][-1]["content"]
        if kind == "photo":
            assert body["input"][0] == {"role": "system", "content": "sys"}
            assert body["text"] == {"format": {"type": "json_object"}}
            assert content == [{"type": "input_text", "text": "Return JSON"},
                               {"type": "input_image", "image_url": frames[0]}]
        else:
            assert "text" not in body
            assert [b["type"] for b in content] == [
                "input_text", "input_text", "input_image", "input_text", "input_image"]
            assert [b["image_url"] for b in content[2::2]] == frames
            assert "1.00" in content[1]["text"] and "3.00" in content[3]["text"]


@pytest.mark.asyncio
@pytest.mark.parametrize("status,output", [
    ("incomplete", [{"type": "message", "role": "assistant", "content": [
        {"type": "output_text", "text": "partial"}]}]),
    ("completed", [{"type": "reasoning", "summary": []}]),
    ("failed", []),
])
async def test_gpt62_rejects_nonfinal_or_empty_response(monkeypatch, status, output):
    from bot.services.neironych_media import NeironychMedia

    monkeypatch.setenv("NEIRONYCH_API_KEY", "media-test")
    monkeypatch.setenv("NEIRONYCH_API_BASE_URL", "https://gateway.test/")
    monkeypatch.setenv("NEIRONYCH_MEDIA_MODEL", "gpt-6.2-sol")

    class Session:
        def __init__(self, **kwargs):
            self.status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        def post(self, url, **kwargs):
            return self

        async def text(self):
            return json.dumps({"status": status, "output": output})

    monkeypatch.setattr("aiohttp.ClientSession", Session)
    with pytest.raises(RuntimeError, match="media"):
        await NeironychMedia().analyze_image(image_url="https://example.test/a.jpg",
                                            system_prompt="sys", user_instruction="photo")


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [24, 48])
async def test_gpt62_long_video_uses_one_chronological_contact_sheet(monkeypatch, count):
    import base64
    import io
    import math

    from PIL import Image

    from bot.services.neironych_media import NeironychMedia

    monkeypatch.setenv("NEIRONYCH_MEDIA_MODEL", "gpt-6.2-sol")
    client = NeironychMedia()
    send = AsyncMock(return_value="timeline")
    monkeypatch.setattr(client, "_send", send)
    frames = []
    colors = [(i * 43 % 256, i * 79 % 256, i * 113 % 256) for i in range(count)]
    for color in colors:
        image = Image.new("RGB", (64, 96), color)
        out = io.BytesIO()
        image.save(out, format="JPEG")
        frames.append("data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode())
    assert await client.analyze_video(frames=frames, duration=count, user_instruction="timeline") == "timeline"
    content = send.await_args.args[0][0]["content"]
    images = [item["image_url"]["url"] for item in content if item["type"] == "image_url"]
    assert len(images) == 1
    assert content[0]["text"].startswith("timeline")
    assert str(count) in content[0]["text"]
    assert send.await_args.kwargs["as_json"] is False
    assert send.await_count == 1
    with Image.open(io.BytesIO(base64.b64decode(images[0].split(",", 1)[1]))) as sheet:
        cols = math.ceil(math.sqrt(count))
        rows = math.ceil(count / cols)
        assert max(sheet.size) <= 1920
        for i, expected in enumerate(colors):
            x = int((i % cols + 0.5) * sheet.width / cols)
            y = int((i // cols + 0.45) * sheet.height / rows)
            assert all(abs(a - b) <= 10 for a, b in zip(sheet.getpixel((x, y)), expected))
