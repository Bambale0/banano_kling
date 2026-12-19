from pathlib import Path

import pytest

from bot import trend_task_privacy


@pytest.mark.asyncio
async def test_task_detail_redacts_protected_trend_prompt(monkeypatch) -> None:
    async def fake_protected(task_ids: list[str]) -> set[str]:
        assert task_ids == ["trend-task-1"]
        return {"trend-task-1"}

    monkeypatch.setattr(trend_task_privacy, "_protected_task_ids", fake_protected)
    payload = {
        "ok": True,
        "task": {
            "task_id": "trend-task-1",
            "prompt": "SECRET TREND PROMPT",
            "prompt_preview": "SECRET TREND PROMPT",
            "prompt_hidden": False,
            "prompt_actions_allowed": True,
            "feed_prompt_visible": True,
            "source_url": "https://pinterest.com/pin/secret",
            "pinterest_url": "https://pin.it/secret",
            "request_data": {
                "prompt": "SECRET TREND PROMPT",
                "effective_prompt": "SECRET PROVIDER PROMPT",
                "source_url": "https://pinterest.com/pin/secret",
                "pinterest_url": "https://pin.it/secret",
                "reference_images": ["https://example.com/scene.jpg"],
                "source_reference_images": ["https://example.com/user.jpg"],
                "provider_model": "nano-banana-pro",
            },
        },
    }

    sanitized = await trend_task_privacy.sanitize_task_api_payload(payload)
    task = sanitized["task"]
    assert task["prompt"] == ""
    assert task["prompt_preview"] == ""
    assert task["prompt_hidden"] is True
    assert task["prompt_actions_allowed"] is False
    assert task["feed_prompt_visible"] is False
    assert "source_url" not in task
    assert "pinterest_url" not in task
    assert "prompt" not in task["request_data"]
    assert "effective_prompt" not in task["request_data"]
    assert "source_url" not in task["request_data"]
    assert "pinterest_url" not in task["request_data"]
    assert "reference_images" not in task["request_data"]
    assert "source_reference_images" not in task["request_data"]
    assert task["request_data"]["provider_model"] == "nano-banana-pro"
    assert task["request_data"]["prompt_hidden"] is True
    assert task["request_data"]["prompt_actions_allowed"] is False


@pytest.mark.asyncio
async def test_recent_tasks_only_redacts_protected_entries(monkeypatch) -> None:
    async def fake_protected(task_ids: list[str]) -> set[str]:
        assert task_ids == ["normal", "trend"]
        return {"trend"}

    monkeypatch.setattr(trend_task_privacy, "_protected_task_ids", fake_protected)
    payload = {
        "recent_tasks": [
            {
                "task_id": "normal",
                "prompt_preview": "visible",
                "request_data": {"reference_images": ["https://example.com/normal.jpg"]},
            },
            {
                "task_id": "trend",
                "prompt_preview": "secret",
                "request_data": {"reference_images": ["https://example.com/secret.jpg"]},
            },
        ]
    }
    sanitized = await trend_task_privacy.sanitize_task_api_payload(payload)
    assert sanitized["recent_tasks"][0]["prompt_preview"] == "visible"
    assert sanitized["recent_tasks"][0]["request_data"]["reference_images"] == [
        "https://example.com/normal.jpg"
    ]
    assert sanitized["recent_tasks"][1]["prompt_preview"] == ""
    assert sanitized["recent_tasks"][1]["prompt_hidden"] is True
    assert "reference_images" not in sanitized["recent_tasks"][1]["request_data"]


@pytest.mark.asyncio
async def test_privacy_lookup_failure_redacts_every_task_and_reference_link(monkeypatch) -> None:
    async def broken_lookup(task_ids: list[str]) -> set[str]:
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(trend_task_privacy, "_protected_task_ids", broken_lookup)
    payload = {
        "task": {
            "task_id": "unknown-task",
            "prompt": "possibly secret",
            "request_data": {
                "reference_images": ["https://example.com/private.jpg"],
                "provider_model": "nano-banana-pro",
            },
        }
    }

    sanitized = await trend_task_privacy.sanitize_task_api_payload(payload)
    task = sanitized["task"]
    assert task["prompt"] == ""
    assert task["prompt_hidden"] is True
    assert "reference_images" not in task["request_data"]
    assert task["request_data"]["provider_model"] == "nano-banana-pro"


