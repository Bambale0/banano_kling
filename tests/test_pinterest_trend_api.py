import pytest

from bot import pinterest_trend_api as pinterest_api
from bot.pinterest_trend_api import (
    _augmented_prompt,
    _lock_pinterest_run,
    _measurement,
    _pinterest_reference_limit,
    _reference_urls,
    _selected_pinterest_model,
    _validated_pinterest_url,
)
from bot.trend_api import TrendRunValidationError, TrustedTrendRun


def test_pinterest_url_accepts_only_expected_hosts():
    assert _validated_pinterest_url("https://www.pinterest.com/pin/123/") == (
        "https://www.pinterest.com/pin/123/"
    )
    assert _validated_pinterest_url("https://pin.it/abc123") == "https://pin.it/abc123"
    assert _validated_pinterest_url("https://i.pinimg.com/736x/a/b/c/photo.jpg").startswith(
        "https://i.pinimg.com/"
    )

    with pytest.raises(TrendRunValidationError):
        _validated_pinterest_url("https://evil.example/pinterest.com/pin/123")

    with pytest.raises(TrendRunValidationError):
        _validated_pinterest_url("file:///etc/passwd")


def test_pinterest_repeat_requires_exact_reference_then_user_photo():
    refs = _reference_urls(
        {
            "reference_urls": [
                "https://i.pinimg.com/reference.jpg",
                "https://tanyapi.chillcreative.ru/uploads/user.jpg",
            ]
        }
    )
    assert refs == (
        "https://i.pinimg.com/reference.jpg",
        "https://tanyapi.chillcreative.ru/uploads/user.jpg",
    )

    for invalid in ([], ["https://i.pinimg.com/reference.jpg"], ["a", "b", "c"]):
        with pytest.raises(TrendRunValidationError):
            _reference_urls({"reference_urls": invalid})

    with pytest.raises(TrendRunValidationError):
        _reference_urls(
            {
                "reference_urls": [
                    "https://i.pinimg.com/same.jpg",
                    "https://i.pinimg.com/same.jpg",
                ]
            }
        )


def test_measurements_are_optional_but_bounded():
    assert _measurement({}, "height_cm", minimum=120, maximum=230) is None
    assert _measurement({"height_cm": "165"}, "height_cm", minimum=120, maximum=230) == 165
    assert _measurement({"weight_kg": 55}, "weight_kg", minimum=30, maximum=250) == 55

    with pytest.raises(TrendRunValidationError):
        _measurement({"height_cm": 50}, "height_cm", minimum=120, maximum=230)
    with pytest.raises(TrendRunValidationError):
        _measurement({"weight_kg": "abc"}, "weight_kg", minimum=30, maximum=250)


def test_augmented_prompt_keeps_reference_roles_and_identity_unambiguous():
    prompt = _augmented_prompt(
        "Create a realistic portrait.",
        height_cm=165,
        weight_kg=55,
    )

    assert prompt.startswith("Create a realistic portrait.")
    assert "Image 1 = SCENE_REFERENCE" in prompt
    assert "Image 2 = USER_IDENTITY_REFERENCE" in prompt
    assert "only identity anchor" in prompt
    assert "identity from USER_IDENTITY_REFERENCE always wins" in prompt
    assert "height 165 cm" in prompt
    assert "weight 55 kg" in prompt
    assert "photorealistic" in prompt.lower()


async def test_pinterest_run_defaults_to_banana_pro_2k():
    stored = TrustedTrendRun(
        trend_id=42,
        kind="image",
        prompt="admin changed prompt",
        model="seedream_edit",
        ratio="1:1",
        reference_urls=(
            "https://i.pinimg.com/reference.jpg",
            "https://tanyapi.chillcreative.ru/uploads/user.jpg",
        ),
        settings={"quality": "4K", "count": 3},
    )

    # No scene URL probe available: keep the configured default ratio.
    locked = await _lock_pinterest_run(stored, height_cm=175, weight_kg=78)

    assert locked.model == "banana_pro"
    assert locked.ratio == "9:16"
    assert locked.settings["ratio"] == "9:16"
    # Pinterest is a person-into-scene transfer: the SCENE stays the composition
    # master (Image 1) and the USER identity follows. Identity-first reordering is
    # forbidden because it reproduced the uploaded user photo instead of the scene.
    assert locked.reference_urls == (
        "https://i.pinimg.com/reference.jpg",
        "https://tanyapi.chillcreative.ru/uploads/user.jpg",
    )
    assert locked.settings["quality"] == "2K"
    assert locked.settings["count"] == 1
    assert locked.settings["reference_count"] == 2
    assert locked.settings["reference_labels"] == ["РЕФЕРЕНС", "ТЫ"]
    assert "SCENE_REFERENCE" in locked.prompt
    assert "USER_IDENTITY_REFERENCE" in locked.prompt
    assert "height 175 cm" in locked.prompt
    assert "weight 78 kg" in locked.prompt
    assert "admin changed prompt" not in locked.prompt



