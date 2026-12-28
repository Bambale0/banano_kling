"""Admin editing and Seedance success accounting at the HTTP/runtime seams."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import web


@pytest.fixture(autouse=True)
def isolated_database():
    yield


async def test_seedance_dispatch_links_success_even_with_production_hook_order(monkeypatch):
    from bot import trend_api
    from bot.handlers import trend_seedance_25_compat as seedance
    from bot.handlers import trend_success_compat as metrics

    link = AsyncMock(return_value=True)
    monkeypatch.setattr(metrics, "register_trend_generation_run", link)
    monkeypatch.setattr(seedance, "_run_seedance25_trend", AsyncMock(return_value=web.json_response(
        {"ok": True, "task_id": "seedance-test-task"}
    )))
    await trend_api._run_video_trend(telegram_id=123, user=SimpleNamespace(id=7),
        trend=SimpleNamespace(model="seedance_2_5", trend_id=42))
    link.assert_awaited_once_with(task_id="seedance-test-task", trend_id=42, user_id=7)


async def test_content_requires_admin_before_reading_private_prompt(monkeypatch):
    from bot import miniapp
    from bot import trend_preview_admin as api
    monkeypatch.setattr(miniapp, "_get_user_context", AsyncMock(return_value=(123, {})))
    read = AsyncMock()
    monkeypatch.setattr(api, "get_prompt_by_id", read)
    response = await api.miniapp_admin_trend_content(SimpleNamespace(app={}, json=AsyncMock(return_value={"prompt_id": 42})))
    assert response.status == 403
    read.assert_not_awaited()

@pytest.fixture
async def editor(monkeypatch, tmp_path):
    import json

    import aiosqlite

    from bot import miniapp
    from bot import trend_preview_admin as api
    path = tmp_path / 'editor.db'
    async with aiosqlite.connect(path) as db:
        await db.execute('CREATE TABLE user_prompts (id INTEGER PRIMARY KEY, title TEXT, prompt_text TEXT, generation_settings TEXT, updated_at TEXT, preview_url TEXT, uses_count INTEGER, model TEXT)')
        await db.execute('INSERT INTO user_prompts VALUES (42, ?, ?, ?, NULL, ?, 9, ?)',
                         ('Old title', 'Use @Image1 in a garden', '{}', '/uploads/preview.mp4', 'seedance_2_5'))
        await db.commit()
    async def read(prompt_id):
        async with aiosqlite.connect(path) as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute('SELECT * FROM user_prompts WHERE id=?', (prompt_id,))).fetchone()
            if not row:
                return None
            result = dict(row)
            result.update(tags=['trend'])
            result['generation_settings'] = json.loads(result['generation_settings'])
            return result
    monkeypatch.setattr(api, 'get_prompt_by_id', read)
    monkeypatch.setattr(api.db_backend, 'connect', lambda *a, **kw: aiosqlite.connect(path))
    monkeypatch.setattr(miniapp, '_get_user_context', AsyncMock(return_value=(999999999, {})))
    async def call(**body):
        response = await api.miniapp_admin_trend_content(SimpleNamespace(app={}, json=AsyncMock(return_value={'prompt_id': 42, **body})))
        return response.status, json.loads(response.body)
    return call, read


async def test_admin_reads_edits_and_reopens_without_losing_preview_or_counters(editor):
    call, read = editor
    status, payload = await call()
    assert status == 200
    content = payload['content']
    assert content['prompt_text'] == 'Use @Image1 in a garden'
    status, result = await call(op='update', revision=content['revision'], title='New title', prompt_text='Use @Image1 on a beach')
    assert status == 200
    assert result['content']['prompt_text'] == 'Use @Image1 on a beach'
    _, reopened = await call()
    assert reopened['content']['title'] == 'New title'
    stored = await read(42)
    assert stored['preview_url'] == '/uploads/preview.mp4'
    assert stored['uses_count'] == 9
    # Another editor cannot overwrite the newer content with a stale form.
    status, _ = await call(op='update', revision=content['revision'], title='Stale title')
    assert status == 409


@pytest.mark.parametrize('text', ['', 'No references', 'Use @Image1 and @Video99', 'x' * 30001])
async def test_invalid_edit_leaves_original_intact(editor, text):
    call, read = editor
    _, payload = await call()
    status, _ = await call(op='update', revision=payload['content']['revision'], title='Changed', prompt_text=text)
    assert status == 400
    assert (await read(42))['title'] == 'Old title'


async def test_public_serializer_still_hides_admin_prompt_and_counters(editor):
    from bot.trend_visibility import sanitize_prompt_for_public
    _, read = editor
    private = {**await read(42), 'successful_runs_count': 9}
    public = sanitize_prompt_for_public(private)
    assert public['prompt_text'] == ''
    assert 'successful_runs_count' not in public
    assert 'uses_count' not in public

@pytest.mark.parametrize('raw, expected', [
    ('{"action_type":"trend","trend_id":42,"prompt_source_id":42}', 42),
    ('{"action_type":"trend","trend_id":42,"prompt_source_id":43}', None),
    ('{"action_type":"repeat","trend_id":42,"prompt_source_id":42}', None),
    ('{"action_type":"trend","trend_id":true,"prompt_source_id":true}', None),
    ('{"action_type":"trend","source":"trend","trend_id":42}', 42),
    ('{"action_type":"trend","trend_id":42}', None),
    ('broken json', None), ('[]', None), (None, None),
])
def test_reconciliation_uses_only_matching_persisted_trend_ids(raw, expected):
    from scripts.reconcile_seedance_trend_runs import source_trend_id
    assert source_trend_id(raw) == expected


def test_every_editable_model_has_a_bounded_prompt():
    from bot.trend_preview_admin import _validate_content_prompt
    with pytest.raises(ValueError):
        _validate_content_prompt({'model': 'banana_pro', 'prompt_text': 'old'}, 'x' * 30001)


async def test_content_audit_is_atomic_private_and_append_only(editor):
    import json

    from bot import trend_preview_admin as api
    call, _ = editor
    _, payload = await call()
    status, _ = await call(op='update', revision=payload['content']['revision'], title='New title', prompt_text='Use @Image1 on a beach')
    assert status == 200
    async with api.db_backend.connect() as db:
        row = await (await db.execute('SELECT action, before_state, after_state FROM trend_catalog_audit')).fetchone()
        assert row[0] == 'content_edit'
        assert json.loads(row[1])['title'] == 'Old title'
        assert json.loads(row[2])['title'] == 'New title'
        assert 'garden' not in row[1] and 'beach' not in row[2]
        with pytest.raises(Exception, match='append-only'):
            await db.execute('DELETE FROM trend_catalog_audit')


@pytest.mark.parametrize('raw, expected', [('broken', False), ('{}', False), ('["trend"]', True)])
def test_reconciliation_skips_bad_tags(raw, expected):
    from scripts.reconcile_seedance_trend_runs import has_trend_tag
    assert has_trend_tag(raw) is expected

async def test_audit_failure_rolls_back_content_change(editor, monkeypatch):
    from bot import trend_catalog_audit
    call, read = editor
    _, payload = await call()
    monkeypatch.setattr(trend_catalog_audit, 'append', AsyncMock(side_effect=RuntimeError('audit unavailable')))
    status, _ = await call(op='update', revision=payload['content']['revision'], title='Must rollback')
    assert status == 500
    assert (await read(42))['title'] == 'Old title'


@pytest.fixture
async def happywan_editor(editor):
    import json

    from bot import trend_preview_admin as api
    recipe = {"model": "happywan", "scenario": "reference", "prompt": "Run with @Image1 in {{place}}",
              "images": ["https://private.example/reference.png"], "_published_photo_options": True}
    async with api.db_backend.connect() as db:
        await db.execute("UPDATE user_prompts SET model=?, prompt_text=?, generation_settings=? WHERE id=42",
                         ("happywan", "Wan 3.0 curated recipe", '{"wan3_recipe_version":1}'))
        await db.execute("CREATE TABLE wan3_prime_trend_recipes (trend_id INTEGER PRIMARY KEY, recipe_json TEXT, "
                         "slots_json TEXT, publication_key TEXT, updated_at TEXT)")
        await db.execute("INSERT INTO wan3_prime_trend_recipes VALUES (42, ?, ?, 'same-key', NULL)",
                         (json.dumps(recipe), '[{"key":"Image1","binding":"upload"}]'))
        await db.commit()
    return editor


async def test_happywan_edit_changes_private_recipe_only(happywan_editor):
    import json

    from bot import trend_preview_admin as api
    from bot.trend_visibility import sanitize_prompt_for_public
    call, read = happywan_editor
    _, response = await call()
    content = response["content"]
    assert content["prompt_text"] == "Run with @Image1 in {{place}}"
    assert content["prompt_editable"] and content["prompt_max_length"] == 20000
    assert "private.example" not in str(response)
    change = "Walk with @Image1 in {{place}}"
    status, saved = await call(op="update", revision=content["revision"], title="Updated", prompt_text=change)
    assert status == 200 and saved["content"]["prompt_text"] == change
    assert saved["content"]["revision"] != content["revision"]
    assert (await call())[1]["content"]["prompt_text"] == change
    row = await read(42)
    assert row["prompt_text"] == "Wan 3.0 curated recipe"
    assert sanitize_prompt_for_public(row)["prompt_text"] == ""
    assert row["preview_url"] == "/uploads/preview.mp4" and row["uses_count"] == 9
    async with api.db_backend.connect() as db:
        recipe, slots, key = await (await db.execute(
            "SELECT recipe_json,slots_json,publication_key FROM wan3_prime_trend_recipes WHERE trend_id=42"
        )).fetchone()
        assert json.loads(recipe) == {"model": "happywan", "scenario": "reference", "prompt": change,
                                     "images": ["https://private.example/reference.png"], "_published_photo_options": True}
        assert json.loads(slots) == [{"key": "Image1", "binding": "upload"}] and key == "same-key"
        before, after = await (await db.execute("SELECT before_state,after_state FROM trend_catalog_audit")).fetchone()
        assert "Run with" not in before and "Walk with" not in after and "private.example" not in after
    assert (await call(op="update", revision=content["revision"], title="Old", prompt_text=change))[0] == 409


@pytest.mark.parametrize("text", ["No slot in {{place}}", "Run with @Image2 in {{place}}",
                                  "Run with @Image1 in {{where}}", "x" * 20001])
async def test_happywan_invalid_editor_input_keeps_original(happywan_editor, text):
    call, read = happywan_editor
    content = (await call())[1]["content"]
    assert (await call(op="update", revision=content["revision"], title="Must not change", prompt_text=text))[0] == 400
    assert (await read(42))["title"] == "Old title"


async def test_happywan_private_and_public_roll_back_together(happywan_editor, monkeypatch):
    from bot import trend_catalog_audit

    call, _ = happywan_editor
    content = (await call())[1]["content"]
    monkeypatch.setattr(trend_catalog_audit, "append", AsyncMock(side_effect=RuntimeError("test rollback")))
    assert (await call(op="update", revision=content["revision"], title="Must not change",
                       prompt_text="Walk with @Image1 in {{place}}"))[0] == 500
    assert (await call())[1]["content"] == content


async def test_admin_can_rename_existing_seedance_photo_slots(editor):
    import json

    from bot import trend_preview_admin as api
    from bot.trend_visibility import sanitize_prompt_for_public
    call, read = editor
    settings = {'kind': 'video', 'reference_count': 3, 'reference_labels': ['Лицо', 'Видео', 'Фото'],
                'reference_slots': [{'media_type': 'image', 'position': 1, 'label': 'Лицо'},
                                    {'media_type': 'video', 'position': 1, 'label': 'Видео'},
                                    {'media_type': 'image', 'position': 2, 'label': 'Фото'}]}
    async with api.db_backend.connect() as db:
        await db.execute('UPDATE user_prompts SET generation_settings=? WHERE id=42', (json.dumps(settings),))
        await db.commit()
    content = (await call())[1]['content']
    assert [s['key'] for s in content['photo_slots']] == ['image:1', 'image:2']
    status, _ = await call(op='update', revision=content['revision'], title='Old title',
                           photo_slot_labels={'image:1': 'Ваше лицо', 'image:2': 'Ваше лицо с макияжем'})
    assert status == 200
    saved = (await call())[1]['content']
    assert [slot['label'] for slot in saved['photo_slots']] == ['Ваше лицо', 'Ваше лицо с макияжем']
    public = sanitize_prompt_for_public(await read(42))['generation_settings']
    assert [s['label'] for s in public['reference_slots']] == ['Ваше лицо', 'Видео', 'Ваше лицо с макияжем']
    assert (await call(op='update', revision=content['revision'], title='Old title', photo_slot_labels={'image:1': 'Устаревшее'}))[0] == 409
    assert (await call(op='update', revision=saved['revision'], title='Old title', photo_slot_labels={'video:1': 'Не фото'}))[0] == 400


async def test_existing_wan_photo_caption_edit_does_not_change_recipe_or_fixed_inputs(happywan_editor):
    import json

    from bot import trend_preview_admin as api
    call, _ = happywan_editor
    slots = [{'key': 'image:0', 'kind': 'image', 'role': 'reference', 'field': 'reference_image_urls', 'index': 0, 'url': 'https://private.example/ref.png', 'binding': 'upload'},
             {'key': 'image:1', 'kind': 'image', 'role': 'reference', 'field': 'reference_image_urls', 'index': 1, 'url': 'https://private.example/fixed.png', 'binding': 'fixed'}]
    async with api.db_backend.connect() as db:
        await db.execute('UPDATE wan3_prime_trend_recipes SET slots_json=? WHERE trend_id=42', (json.dumps(slots),))
        await db.commit()
    content = (await call())[1]['content']
    assert content['photo_slots'] == [{'key': 'image:0', 'label': '', 'placeholder': 'Фото 1'}]
    assert 'private.example' not in str(content)
    assert (await call(op='update', revision=content['revision'], title='Old title', photo_slot_labels={'image:1': 'Fixed'}))[0] == 400
    status, saved = await call(op='update', revision=content['revision'], title='Old title', photo_slot_labels={'image:0': 'Ваше лицо'})
    assert status == 200 and saved['content']['revision'] != content['revision']
    assert (await call())[1]['content']['photo_slots'][0]['label'] == 'Ваше лицо'
    async with api.db_backend.connect() as db:
        slots_raw, key = await (await db.execute('SELECT slots_json, publication_key FROM wan3_prime_trend_recipes WHERE trend_id=42')).fetchone()
        assert key == 'same-key'
        assert json.loads(slots_raw) == [{**slots[0], 'label': 'Ваше лицо'}, slots[1]]
    assert (await call(op='update', revision=content['revision'], title='Old title', photo_slot_labels={'image:0': 'Old'}))[0] == 409


async def test_admin_can_switch_ordinary_image_model_and_preserve_photo_slots(editor, monkeypatch):
    import json

    from bot import miniapp
    from bot import trend_preview_admin as api
    call, read = editor
    models = (
        {"id": "banana_pro", "label": "Nano Banana Pro", "ratios": ["1:1"], "qualities": ["2K"], "max_references": 8},
        {"id": "banana_2", "label": "Nano Banana 2", "ratios": ["1:1"], "qualities": ["2K"], "max_references": 8},
        {"id": "one_photo", "label": "One photo", "ratios": ["1:1"], "qualities": ["2K"], "max_references": 1},
    )
    monkeypatch.setattr(miniapp, "available_image_models", lambda **_: models)
    settings = {"kind": "image", "model": "banana_pro", "ratio": "1:1", "quality": "2K",
                "count": 1, "reference_count": 2, "reference_labels": ["Лицо", "Одежда"]}
    async with api.db_backend.connect() as db:
        await db.execute("UPDATE user_prompts SET model=?, prompt_text=?, generation_settings=? WHERE id=42",
                         ("banana_pro", "Use two photos", json.dumps(settings)))
        await db.commit()
    content = (await call())[1]["content"]
    assert content["model"] == "banana_pro"
    assert [option["id"] for option in content["model_options"]] == ["banana_2"]
    assert (await call(op="update", revision=content["revision"], title="Old title", model="one_photo"))[0] == 400
    assert (await read(42))["model"] == "banana_pro"
    status, saved = await call(op="update", revision=content["revision"], title="Old title", model="banana_2")
    assert status == 200 and saved["content"]["model"] == "banana_2"
    row = await read(42)
    assert row["model"] == "banana_2" and row["generation_settings"] == {**settings, "model": "banana_2", "model_edit_version": 1}
    assert row["preview_url"] == "/uploads/preview.mp4" and row["uses_count"] == 9
    assert (await call(op="update", revision=content["revision"], title="Old title", model="banana_pro"))[0] == 409


async def test_admin_can_switch_wan_pair_without_exposing_or_losing_private_recipe(happywan_editor, monkeypatch):
    import json

    from bot import trend_model_edit
    from bot import trend_preview_admin as api
    call, read = happywan_editor
    recipe = {"model": "wan_3", "scenario": "reference", "prompt": "Run with @Image1",
              "aspect_ratio": "9:16", "duration": 8, "resolution": "720P",
              "reference_image_urls": ["https://private.example/reference.png"]}
    monkeypatch.setattr(trend_model_edit, "_catalog", lambda _: [
        {"id": "wan_3", "label": "Wan 3.0"}, {"id": "wan_3_prime", "label": "Wan 3.0 Prime"},
        {"id": "happywan", "label": "HappyWan"},
    ])
    async with api.db_backend.connect() as db:
        await db.execute("UPDATE user_prompts SET model=?, generation_settings=? WHERE id=42",
                         ("wan_3", '{"kind":"video","model":"wan_3","wan3_recipe_version":1}'))
        await db.execute("UPDATE wan3_prime_trend_recipes SET recipe_json=? WHERE trend_id=42", (json.dumps(recipe),))
        await db.commit()
    content = (await call())[1]["content"]
    assert content["prompt_text"] == "" and not content["prompt_editable"]
    assert [option["id"] for option in content["model_options"]] == ["wan_3_prime"]
    assert "private.example" not in str(content)
    status, saved = await call(op="update", revision=content["revision"], title="Old title", model="wan_3_prime")
    assert status == 200 and saved["content"]["model"] == "wan_3_prime"
    assert (await read(42))["generation_settings"]["model"] == "wan_3_prime"
    async with api.db_backend.connect() as db:
        row = await (await db.execute("SELECT recipe_json,slots_json,publication_key FROM wan3_prime_trend_recipes")).fetchone()
        assert json.loads(row[0]) == {**recipe, "model": "wan_3_prime"}
        assert json.loads(row[1]) == [{"key": "Image1", "binding": "upload"}]
        assert row[2] == "same-key"


async def test_switch_happywan_to_wan_validates_pinned_media_atomically(happywan_editor, monkeypatch, tmp_path):
    import json

    from bot import trend_model_edit
    from bot import trend_preview_admin as api
    from bot.services import wan3_prime_probe_cache, wan3_prime_storage
    from bot.services.wan3_prime_media import MediaInfo
    from bot.services.wan3_prime_repeat import source_slots

    call, read = happywan_editor
    source = "https://private.example/reference.png"
    recipe = {"model": "happywan", "scenario": "reference", "prompt": "Run with @Image1",
              "aspect_ratio": "9:16", "duration": 8, "resolution": "720P", "audio": True, "nsfw_checker": True,
              "reference_image_urls": [source], "output_format": "mp4", "return_last_frame": False}
    monkeypatch.setattr(trend_model_edit, "_catalog", lambda _: [
        {"id": "happywan", "label": "HappyWan"},
        {"id": "wan_3", "label": "Wan 3.0", "ratios": ["9:16"], "max_image_references": 10,
         "max_video_references": 5, "max_audio_references": 5},
    ])
    monkeypatch.setattr(wan3_prime_storage, "UPLOAD_ROOT", tmp_path)
    local_file = tmp_path / "synthetic.png"
    local_file.write_bytes(b"synthetic test")
    media = MediaInfo(kind="image", extension=".png", size_bytes=14, width=512, height=512,
                      url=source, path=str(local_file), sha256="synthetic")
    probe = AsyncMock(side_effect=ValueError("test invalid metadata"))
    monkeypatch.setattr(wan3_prime_probe_cache, "verified_metadata", probe)
    async with api.db_backend.connect() as db:
        await db.execute("ALTER TABLE wan3_prime_trend_recipes ADD COLUMN owner_id INTEGER DEFAULT 7")
        await db.execute("ALTER TABLE wan3_prime_trend_recipes ADD COLUMN owner_telegram_id INTEGER DEFAULT 123")
        slots = [{**slot, "binding": "fixed"} for slot in source_slots(recipe)]
        await db.execute("UPDATE wan3_prime_trend_recipes SET recipe_json=?, slots_json=? WHERE trend_id=42", (json.dumps(recipe), json.dumps(slots)))
        await db.execute("CREATE TABLE wan3_prime_media (public_url TEXT, user_id INTEGER, telegram_id INTEGER, kind TEXT, local_path TEXT)")
        await db.execute("INSERT INTO wan3_prime_media VALUES (?,7,123,'image',?)", (source, str(local_file)))
        await db.commit()
    content = (await call())[1]["content"]
    assert [option["id"] for option in content["model_options"]] == ["wan_3"]
    assert (await call(op="update", revision=content["revision"], title="Old title", model="wan_3"))[0] == 400
    assert (await read(42))["model"] == "happywan"
    probe.side_effect = None
    probe.return_value = media
    status, saved = await call(op="update", revision=content["revision"], title="Old title", model="wan_3")
    assert status == 200 and saved["content"]["model"] == "wan_3"
    assert (await read(42))["generation_settings"]["model"] == "wan_3"
    async with api.db_backend.connect() as db:
        result = await (await db.execute("SELECT recipe_json, slots_json FROM wan3_prime_trend_recipes")).fetchone()
        stored = json.loads(result[0])
        assert stored["reference_image_urls"] == [source] and stored["model"] == "wan_3"
        assert json.loads(result[1]) == slots


@pytest.mark.parametrize("failure,expected", [(None, 200), ("fixed_missing", 400), ("shared_fixed", 400), ("wrong_owner", 400), ("bad_metadata", 400)])
async def test_switch_expired_replaceable_images_with_fixed_video(happywan_editor, monkeypatch, tmp_path, failure, expected):
    import hashlib
    import json
    from dataclasses import asdict

    from bot import trend_model_edit
    from bot import trend_preview_admin as api
    from bot.services import wan3_prime_storage
    from bot.services.wan3_prime_media import MediaInfo
    from bot.services.wan3_prime_repeat import source_slots

    call, read = happywan_editor
    images = ["https://private.example/expired1.jpg", "https://private.example/expired2.jpg"]
    if failure == "shared_fixed":
        images[1] = images[0]
    video = "https://private.example/fixed.mp4"
    recipe = {"model": "happywan", "scenario": "reference", "prompt": "Run with @Image1 and @Image2 and @Video1",
              "aspect_ratio": "9:16", "duration": 10, "resolution": "720P", "audio": True, "nsfw_checker": True,
              "reference_image_urls": images, "reference_video_urls": [video], "output_format": "mp4",
              "return_last_frame": False, "_manual_photo_options": [{"key": "photo", "image_choices": [{"image_url": "unchanged"}]}]}
    slots = [{**slot, "binding": "upload" if slot["kind"] == "image" else "fixed"} for slot in source_slots(recipe)]
    if failure == "shared_fixed":
        slots[1]["binding"] = "fixed"
    monkeypatch.setattr(trend_model_edit, "_catalog", lambda _: [
        {"id": "happywan", "label": "HappyWan"},
        {"id": "wan_3", "label": "Wan 3.0", "ratios": ["9:16"], "max_image_references": 10,
         "max_video_references": 5, "max_audio_references": 5},
    ])
    monkeypatch.setattr(wan3_prime_storage, "UPLOAD_ROOT", tmp_path)
    data = b"synthetic"
    digest = hashlib.sha256(data).hexdigest()
    fixed = tmp_path / "fixed.mp4"
    if failure != "fixed_missing":
        fixed.write_bytes(data)
    async with api.db_backend.connect() as db:
        await db.execute("ALTER TABLE wan3_prime_trend_recipes ADD COLUMN owner_id INTEGER DEFAULT 7")
        await db.execute("ALTER TABLE wan3_prime_trend_recipes ADD COLUMN owner_telegram_id INTEGER DEFAULT 123")
        await db.execute("UPDATE wan3_prime_trend_recipes SET recipe_json=?, slots_json=? WHERE trend_id=42",
                         (json.dumps(recipe), json.dumps(slots)))
        await db.execute("CREATE TABLE wan3_prime_media (public_url TEXT, user_id INTEGER, telegram_id INTEGER, "
                         "kind TEXT, local_path TEXT, sha256 TEXT, media_info TEXT)")
        for url in dict.fromkeys([*images, video]):
            kind = "video" if url == video else "image"
            local = tmp_path / url.rsplit("/", 1)[-1]
            info = MediaInfo(kind=kind, extension=local.suffix, size_bytes=len(data), width=720, height=1280,
                             duration_seconds=9.967 if kind == "video" else None, sha256=digest)
            metadata = "invalid" if failure == "bad_metadata" and kind == "image" else json.dumps(asdict(info))
            owner = 8 if failure == "wrong_owner" and kind == "image" else 7
            await db.execute("INSERT INTO wan3_prime_media VALUES (?,?,123,?,?,?,?)",
                             (url, owner, kind, str(local), digest, metadata))
        await db.commit()
    content = (await call())[1]["content"]
    status, saved = await call(op="update", revision=content["revision"], title="Old title", model="wan_3")
    assert status == expected, saved
    assert (await read(42))["model"] == ("wan_3" if expected == 200 else "happywan")
    async with api.db_backend.connect() as db:
        row = await (await db.execute("SELECT recipe_json,slots_json,publication_key FROM wan3_prime_trend_recipes")).fetchone()
        stored = json.loads(row[0])
        assert stored["reference_image_urls"] == images and stored["reference_video_urls"] == [video]
        assert stored["_manual_photo_options"] == recipe["_manual_photo_options"]
        assert json.loads(row[1]) == slots and row[2] == "same-key"

def test_seedance_switch_accounts_for_fixed_and_replaceable_refs(monkeypatch):
    from bot import trend_model_edit
    from bot.seedance_trend_recipe import REFERENCE_CONTRACT

    monkeypatch.setattr(trend_model_edit, "_catalog", lambda _: [
        {"id": "seedance_2_5", "label": "Seedance 2.5", "durations": [5], "ratios": ["1:1"]},
        {"id": "seedance_2", "label": "Seedance 2", "durations": [5], "ratios": ["1:1"]},
    ])
    settings = {"kind": "video", "model": "seedance_2_5", "ratio": "1:1", "duration": 5,
                "reference_contract": REFERENCE_CONTRACT, "reference_slots": [{"media_type": "image", "position": 1}],
                "fixed_image_reference_count": 99}
    prompt = {"model": "seedance_2_5", "generation_settings": settings}
    assert trend_model_edit.model_choices(prompt, None)[1] == {}
    settings["fixed_image_reference_count"] = 1
    updated, _, _ = trend_model_edit.model_choices(prompt, None)[1]["seedance_2"]
    assert updated["fixed_image_reference_count"] == 1 and updated["reference_slots"] == settings["reference_slots"]
