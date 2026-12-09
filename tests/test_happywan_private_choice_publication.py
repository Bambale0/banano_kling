import io
import os

import pytest
from PIL import Image

from bot import database
from bot import repeat_personalization as personalization
from bot.services import happywan_repeat_choices as choices


def _photo():
    data = io.BytesIO()
    Image.new("RGB", (320, 320), "blue").save(data, format="PNG")
    return data.getvalue()


@pytest.mark.asyncio
async def test_choice_draft_owner_publish_and_revoke(monkeypatch, tmp_path):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(database, "DATABASE_PATH", str(tmp_path / "runtime.sqlite"))
    monkeypatch.setattr(choices, "_ROOT", tmp_path / "private")
    await database.init_db()
    await _exercise_publication(monkeypatch)


@pytest.mark.asyncio
@pytest.mark.skipif(os.environ.get("RUNTIME_POSTGRES_TEST") != "1", reason="requires isolated PostgreSQL")
async def test_choice_draft_owner_publish_and_revoke_postgres(monkeypatch, tmp_path):
    import psycopg

    from tests.runtime72_postgres_fixture import runtime_postgres_schema

    monkeypatch.setattr(choices, "_ROOT", tmp_path / "private")
    async with runtime_postgres_schema():
        async with await psycopg.AsyncConnection.connect(os.environ["DATABASE_URL"]) as connection:
            await connection.execute("ALTER TABLE generation_tasks ADD COLUMN IF NOT EXISTS telegram_id BIGINT")
            await connection.execute("ALTER TABLE generation_tasks ADD COLUMN IF NOT EXISTS type TEXT")
            await connection.execute("ALTER TABLE generation_tasks ADD COLUMN IF NOT EXISTS preset_id TEXT")
            await connection.execute("ALTER TABLE generation_tasks ADD COLUMN IF NOT EXISTS result_url TEXT")
            await connection.execute("ALTER TABLE generation_tasks ADD COLUMN IF NOT EXISTS is_profile_visible BOOLEAN DEFAULT FALSE")
            await connection.commit()
        await _exercise_publication(monkeypatch)


async def _exercise_publication(monkeypatch):
    owner = await database.get_or_create_user(991701)
    async with choices.db_backend.connect() as conn:
        cur = await conn.execute(
            "INSERT INTO generation_tasks (user_id, telegram_id, task_id, type, preset_id, status, result_url, is_public_feed) "
            "VALUES (?, ?, 'happywan-choice-fixture', 'video', 'happywan', 'completed', 'https://example.test/video.mp4', TRUE) RETURNING id",
            (owner.id, 991701),
        )
        source_id = (await cur.fetchone())[0]
        await conn.commit()


    draft = await choices.stage_choice(_photo(), actor_telegram_id=991701)
    assert draft.startswith("happywan-choice-draft:") and "://" not in draft
    raw = [{
        "key": "clothes", "label": "Одежда", "image_slot_index": 1,
        "image_choices": [{"id": "coat", "label": "Пальто", "image_url": draft}],
    }]
    with pytest.raises(ValueError, match="своего аккаунта"):
        await choices.prepare_author_choices(raw, source_id=source_id, actor_telegram_id=991702)

    prepared = await choices.prepare_author_choices(raw, source_id=source_id, actor_telegram_id=991701)
    fields = personalization.normalize_repeat_fields(prepared, prompt="Private recipe", allow_happywan_choices=True)
    identity = choices.choice_identity(fields[0]["image_choices"][0]["image_url"])
    assert await choices.published_path(*identity) is None
    token, previous = await personalization.save_repeat_fields(source_id, fields, actor_telegram_id=991701)
    assert await personalization.get_repeat_fields(source_id) == fields
    assert await choices.published_path(*identity) is None  # pending write on an already-public source
    assert await personalization.restore_repeat_fields_if_current(
        source_id, expected_token=token, previous_fields=previous, actor_telegram_id=991701,
    )
    assert await choices.published_path(*identity) is None  # failed publication
    token, _ = await personalization.save_repeat_fields(source_id, fields, actor_telegram_id=991701)
    await choices.confirm_publication(source_id, 991701, token, fields)
    assert (await choices.published_path(*identity)).is_file()
    expired = await choices.stage_choice(_photo(), actor_telegram_id=991701)
    expired_path = choices._ROOT / (expired.split(":")[1] + ".jpg")
    async with choices.db_backend.connect() as conn:
        await conn.execute(
            "UPDATE generation_repeat_choice_uploads SET created_at = '2000-01-01 00:00:00' WHERE owner_telegram_id = ?",
            (991701,),
        )
        await conn.commit()
    with pytest.raises(ValueError, match="своего аккаунта"):
        await choices.prepare_author_choices(
            [{**raw[0], "image_choices": [{"id": "coat", "label": "Пальто", "image_url": expired}]}],
            source_id=source_id, actor_telegram_id=991701,
        )
    await choices.stage_choice(_photo(), actor_telegram_id=991701)
    assert not expired_path.exists()
    assert (await choices.published_path(*identity)).is_file()  # old but ever-published
    token, _ = await personalization.clear_repeat_fields(source_id, actor_telegram_id=991701)
    await choices.confirm_publication(source_id, 991701, token, [])
    assert await choices.published_path(*identity) is None


