import io
import json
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
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'runtime.sqlite'}")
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
            await connection.execute("ALTER TABLE generation_tasks ADD COLUMN IF NOT EXISTS result_urls TEXT")
            await connection.execute("ALTER TABLE generation_tasks ADD COLUMN IF NOT EXISTS model TEXT")
            await connection.execute("ALTER TABLE generation_tasks ADD COLUMN IF NOT EXISTS prompt TEXT")
            await connection.execute("ALTER TABLE generation_tasks ADD COLUMN IF NOT EXISTS source_feed_gen_id BIGINT")
            await connection.execute("ALTER TABLE generation_tasks ADD COLUMN IF NOT EXISTS action_type TEXT")
            await connection.execute("ALTER TABLE generation_tasks ADD COLUMN IF NOT EXISTS feed_reference_selection TEXT")
            await connection.execute("ALTER TABLE generation_tasks ADD COLUMN IF NOT EXISTS feed_repeat_reference_selection TEXT")
            await connection.execute("ALTER TABLE generation_tasks ADD COLUMN IF NOT EXISTS is_profile_visible BOOLEAN DEFAULT FALSE")
            await connection.execute("ALTER TABLE user_prompts ADD COLUMN IF NOT EXISTS prompt_text TEXT")
            await connection.execute("ALTER TABLE user_prompts ADD COLUMN IF NOT EXISTS author_id BIGINT")
            await connection.execute("ALTER TABLE user_prompts ADD COLUMN IF NOT EXISTS tags TEXT")
            await connection.execute("ALTER TABLE user_prompts ADD COLUMN IF NOT EXISTS is_public BOOLEAN DEFAULT FALSE")
            for column, definition in (
                ("title", "TEXT"), ("description", "TEXT"), ("category", "TEXT"),
                ("model", "TEXT"), ("generation_settings", "TEXT"), ("source_generation_id", "BIGINT"),
            ):
                await connection.execute(f"ALTER TABLE user_prompts ADD COLUMN IF NOT EXISTS {column} {definition}")
            await connection.commit()
        await _exercise_publication(monkeypatch)