def test_shared_prompt_detail_is_sanitized_even_for_admin_contract() -> None:
    source = Path("bot/browser_auth.py").read_text(encoding="utf-8")
    assert 'request.path == f"{prompt_api_root}/detail"' in source
    assert 'start_param.startswith("prompt_")' in source
    assert "if not viewer_is_admin or shared_prompt_detail:" in source
    assert "payload = await sanitize_task_api_payload(payload)" in source
    assert 'task_detail_path = f"{miniapp_root}/api/task-detail"' in source
    assert 'bootstrap_path = f"{miniapp_root}/api/bootstrap"' in source


@pytest.mark.asyncio
async def test_legacy_privacy_covers_trends_outside_catalog_page(monkeypatch):
    from bot import database
    from bot import db as db_backend

    user = await database.get_or_create_user(920002)
    author = await database.get_or_create_user(920003)
    async with db_backend.connect(database.DATABASE_PATH) as connection:
        await connection.executemany(
            "INSERT INTO user_prompts (author_id, title, prompt_text, tags, status, is_public, uses_count) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(author.id, f"Trend {i}", f"recipe-{i}", '["trend"]', "approved", 1, i)
             for i in range(101)],
        )
        await connection.commit()
    await database.add_generation_task(
        user.id, user.telegram_id, "legacy-trend-task", "image", "test", prompt="recipe-0",
    )
    await database.add_generation_task(
        user.id, user.telegram_id, "ordinary-task", "image", "test", prompt="ordinary user prompt",
    )
    result = await trend_task_privacy.sanitize_task_api_payload({"recent_tasks": [
        {"task_id": "legacy-trend-task", "prompt_preview": "recipe-0"},
        {"task_id": "ordinary-task", "prompt_preview": "ordinary user prompt"},
    ]})
    assert result["recent_tasks"][0]["prompt_hidden"] is True
    assert result["recent_tasks"][0]["prompt_preview"] == ""
    assert result["recent_tasks"][1]["prompt_preview"] == "ordinary user prompt"


@pytest.mark.asyncio
async def test_seedance_trend_task_redacts_every_typed_private_reference(monkeypatch) -> None:
    async def fake_protected(_task_ids: list[str]) -> set[str]:
        return {"seedance-private"}

    monkeypatch.setattr(trend_task_privacy, "_protected_task_ids", fake_protected)
    request_data = {
        "v_image_url": "https://example.test/user.jpg",
        "first_frame_url": "https://example.test/first.jpg",
        "last_frame_url": "https://example.test/last.jpg",
        "reference_images": ["https://example.test/dress.jpg"],
        "reference_image_urls": ["https://example.test/dress2.jpg"],
        "v_reference_videos": ["https://example.test/motion.mp4"],
        "reference_video_urls": ["https://example.test/motion2.mp4"],
        "v_reference_audio": ["https://example.test/voice.mp3"],
        "reference_audios": ["https://example.test/voice2.mp3"],
        "reference_audio_urls": ["https://example.test/voice3.mp3"],
        "fixed_asset_ids": [1, 2, 3],
        "fixed_asset_counts": {"image": 1, "video": 1, "audio": 1},
        "reference_contract": "seedance_identity_first",
        "prompt_source_id": 77,
        "seedance_reference_snapshot": {"images": ["secret"]},
        "provider_model": "bytedance/seedance-2-5",
    }
    payload = {
        "task": {
            "task_id": "seedance-private",
            "prompt": "secret",
            "publication_reference_images": ["https://example.test/user.jpg"],
            "publication_reference_videos": ["https://example.test/motion.mp4"],
            "publication_reference_image_indices": [0],
            "publication_reference_video_indices": [0],
            "feed_reference_selection": {"images": [0], "videos": [0]},
            "feed_references_visible": True,
            "request_data": request_data,
        }
    }

    sanitized = await trend_task_privacy.sanitize_task_api_payload(payload)
    task = sanitized["task"]
    assert "publication_reference_images" not in task
    assert "publication_reference_videos" not in task
    assert "publication_reference_image_indices" not in task
    assert "publication_reference_video_indices" not in task
    assert "feed_reference_selection" not in task
    assert task["feed_references_visible"] is False
    clean = task["request_data"]
    for key in request_data:
        if key in {"fixed_asset_counts", "provider_model"}:
            continue
        assert key not in clean
    assert clean["fixed_asset_counts"] == {"image": 1, "video": 1, "audio": 1}
    assert clean["provider_model"] == "bytedance/seedance-2-5"