@pytest.mark.parametrize(("scenario", "expected"), [("reference", True), ("edit", True), ("frames", False), ("text", False), ("extend", False)])
def test_happywan_catalog_only_in_modes_with_numbered_photos(scenario, expected):
    detail = {"type": "video", "model": "happywan", "request_data": {
        "scenario": scenario, "reference_image_urls": ["https://example.test/image.jpg"],
    }}
    assert personalization.repeat_image_mode_supported(detail) is expected
    detail["request_data"]["reference_image_urls"].clear()
    assert personalization.repeat_image_mode_supported(detail) is False


@pytest.mark.asyncio
async def test_happywan_replaces_only_the_named_photo_and_rejects_stale_membership(monkeypatch, tmp_path):
    import json
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from bot.services import wan3_prime_repeat as repeat
    from bot.services.happywan_contract import build_request

    monkeypatch.setenv(personalization.PUBLIC_FEATURE_FLAG, "1")
    returned = choices.choice_url(45, "a" * 32)
    source = {"id": 45, "user_id": 1, "telegram_id": 11, "type": "video", "model": "happywan",
              "status": "completed", "is_public_feed": True,
              "request_data": {"scenario": "reference", "resolution": "720P", "aspect_ratio": "adaptive",
                               "duration": 6, "audio": True, "prompt": "private instructions",
                               "reference_image_urls": ["https://example.test/private-portrait.jpg",
                                                        "https://example.test/private-coat.jpg"]}}
    fields = [{
        "key": "clothes", "label": "Одежда", "type": "text", "required": True, "image_slot_index": 1,
        "image_choices": [{"id": "coat", "label": "Пальто", "image_url": returned}],
    }]
    monkeypatch.setattr(database, "get_profile_generation_card", AsyncMock(return_value={"id": 45}))
    monkeypatch.setattr(database, "get_generation_task_payload", AsyncMock(return_value=source))
    monkeypatch.setattr(personalization, "get_repeat_fields", AsyncMock(return_value=fields))
    monkeypatch.setattr(choices, "published_path", AsyncMock(return_value=tmp_path / "synthetic.jpg"))
    monkeypatch.setattr(repeat, "ensure_repeat_model_available", lambda *_: None)
    actor = SimpleNamespace(user_id=2, telegram_id=22)
    plan = repeat.public_plan(await repeat.get_repeat_plan(actor, 45))
    assert "private instructions" not in json.dumps(plan) and "private-coat" not in json.dumps(plan)
    assert [slot["binding"] for slot in plan["slots"]] == ["upload", "choice"]
    viewer_image = "https://example.test/viewer.jpg"
    body = {"model": "happywan", "source_feed_gen_id": 45, "repeat_plan_hash": plan["repeat_plan_hash"],
            "repeat_user_values": {"clothes": "coat"}, "repeat_replacements": {"image:0": viewer_image}}
    effective, _, context, _ = await repeat.compile_repeat(actor, body, object())
    assert effective["reference_image_urls"] == [viewer_image, returned]
    assert "@Image2" in effective["prompt"]
    assert context["personalization_hash"]
    wire = build_request(model="happywan/video", scenario="reference", prompt=effective["prompt"],
                         images=effective["reference_image_urls"])["input"]
    assert wire["reference_image_urls"] == [viewer_image, returned]
    fields[0]["image_choices"][0]["label"] = "Новый вариант"
    with pytest.raises(ValueError, match="Разрешение изменилось"):
        await repeat.compile_repeat(actor, body, object())