async def _exercise_publication(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from aiohttp import web

    from bot.handlers import publication_scope_compat
    from bot.services import feed_persist

    owner = await database.get_or_create_user(991701)
    await database.get_or_create_user(991702)
    url = "https://example.test/video.mp4"
    source_recipe = {
        "scenario": "reference", "prompt": "private instructions", "resolution": "720P",
        "duration": 6, "aspect_ratio": "adaptive", "audio": True,
        "reference_image_urls": ["https://example.test/portrait.jpg", "https://example.test/coat.jpg"],
    }
    monkeypatch.setattr(feed_persist, "persist_feed_result_urls", AsyncMock(return_value=[url]))
    monkeypatch.setattr(database, "get_feed_generation_card", AsyncMock(return_value={"id": 1}))
    monkeypatch.setattr(publication_scope_compat, "_profile_card", AsyncMock(return_value={"id": 1}))
    async with choices.db_backend.connect() as conn:
        cur = await conn.execute(
            "INSERT INTO generation_tasks (user_id, telegram_id, task_id, type, preset_id, model, status, result_url, "
            "is_public_feed, prompt, request_data) VALUES (?, ?, 'happywan-choice-fixture', "
            "'video', 'happywan', 'happywan', 'completed', ?, FALSE, ?, ?) RETURNING id",
            (owner.id, 991701, url, "private instructions", json.dumps(source_recipe)),
        )
        source_id = (await cur.fetchone())[0]
        await conn.commit()


    draft = await choices.stage_choice(_photo(), actor_telegram_id=991701)
    assert draft.startswith("happywan-choice-draft:") and "://" not in draft
    raw = [{
        "key": "clothes", "label": "Одежда", "image_slot_index": 1,
        "choices": ["Устаревший текст из редактора"],
        "image_choices": [{"id": "coat", "label": "Пальто", "image_url": draft}],
    }]
    with pytest.raises(ValueError, match="своего аккаунта"):
        await choices.prepare_author_choices(raw, source_id=source_id, actor_telegram_id=991702)

    prepared = await choices.prepare_author_choices(raw, source_id=source_id, actor_telegram_id=991701)
    fields = personalization.normalize_repeat_fields(prepared, prompt="Private recipe", allow_happywan_choices=True)
    identity = choices.choice_identity(fields[0]["image_choices"][0]["image_url"])
    assert await choices.published_path(*identity) is None
    write = choices.write_choices_in_publication

    async def fail_after_attach(*args, **kwargs):
        await write(*args, **kwargs)
        raise ValueError("synthetic transaction failure after photo attachment")

    # Actual canonical feed writer/lock; an exception after attachment must
    # roll back both visibility and the choice, not compensate asynchronously.
    monkeypatch.setattr(choices, "write_choices_in_publication", fail_after_attach)
    with pytest.raises(ValueError, match="synthetic transaction failure"):
        await database.share_to_feed(
            source_id, owner.id, happywan_choice_fields=(991701, fields),
            repeat_reference_image_indices=[], repeat_reference_video_indices=[],
        )
    if not choices.db_backend.is_postgres():
        monkeypatch.setenv(personalization.PUBLIC_FEATURE_FLAG, "1")
        module = SimpleNamespace(
            _miniapp_payload=AsyncMock(return_value={
                "init_data": "fixture", "task_id": source_id, "publication_scope": "feed",
                "repeat_user_fields": raw, "repeat_reference_image_indices": [], "repeat_reference_video_indices": [],
            }),
            _payload_bool=lambda value, default=False: bool(value) if value is not None else default,
            _optional_reference_indices=lambda body, name: body.get(name),
            _get_user_context=AsyncMock(return_value=(991701, {"user": owner})),
            _repeat_personalization_allowed=lambda _actor: True,
            normalize_repeat_fields=personalization.normalize_repeat_fields,
            web=web,
        )
        bot = SimpleNamespace(get_me=AsyncMock(side_effect=ValueError("synthetic link failure")))
        response = await publication_scope_compat._miniapp_generation_share_scoped(module, SimpleNamespace(app={"bot": bot}))
        assert response.status == 400
        assert b"synthetic link failure" in response.body
        bot.get_me.side_effect = None
        bot.get_me.return_value = SimpleNamespace(username="fixture_bot")
        response = await publication_scope_compat._miniapp_generation_share_scoped(module, SimpleNamespace(app={"bot": bot}))
        assert response.status == 400
        assert b"synthetic transaction failure" in response.body
    source = await database.get_generation_task_payload(source_id, user_id=owner.id)
    assert not source["is_public_feed"] and not source["is_profile_visible"]
    assert await personalization.get_repeat_fields(source_id) == []
    assert await choices.published_path(*identity) is None
    monkeypatch.setattr(choices, "write_choices_in_publication", write)
    await database.share_to_feed(
        source_id, owner.id, happywan_choice_fields=(991701, fields),
        repeat_reference_image_indices=[], repeat_reference_video_indices=[],
    )
    assert (await choices.published_path(*identity)).is_file()
    assert await personalization.get_repeat_fields(source_id) == fields
    from bot.services import media_input_utils
    from bot.services import wan3_prime_repeat as repeat
    from bot.services import wan3_prime_trends as trends
    from bot.services.wan3_prime_lifecycle import Wan3PrimeActor

    monkeypatch.setattr(trends, "_prepare_published_media", AsyncMock())
    monkeypatch.setattr(repeat, "ensure_repeat_model_available", lambda *_: None)
    monkeypatch.setattr(media_input_utils, "_static_upload_hosts", lambda: {"miniapp.test"})
    admin = Wan3PrimeActor(owner.id, 991701, is_admin=True)
    viewer_row = await database.get_or_create_user(991702)
    viewer = Wan3PrimeActor(viewer_row.id, 991702, is_admin=False)
    trend = await trends.publish_trend(
        admin, task_id="happywan-choice-fixture", title="Одежда", description="",
        replacement_keys=["image:0", "image:1"],
    )
    plan = repeat.public_plan(await trends.get_trend_plan(viewer, trend["trend_id"]))
    assert [slot["binding"] for slot in plan["slots"]] == ["upload", "choice"]
    assert plan["repeat_user_fields"][0]["allow_custom_image"] is True
    assert "private instructions" not in repr(plan) and "/coat.jpg" not in repr(plan)
    own = "https://miniapp.test/uploads/refs/image/991702/own.jpg"
    first = "https://miniapp.test/uploads/refs/image/991702/first.jpg"
    body = {"model": "happywan", "trend_id": trend["trend_id"], "repeat_plan_hash": plan["repeat_plan_hash"],
            "repeat_user_values": {"clothes": f"upload:{own}"}, "repeat_replacements": {"image:0": first}}
    resolved, _, context, _ = await repeat.compile_repeat(viewer, body, object())
    assert resolved["reference_image_urls"] == [first, own]
    async with choices.db_backend.connect() as verify:
        verify.row_factory = choices.db_backend.Row
        await repeat.verify_repeat_in_transaction(verify, context)
    next_draft = await choices.stage_choice(_photo(), actor_telegram_id=991701)
    new = await choices.prepare_author_choices(
        [{**raw[0], "image_choices": [{"id": "coat", "label": "Новая куртка", "image_url": next_draft}]}],
        source_id=source_id, actor_telegram_id=991701,
    )
    next_fields = personalization.normalize_repeat_fields(new, prompt="private instructions", allow_happywan_choices=True)
    next_identity = choices.choice_identity(next_fields[0]["image_choices"][0]["image_url"])
    monkeypatch.setattr(choices, "write_choices_in_publication", fail_after_attach)
    with pytest.raises(ValueError, match="synthetic transaction failure"):
        await database.share_to_feed(
            source_id, owner.id, happywan_choice_fields=(991701, next_fields),
            repeat_reference_image_indices=[], repeat_reference_video_indices=[],
        )
    assert await personalization.get_repeat_fields(source_id) == fields
    assert (await choices.published_path(*identity)).is_file()
    assert await choices.published_path(*next_identity) is None
    monkeypatch.setattr(choices, "write_choices_in_publication", write)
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
    from bot.services import wan3_prime_repeat as repeat

    monkeypatch.setenv(personalization.PUBLIC_FEATURE_FLAG, "1")
    monkeypatch.setattr(database, "get_profile_generation_card", AsyncMock(return_value={"id": source_id}))
    monkeypatch.setattr(repeat, "ensure_repeat_model_available", lambda *_: None)
    viewer = SimpleNamespace(user_id=owner.id + 1, telegram_id=991702)
    plan = repeat.public_plan(await repeat.get_repeat_plan(viewer, source_id))
    _, _, launch_context, _ = await repeat.compile_repeat(
        viewer, {
            "model": "happywan", "source_feed_gen_id": source_id, "repeat_plan_hash": plan["repeat_plan_hash"],
            "repeat_user_values": {"clothes": "coat"},
            "repeat_replacements": {"image:0": "https://example.test/own-photo.jpg"},
        }, object(),
    )
    async with choices.db_backend.connect() as conn:
        conn.row_factory = choices.db_backend.Row
        await repeat.verify_repeat_in_transaction(conn, launch_context)  # actual pre-reserve guard
    assert await choices.all_choices_still_published({identity})
    assert await publication_scope_compat.remove_publication(source_id, owner.id)
    async with choices.db_backend.connect() as verify:
        verify.row_factory = choices.db_backend.Row
        with pytest.raises(ValueError, match="Параметры тренда изменились"):
            await repeat.verify_repeat_in_transaction(verify, context)
    async with choices.db_backend.connect() as conn:
        conn.row_factory = choices.db_backend.Row
        with pytest.raises(ValueError, match="Повтор недоступен"):
            await repeat.verify_repeat_in_transaction(conn, launch_context)
    assert await personalization.get_repeat_fields(source_id) == []
    assert await choices.published_path(*identity) is None
    assert not await choices.all_choices_still_published({identity})
    assert choices.private_choice_path(fields[0]["image_choices"][0]["image_url"]).is_file()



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
        "allow_custom_image": False,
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

    from bot.services import media_input_utils

    monkeypatch.setattr(media_input_utils, "_static_upload_hosts", lambda: {"miniapp.test"})
    assert plan["repeat_user_fields"][0]["allow_custom_image"] is True
    assert fields[0]["allow_custom_image"] is False
    own = "https://miniapp.test/uploads/refs/image/22/viewer.jpg"
    custom = {**body, "repeat_user_values": {"clothes": f"upload:{own}"}}
    effective, _, custom_context, _ = await repeat.compile_repeat(actor, custom, object())
    assert effective["reference_image_urls"] == [viewer_image, own]
    assert custom_context["personalization_hash"] == context["personalization_hash"]
    with pytest.raises(ValueError, match="Загрузите своё изображение"):
        await repeat.compile_repeat(
            actor, {**body, "repeat_user_values": {"clothes": "upload:https://miniapp.test/uploads/refs/image/11/author.jpg"}},
            object(),
        )
    fields[0]["image_choices"][0]["label"] = "Новый вариант"
    with pytest.raises(ValueError, match="Повтор недоступен"):
        await repeat.compile_repeat(actor, body, object())


@pytest.mark.asyncio
async def test_withdrawal_during_final_staging_never_calls_provider(monkeypatch, tmp_path):
    from importlib import import_module
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from bot.services import happywan_transport

    kie_file_upload_service = import_module("bot.services.kie_file_upload_service")
    kie_market_service = import_module("bot.services.kie_market_service")

    submit = AsyncMock()
    direct_upload = AsyncMock(return_value="https://provider.test/temporary.jpg")
    persist = AsyncMock()
    final_check = AsyncMock(return_value=False)
    monkeypatch.setattr(kie_market_service, "kie_market_service", SimpleNamespace(api_key="mock", _post_json=submit))
    monkeypatch.setattr(kie_file_upload_service, "kie_file_upload_service", SimpleNamespace(
        upload_private_or_local_image_path=direct_upload,
    ))
    monkeypatch.setattr(choices, "published_path", AsyncMock(return_value=tmp_path / "synthetic.jpg"))
    monkeypatch.setattr(choices, "all_choices_still_published", final_check)
    value = await happywan_transport.submit_happywan(
        "happywan/video", {"reference_image_urls": [choices.choice_url(45, "a" * 32)]}, persist_input=persist,
    )
    assert value["success"] is False
    direct_upload.assert_awaited_once()
    persist.assert_awaited_once()
    final_check.assert_awaited_once_with({(45, "a" * 32)})
    submit.assert_not_awaited()