@pytest.mark.asyncio
@pytest.mark.parametrize("lookup_fails", [False, True])
async def test_legacy_seedance_repeat_task_detail_http_redacts_retained_images(monkeypatch, lookup_fails):
    import json
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from bot import miniapp
    from bot.handlers import seedance_25_public_release as public

    hidden = "https://example.test/synthetic-hidden-author.png"
    secret_prompt = "Synthetic private recipe @Image1 @Image2"
    payload = {
        "scenario": "multimodal", "duration": 9, "ratio": "9:16",
        "first_frame": None, "last_frame": None,
        "image_urls": ["https://example.test/viewer.png", hidden],
        "video_urls": [], "audio_urls": [], "resolution": "720p",
        "generate_audio": True, "return_last_frame": False,
        "output_format": "mp4", "web_search": False, "nsfw_checker": True,
    }
    stored = public._request_data(payload, is_admin=False, quote=63, source="miniapp")
    # Actual legacy launch persists lineage without the typed-contract marker.
    stored.update(source_feed_gen_id=42, parent_generation_id=42, action_type="repeat")
    assert "video_repeat_contract_version" not in stored
    detail = {
        "task_id": "synthetic-legacy-child", "prompt": secret_prompt,
        "request_data": stored, "publication_reference_images": payload["image_urls"],
        "publication_reference_image_indices": [0, 1],
    }
    fetch = AsyncMock(return_value=detail)
    monkeypatch.setattr(miniapp, "_get_user_context", AsyncMock(return_value=(700001, {})))
    monkeypatch.setattr(miniapp, "_fetch_task_detail", fetch)
    lookup = AsyncMock(side_effect=RuntimeError("synthetic unavailable")) if lookup_fails else AsyncMock(return_value=set())
    monkeypatch.setattr(trend_task_privacy, "_protected_task_ids", lookup)
    request = SimpleNamespace(app={}, json=AsyncMock(return_value={
        "init_data": "synthetic", "task_id": "synthetic-legacy-child",
    }))

    response = await miniapp.miniapp_task_detail(request)

    assert response.status == 200
    fetch.assert_awaited_once_with(700001, "synthetic-legacy-child")
    result = json.loads(response.text)["task"]
    assert hidden not in response.text
    assert secret_prompt not in response.text
    assert "publication_reference_images" not in result
    assert "reference_images" not in result["request_data"]
    assert result["prompt_hidden"] is True
    assert result["prompt_actions_allowed"] is False
    # Redaction must not destroy the server recipe required by future repeats.
    assert stored["reference_images"] == payload["image_urls"]
    assert detail["prompt"] == secret_prompt



@pytest.mark.asyncio
async def test_explicitly_private_bootstrap_tasks_skip_redundant_database_lookup(monkeypatch) -> None:
    from unittest.mock import AsyncMock

    lookup = AsyncMock(return_value=set())
    monkeypatch.setattr(trend_task_privacy, "_protected_task_ids", lookup)
    response = await trend_task_privacy.sanitize_task_api_payload({
        "recent_tasks": [
            {
                "task_id": "already-private",
                "prompt_hidden": True,
                "prompt_actions_allowed": False,
                "prompt_preview": "never expose this",
                "request_data": {
                    "reference_images": ["https://example.test/private.jpg"],
                    "provider_model": "synthetic-model",
                },
            },
        ],
    })
    lookup.assert_not_awaited()
    task = response["recent_tasks"][0]
    assert task["prompt_preview"] == ""
    assert task["prompt_hidden"] is True
    assert task["prompt_actions_allowed"] is False
    assert task["request_data"]["provider_model"] == "synthetic-model"
    assert "reference_images" not in task["request_data"]


@pytest.mark.asyncio
async def test_mixed_privacy_lookup_checks_only_unresolved_tasks(monkeypatch) -> None:
    from unittest.mock import AsyncMock

    lookup = AsyncMock(return_value={"historical-trend"})
    monkeypatch.setattr(trend_task_privacy, "_protected_task_ids", lookup)
    response = await trend_task_privacy.sanitize_task_api_payload({
        "recent_tasks": [
            {"task_id": "already-private", "prompt_hidden": True, "prompt_preview": "hide"},
            {"task_id": "public-original", "prompt_preview": "show"},
            {"task_id": "historical-trend", "prompt_preview": "hide historical"},
        ],
    })
    lookup.assert_awaited_once_with(["public-original", "historical-trend"])
    assert response["recent_tasks"][0]["prompt_preview"] == ""
    assert response["recent_tasks"][1]["prompt_preview"] == "show"
    assert response["recent_tasks"][2]["prompt_preview"] == ""


