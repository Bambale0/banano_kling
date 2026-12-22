import pytest

from bot.model_capabilities import (
    get_video_capability,
    max_video_references,
    normalize_video_model_key,
)
from bot.services.kling_service import KlingService
from bot.video_generation_contract import (
    build_repeat_video_state,
    normalize_video_request,
    validate_video_request,
)


def test_capability_registry_contains_advanced_models():
    assert get_video_capability("v3_4k") is not None
    assert get_video_capability("motion_control_v30") is not None
    assert get_video_capability("seedance_2_fast") is not None
    assert normalize_video_model_key("kling-3.0-4k") == "v3_4k"
    assert max_video_references("seedance_2_fast") == 3


def test_video_request_preserves_advanced_inputs():
    payload = normalize_video_request(
        {
            "v_model": "seedance_2_fast",
            "prompt": "A cinematic scene",
            "duration": 10,
            "aspect_ratio": "9:16",
            "reference_images": ["https://cdn/a.png"],
            "video_references": ["https://cdn/a.mp4", "https://cdn/b.mp4"],
            "audio_references": ["https://cdn/a.mp3"],
        }
    )
    assert payload["v_model"] == "seedance_2_fast"
    assert payload["v_duration"] == 10
    assert payload["v_ratio"] == "9:16"
    assert payload["reference_images"] == ["https://cdn/a.png"]
    assert payload["v_reference_videos"] == [
        "https://cdn/a.mp4",
        "https://cdn/b.mp4",
    ]
    assert payload["v_reference_audio"] == ["https://cdn/a.mp3"]


def test_validation_reports_raw_overflow():
    errors = validate_video_request(
        {
            "v_model": "motion_control_v30",
            "v_reference_videos": ["a", "b"],
        }
    )
    assert errors
    assert "Too many video references" in errors[0]


def test_repeat_keeps_private_media_for_owner():
    state = build_repeat_video_state(
        {
            "v_model": "seedance_2_fast",
            "user_prompt": "repeat me",
            "reference_images": ["image"],
            "v_reference_videos": ["video"],
            "v_reference_audio": ["audio"],
        },
        include_private_media=True,
    )
    assert state["reference_images"] == ["image"]
    assert state["v_reference_videos"] == ["video"]
    assert state["v_reference_audio"] == ["audio"]


def test_repeat_restores_legacy_miniapp_seedance25_params():
    from types import SimpleNamespace

    legacy_task = SimpleNamespace(
        prompt="miniapp seedance prompt",
        duration=9,
        aspect_ratio="9:16",
    )
    state = build_repeat_video_state(
        {
            "source": "miniapp",
            "release": "seedance_2_5_public",
            "v_model": "seedance_2_5",
            "v_type": "video",
            "seedance25_scenario": "multimodal",
            "resolution": "720p",
            "reference_images": ["image"],
        },
        include_private_media=True,
        task=legacy_task,
    )
    assert state["user_prompt"] == "miniapp seedance prompt"
    assert int(state["v_duration"]) == 9
    assert state["v_ratio"] == "9:16"
    assert state["reference_images"] == ["image"]
    assert state["v_model"] == "seedance_2_5"


@pytest.mark.asyncio
async def test_kling_4k_payload_keeps_mode(monkeypatch):
    service = KlingService(kie_key="test")
    captured = {}

    async def fake_post(endpoint, payload):
        captured["endpoint"] = endpoint
        captured["payload"] = payload
        return {"task_id": "task"}

    monkeypatch.setattr(service, "_kie_post", fake_post)
    await service.generate_video(
        prompt="test",
        model="v3_4k",
        duration=12,
        aspect_ratio="16:9",
        image_input=["https://cdn/ref.png"],
        sound=True,
        multi_shots=True,
    )
    assert captured["payload"]["model"] == "kling-3.0/video"
    assert captured["payload"]["input"]["mode"] == "4k"
    assert captured["payload"]["input"]["duration"] == "12"