async def test_pinterest_run_defaults_seedream_5_pro_to_high_quality():
    stored = TrustedTrendRun(
        trend_id=42,
        kind="image",
        prompt="admin changed prompt",
        model="banana_pro",
        ratio="1:1",
        reference_urls=(
            "https://tanyapi.chillcreative.ru/uploads/reference.jpg",
            "https://tanyapi.chillcreative.ru/uploads/user.jpg",
        ),
        settings={"quality": "4K", "count": 3},
    )

    locked = await _lock_pinterest_run(
        stored,
        height_cm=175,
        weight_kg=78,
        model="seedream_5_pro",
    )

    assert locked.model == "seedream_5_pro"
    assert locked.settings["model"] == "seedream_5_pro"
    assert locked.settings["quality"] == "high"
    assert locked.settings["count"] == 1
    assert _pinterest_reference_limit("seedream_5_pro") == 5


def test_pinterest_model_choice_is_allowlisted_and_defaults_to_banana():
    assert _selected_pinterest_model({}) == "banana_pro"
    assert _selected_pinterest_model({"model": "seedream_5_pro"}) == "seedream_5_pro"
    with pytest.raises(TrendRunValidationError):
        _selected_pinterest_model({"model": "seedream_edit"})


async def test_lock_pinterest_run_matches_ratio_to_scene_reference(monkeypatch):
    async def fake_probe(url: str):
        assert url == "https://i.pinimg.com/reference.jpg"
        return 3000, 4000

    monkeypatch.setattr(pinterest_api, "probe_image_size", fake_probe)

    stored = TrustedTrendRun(
        trend_id=42,
        kind="image",
        prompt="base",
        model="banana_pro",
        ratio="9:16",
        reference_urls=(
            "https://i.pinimg.com/reference.jpg",
            "https://tanyapi.chillcreative.ru/uploads/user.jpg",
        ),
        settings={"quality": "2K", "count": 1},
    )

    locked = await _lock_pinterest_run(
        stored,
        height_cm=170,
        weight_kg=60,
        scene_url="https://i.pinimg.com/reference.jpg",
    )

    # A 3:4 source must stay 3:4 instead of being stretched to 9:16.
    assert locked.ratio == "3:4"
    assert locked.settings["ratio"] == "3:4"


async def test_lock_pinterest_run_keeps_ratio_when_probe_fails(monkeypatch):
    async def failing_probe(url: str):
        return None

    monkeypatch.setattr(pinterest_api, "probe_image_size", failing_probe)

    stored = TrustedTrendRun(
        trend_id=42,
        kind="image",
        prompt="base",
        model="banana_pro",
        ratio="9:16",
        reference_urls=(
            "https://i.pinimg.com/broken.jpg",
            "https://tanyapi.chillcreative.ru/uploads/user.jpg",
        ),
        settings={"quality": "2K", "count": 1},
    )

    locked = await _lock_pinterest_run(
        stored,
        height_cm=170,
        weight_kg=60,
        scene_url="https://i.pinimg.com/broken.jpg",
    )

    assert locked.ratio == "9:16"


def test_trend_runner_uses_lazy_image_launcher_after_miniapp_lazy_import_refactor():
    import inspect

    from bot import trend_api

    source = inspect.getsource(trend_api._run_image_trend)
    assert "_start_image_generation_task_lazy" in source
    assert "miniapp_module._start_image_generation_task(" not in source


@pytest.mark.asyncio
async def test_pinterest_repeat_downstream_rejection_has_stable_code_and_request_id(
    monkeypatch, caplog
):
    import json
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from aiohttp import web

    from bot import miniapp as miniapp_module

    request_id = "pinterest-request-12345678"
    body = {
        "trend_id": 42,
        "reference_urls": [
            "https://i.pinimg.com/reference.jpg",
            "https://tanyapi.chillcreative.ru/uploads/user.jpg",
        ],
        "height_cm": 165,
        "weight_kg": 55,
        "model": "banana_pro",
        "client_request_id": request_id,
        "init_data": "SYNTHETIC_PRIVATE_AUTH",
    }

    class Request:
        app = web.Application()

        async def json(self):
            return dict(body)

    trusted = TrustedTrendRun(
        trend_id=42,
        kind="image",
        prompt="safe synthetic prompt",
        model="banana_pro",
        ratio="1:1",
        reference_urls=tuple(body["reference_urls"]),
        settings={"quality": "2K", "count": 1},
    )
    monkeypatch.setattr(
        miniapp_module,
        "_get_user_context",
        AsyncMock(return_value=(123456, {"user": SimpleNamespace(id=77)})),
    )
    monkeypatch.setattr(
        pinterest_api,
        "get_prompt_by_id",
        AsyncMock(return_value={"id": 42, "title": "Pinterest repeat", "tags": ["pinterest"]}),
    )
    monkeypatch.setattr(pinterest_api, "trusted_trend_run", lambda _prompt, _refs: trusted)
    monkeypatch.setattr(
        pinterest_api,
        "_lock_pinterest_run",
        AsyncMock(return_value=trusted),
    )
    monkeypatch.setattr(
        pinterest_api,
        "_run_image_trend",
        AsyncMock(return_value=web.json_response({"ok": False, "error": "synthetic rejection"}, status=400)),
    )

    with caplog.at_level("WARNING", logger="bot.pinterest_trend_api"):
        response = await pinterest_api.miniapp_run_pinterest_repeat(Request())
    payload = json.loads(response.text)

    assert response.status == 400
    assert payload["code"] == "pinterest_run_rejected"
    assert payload["request_id"] == request_id
    assert payload["retry_same_request"] is False
    assert f"request_id={request_id}" in caplog.text
    assert "trend_id=42" in caplog.text
    assert "stage=dispatch" in caplog.text
    assert "SYNTHETIC_PRIVATE_AUTH" not in caplog.text