@pytest.mark.asyncio
async def test_legacy_prompt_match_preserves_outer_unicode_whitespace(monkeypatch):
    from bot import database
    from bot import db as db_backend

    owner = await database.get_or_create_user(920102)
    stranger = await database.get_or_create_user(920103)
    prompt = "movie with snow % and _ literal"
    async with db_backend.connect(database.DATABASE_PATH) as connection:
        await connection.execute(
            "INSERT INTO user_prompts (author_id, title, prompt_text, tags, status, is_public) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (owner.id, "Padded private recipe", "\t" + prompt + "\n", '["trend"]', "approved", 1),
        )
        await connection.commit()
    await database.add_generation_task(
        stranger.id, stranger.telegram_id, "padded-private-trend",
        "image", "test", prompt=prompt,
    )
    payload = await trend_task_privacy.sanitize_task_api_payload({
        "task": {"task_id": "padded-private-trend", "prompt_preview": prompt}
    })
    assert payload["task"]["prompt_hidden"] is True
    assert payload["task"]["prompt_preview"] == ""


@pytest.mark.asyncio
async def test_happywan_owner_detail_can_bind_hidden_photo_slots_without_exposing_sources(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from bot import miniapp, repeat_personalization

    task_id = "hidden-happywan"
    secret = "https://example.test/hidden-coat.jpg"
    owned_detail = {
        "task_id": task_id, "feed_id": 41, "type": "video", "model": "happywan",
        "prompt": "", "prompt_hidden": True,
        "request_data": {
            "model": "happywan", "scenario": "reference",
            "source_reference_images": [secret],
            "reference_image_urls": [secret, "https://example.test/hidden-person.jpg"],
        },
        "publication_reference_images": [],
    }
    get_detail = AsyncMock(return_value=owned_detail)
    monkeypatch.setattr(miniapp, "_fetch_task_detail", get_detail)
    monkeypatch.setattr(miniapp, "_get_user_context", AsyncMock(return_value=(5150, {})))
    monkeypatch.setattr(miniapp, "_repeat_personalization_allowed", lambda _: True)
    monkeypatch.setattr(miniapp, "get_repeat_fields", AsyncMock(return_value=[]))
    monkeypatch.setenv(repeat_personalization.PUBLIC_FEATURE_FLAG, "1")
    request = SimpleNamespace(app={}, json=AsyncMock(return_value={"task_id": task_id}))
    response = await miniapp.miniapp_task_detail(request)
    import json
    task = json.loads(response.text)["task"]
    get_detail.assert_awaited_once_with(5150, task_id)
    assert task["repeat_image_slot_indices"] == [0, 1]
    assert secret not in response.text
    assert "publication_reference_images" not in task
    assert task["prompt_hidden"] is True


def test_repeat_target_hints_only_show_selected_published_choices():
    from bot.services.happywan_repeat_choices import choice_url
    from bot.services.repeat_photo_targets import photo_targets

    public = choice_url(-37, "a" * 32)
    plan = {
        "hash": "v1",
        "slots": [
            {"kind": "video"},
            {"kind": "image", "binding": "fixed", "url": "secret"},
            {"kind": "image", "binding": "choice", "choice_key": "coat"},
        ],
        "personalization_fields": [{
            "key": "coat", "label": "Одежда", "original_value": "private",
            "image_choices": [{"id": "red", "image_url": public}],
        }],
    }
    saved = {"repeat_plan_hash": "v1", "repeat_user_values": {"coat": "red"}}
    assert photo_targets(plan, saved, [0, 1]) == [{"index": 1, "label": "Одежда", "preview": public}]
    assert photo_targets(plan, saved, [0]) == []
    assert photo_targets(plan, dict(saved, repeat_plan_hash="old"), [1]) == []
    saved["repeat_user_values"]["coat"] = "upload:secret"
    assert photo_targets(plan, saved, [1]) == [{"index": 1, "label": "Одежда"}]