@pytest.mark.asyncio
async def test_motion_v30_routes_to_kling_30(monkeypatch):
    service = KlingService(kie_key="test")
    captured = {}

    async def fake_post(endpoint, payload):
        captured["payload"] = payload
        return {"task_id": "task"}

    monkeypatch.setattr(service, "_kie_post", fake_post)
    await service.generate_video(
        prompt="move",
        model="motion_control_v30",
        image_url="https://cdn/person.png",
        video_urls=["https://cdn/motion.mp4"],
        mode="1080p",
    )
    assert captured["payload"]["model"] == "kling-3.0/motion-control"
    assert captured["payload"]["input"]["mode"] == "1080p"

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "http_status,body,expected_log",
    [
        (503, "<html>synthetic-private-body</html>", "Kie.ai GET HTTP error: status=503"),
        (200, "<html>synthetic-private-body</html>", "Kie.ai GET invalid JSON: status=200"),
        (200, '{"code":200,"data":["synthetic-private-body"]}', "Kie.ai status invalid data structure"),
        (200, '{"code":200,"data":{"state":"success","resultUrl":"https://example.test/video.mp4"}}', None),
    ],
)
async def test_kling_status_boundary_preserves_http_error_and_rejects_malformed_data(
    monkeypatch, caplog, http_status, body, expected_log
):
    import importlib
    import json
    from unittest.mock import AsyncMock

    module = importlib.import_module("bot.services.kling_service")
    calls = []
    sleep = AsyncMock()
    monkeypatch.setattr("asyncio.sleep", sleep)

    class Response:
        status = http_status

        def __init__(self):
            self.headers = {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def text(self):
            return body

        async def json(self, *, content_type=None):
            assert content_type is None
            assert http_status != 503, "a 503 body must never become task state"
            return json.loads(body)

    class Session:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def get(self, url, **kwargs):
            calls.append((url, kwargs["params"]))
            return Response()

    monkeypatch.setattr(module.aiohttp, "ClientSession", Session)
    service = KlingService(kie_key="synthetic-key")
    result = await service.get_task_status("synthetic-task")

    assert len(calls) == (2 if http_status == 503 else 1)
    assert all(call == calls[0] for call in calls)
    assert calls[0][1] == {"taskId": "synthetic-task"}
    assert sleep.await_count == (1 if http_status == 503 else 0)
    if expected_log:
        assert result is None
        assert expected_log in caplog.text
        assert "synthetic-private-body" not in caplog.text
    else:
        assert result["data"]["status"] == "success"
        assert result["data"]["output"] == "https://example.test/video.mp4"


@pytest.mark.asyncio
async def test_veo_lite_provider_payload_preserves_model_and_explicit_frames(monkeypatch):
    from bot.services.veo_service import VeoService

    service = VeoService(kie_key="synthetic-key")
    captured = []

    async def fake_post(endpoint, payload):
        captured.append((endpoint, payload))
        return {"task_id": "synthetic-veo-lite"}

    monkeypatch.setattr(service, "_kie_post", fake_post)
    frames = ["https://example.test/first.png", "https://example.test/last.png"]
    result = await service.generate_video(
        prompt="Synthetic scene",
        model="veo3_lite",
        duration=6,
        generation_type="FIRST_AND_LAST_FRAMES_2_VIDEO",
        image_urls=frames,
        aspect_ratio="9:16",
        resolution="1080p",
        seeds=0,
    )
    assert result == {"task_id": "synthetic-veo-lite"}
    assert captured == [("/api/v1/veo/generate", {
        "prompt": "Synthetic scene",
        "model": "veo3_lite",
        "duration": 6,
        "aspect_ratio": "9:16",
        "enableTranslation": True,
        "resolution": "1080p",
        "generationType": "FIRST_AND_LAST_FRAMES_2_VIDEO",
        "imageUrls": frames,
        "seeds": 0,
    })]
