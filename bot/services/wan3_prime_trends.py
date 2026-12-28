"""Curated Wan trends in the existing catalog, with private recipes kept server-side.

The public user_prompts row contains presentation data, never an author's hidden
prompt/reference URLs. Execution uses the same quote, ownership, ledger and
provider lifecycle as the ordinary Wan composer.
"""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any

from bot import database
from bot import db as db_backend
from bot.services.wan3_prime_media import Wan3PrimeValidationError
from bot.services.wan3_prime_schema import execute_wan_ddl
from bot.trend_photo_slot_captions import apply_wan_captions


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


async def _prepare_published_media(trend_id: int, preview_url: str) -> None:
    # WAN commits approval and its private recipe atomically, bypassing the
    # generic approve_prompt hook. Prepare the same media only AFTER commit.
    from bot.services.trend_catalog_live_video import schedule_published_live_preview
    from bot.services.trend_catalog_publish_thumbnail import (
        ensure_published_trend_poster,
    )

    # Use only the presentation fields just committed by these publishers.
    # Media preparation must not depend on unrelated moderation DTO columns.
    prompt = {
        'id': trend_id, 'preview_url': preview_url, 'category': 'video',
        'status': 'approved', 'is_public': True, 'tags': ['trend', 'trend-video'],
    }
    await ensure_published_trend_poster(prompt)
    schedule_published_live_preview(prompt)


async def init_trend_schema() -> None:
    async with db_backend.connect(database.DATABASE_PATH) as db:
        await execute_wan_ddl(db, '''CREATE TABLE IF NOT EXISTS wan3_prime_trend_recipes (
            trend_id BIGINT PRIMARY KEY, source_task_id TEXT NOT NULL,
            owner_id BIGINT NOT NULL, owner_telegram_id BIGINT NOT NULL,
            recipe_json TEXT NOT NULL, slots_json TEXT NOT NULL,
            publication_key TEXT UNIQUE NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )''')
        await execute_wan_ddl(db, """CREATE TABLE IF NOT EXISTS happywan_trend_choice_uploads (
            asset_path TEXT PRIMARY KEY, trend_id BIGINT NOT NULL
                REFERENCES wan3_prime_trend_recipes(trend_id) ON DELETE CASCADE
        )""")
        await execute_wan_ddl(db, """CREATE TABLE IF NOT EXISTS generic_trend_choice_uploads (
            asset_path TEXT PRIMARY KEY, trend_id BIGINT NOT NULL
                REFERENCES user_prompts(id) ON DELETE CASCADE
        )""")
        # Existing success-counter contract joins this durable relation to the
        # final generation state, rather than counting callbacks or attempts.
        await execute_wan_ddl(db, '''CREATE TABLE IF NOT EXISTS trend_generation_runs (
            task_id TEXT PRIMARY KEY, trend_id BIGINT NOT NULL,
            user_id BIGINT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )''')
        await db.commit()


async def publication_recipe(actor, task_id: str) -> dict[str, Any]:
    from bot.services.wan3_prime_repeat import source_recipe, source_slots

    if not actor.is_admin:
        raise Wan3PrimeValidationError('Administrator access required', status=403)
    source = await database.get_generation_task_payload(task_id, user_id=actor.user_id)
    if not source or source.get('status') != 'completed' or not source.get('result_url'):
        raise Wan3PrimeValidationError('Completed own Wan result required', status=404)
    if database.generation_has_private_recipe(source):
        raise Wan3PrimeValidationError('A derived private recipe cannot be republished', status=403)
    recipe = source_recipe(source)
    return {'source': source, 'recipe': recipe, 'slots': source_slots(recipe)}


async def publish_trend(actor, *, task_id: str, title: str, description: str, replacement_keys: list[str], reference_labels: dict | None = None) -> dict[str, Any]:
    from bot.services.wan3_prime_storage_policy import lock_storage

    original = await publication_recipe(actor, task_id)
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 60:
        raise Wan3PrimeValidationError('Trend title must contain 1-60 characters')
    if not isinstance(description, str) or len(description) > 200:
        raise Wan3PrimeValidationError('Trend description must contain at most 200 characters')
    if (not isinstance(replacement_keys, list) or any(not isinstance(key, str) for key in replacement_keys)
            or len(set(replacement_keys)) != len(replacement_keys)):
        raise Wan3PrimeValidationError('Choose distinct replaceable slots')
    keys = set(replacement_keys)
    if not keys <= {slot['key'] for slot in original['slots']}:
        raise Wan3PrimeValidationError('Unknown recipe slot')
    slots = [{**slot, 'binding': 'upload' if slot['key'] in keys else 'fixed'} for slot in original['slots']]
    try:
        slots = apply_wan_captions(slots, reference_labels)
    except ValueError as exc:
        raise Wan3PrimeValidationError(str(exc)) from exc
    recipe = original['recipe']
    revision = {'owner': actor.user_id, 'source': task_id, 'recipe': recipe, 'slots': slots,
                'title': title.strip(), 'description': description.strip()}
    publication_key = hashlib.sha256(_json(revision).encode()).hexdigest()
    await init_trend_schema()
    async with db_backend.connect(database.DATABASE_PATH) as db:
        db.row_factory = db_backend.Row
        await lock_storage(db)
        # The immutable generation recipe and its ownership must still agree
        # when publishing. No user-provided prompt/media enters the private row.
        current = await (await db.execute('SELECT * FROM generation_tasks WHERE task_id = ? AND user_id = ?' +
                                          (' FOR SHARE' if db_backend.is_postgres() else ''), (task_id, actor.user_id))).fetchone()
        from bot.services.wan3_prime_repeat import source_recipe
        if not current or current['status'] != 'completed' or source_recipe(dict(current)) != recipe:
            raise Wan3PrimeValidationError('Source generation changed; open it again', status=409)
        candidate = {'recipe': recipe, 'slots': slots, 'owner_id': actor.user_id, 'hash': publication_key,
                     'published_photo_options': True}
        fields = await _trend_photo_options(db, {'source_task_id': task_id}, candidate, lock=True)
        _apply_trend_photo_options(candidate, fields)
        stored_recipe = recipe
        if fields:
            stored_recipe = {**recipe, '_published_photo_options': True}
            publication_key = hashlib.sha256(_json({**revision, 'photo_options': True}).encode()).hexdigest()
        existing = await (await db.execute('SELECT trend_id FROM wan3_prime_trend_recipes WHERE publication_key = ?', (publication_key,))).fetchone()
        if existing:
            return {'ok': True, 'trend_id': int(existing['trend_id']), 'replayed': True}
        settings = {
            'kind': 'video', 'model': recipe['model'], 'scenario': recipe['scenario'],
            'ratio': recipe.get('aspect_ratio', 'adaptive'), 'duration': recipe.get('duration', 5),
            'resolution': recipe.get('resolution', '1080P'), 'wan3_recipe_version': 1,
            'user_reference_count': len(keys),
            'reference_slots': [
                {'media_type': slot['kind'], 'position': slot['index'] + 1,
                 'label': slot['key'], 'role': 'user_upload' if slot['binding'] == 'upload' else 'fixed_hidden'}
                for slot in slots],
        }
        inserted = await db.execute('''INSERT INTO user_prompts
            (author_id, title, description, category, prompt_text, preview_url,
             model, tags, generation_settings, is_public, status, source_generation_id)
            VALUES (?, ?, ?, 'video', 'Wan 3.0 curated recipe', ?, ?, ?, ?, 1, 'approved', ?)
        ''', (actor.user_id, title.strip(), description.strip(), original['source']['result_url'], recipe['model'],
              _json(['trend', 'trend-video', 'wan3-prime' if recipe['model'] == 'wan_3_prime' else 'wan3']), _json(settings), original['source']['id']))
        trend_id = int(inserted.lastrowid)
        await db.execute('''INSERT INTO wan3_prime_trend_recipes
            (trend_id, source_task_id, owner_id, owner_telegram_id, recipe_json, slots_json, publication_key)
            VALUES (?, ?, ?, ?, ?, ?, ?)''',
            (trend_id, task_id, actor.user_id, actor.telegram_id, _json(stored_recipe), _json(slots), publication_key))
        await db.commit()
    await _prepare_published_media(trend_id, original['source']['result_url'])
    return {'ok': True, 'trend_id': trend_id, 'replayed': False}


def _plan(row) -> dict[str, Any]:
    recipe = json.loads(row['recipe_json'])
    slots = json.loads(row['slots_json'])
    photo_options = recipe.pop('_published_photo_options', False) is True
    manual_photo_options = recipe.pop('_manual_photo_options', [])
    revision = {'id': row['trend_id'], 'owner': row['owner_id'], 'recipe': recipe, 'slots': slots,
                'status': row['status'], 'is_public': bool(row['is_public'])}
    if photo_options:
        revision['photo_options'] = True
    return {'source_id': 0, 'published_photo_options': photo_options, 'trend_id': int(row['trend_id']), 'owner_id': int(row['owner_id']),
            'owner_telegram_id': int(row['owner_telegram_id']), 'recipe': deepcopy(recipe), 'slots': slots,
            'manual_photo_options': manual_photo_options,
            'hash': hashlib.sha256(_json(revision).encode()).hexdigest()}


async def _trend_photo_options(db, row, plan, *, lock: bool = False):
    """Use only alternatives explicitly published on the same owned result."""
    if plan.get('manual_photo_options'):
        return plan['manual_photo_options']
    if (not plan.get('published_photo_options') or not row['source_task_id']
            or plan['recipe']['model'] not in {'happywan', 'happywan_prime'}):
        return []
    from bot.repeat_personalization import _decode_fields

    source = await (await db.execute(
        'SELECT id, is_public_feed, is_profile_visible FROM generation_tasks '
        "WHERE task_id = ? AND user_id = ? AND status = 'completed'"
        + (' FOR SHARE' if lock and db_backend.is_postgres() else ''),
        (row['source_task_id'], plan['owner_id']),
    )).fetchone()
    if not source or not (source['is_public_feed'] or source['is_profile_visible']):
        return []
    saved = await (await db.execute(
        'SELECT fields_json FROM generation_repeat_personalization WHERE generation_id = ?'
        + (' FOR SHARE' if lock and db_backend.is_postgres() else ''),
        (source['id'],),
    )).fetchone()
    if not saved:
        return []
    from bot.services.happywan_repeat_choices import choice_identity

    fields = [field for field in _decode_fields(saved['fields_json']) if field.get('image_choices')]
    for field in fields:
        for option in field['image_choices']:
            identity = choice_identity(option['image_url'])
            if not identity or identity[0] != source['id']:
                raise Wan3PrimeValidationError('Варианты публикации изменились. Откройте её заново', status=409)
    return fields


def _apply_trend_photo_options(plan, fields):
    if not fields:
        return plan
    from bot.repeat_personalization import assign_catalog_image_slots

    # Catalogued photos must take the same replaceable slots, never an author's
    # fixed input and never a new, appended provider image.
    try:
        slots = assign_catalog_image_slots(plan['slots'], fields)
    except ValueError as exc:
        raise Wan3PrimeValidationError(str(exc), status=409) from exc
    if sum(slot['binding'] == 'choice' for slot in slots) != sum(bool(field.get('image_choices')) for field in fields):
        raise Wan3PrimeValidationError('Отметьте фото с вариантами как заменяемые в тренде', status=409)
    digest = hashlib.sha256(_json(fields).encode()).hexdigest()
    captions = {slot['choice_key']: slot['label'] for slot in slots if slot.get('choice_key') and slot.get('label')}
    return {**plan, 'slots': slots, 'source_hash': plan['hash'], 'personalization_hash': digest,
            'hash': hashlib.sha256(f"{plan['hash']}:{digest}".encode()).hexdigest(),
            'personalization_fields': [
                {**field, 'allow_custom_image': True, 'label': captions.get(field['key'], field['label'])} if field.get('image_choices') else field
                for field in fields
            ]}


async def get_trend_plan(actor, trend_id: int) -> dict[str, Any]:
    if isinstance(trend_id, bool) or not isinstance(trend_id, int) or trend_id <= 0:
        raise Wan3PrimeValidationError('Invalid trend', status=400)
    async with db_backend.connect(database.DATABASE_PATH) as db:
        db.row_factory = db_backend.Row
        row = await (await db.execute('''SELECT recipe.*, prompt.status, prompt.is_public
            FROM wan3_prime_trend_recipes recipe JOIN user_prompts prompt ON prompt.id = recipe.trend_id
            WHERE recipe.trend_id = ? AND prompt.status = 'approved' AND prompt.is_public = 1
              AND prompt.model IN ('wan_3_prime', 'wan_3', 'happywan', 'happywan_prime')''', (trend_id,))).fetchone()
        if not row:
            raise Wan3PrimeValidationError('Тренд недоступен для повтора. Попросите автора опубликовать его заново.', status=404)
        plan = _plan(row)
        from bot.services.wan3_prime_repeat import ensure_repeat_model_available

        ensure_repeat_model_available(actor, plan['recipe']['model'])
        fields = await _trend_photo_options(db, row, plan)
    if fields:
        from bot.services.happywan_repeat_choices import (
            all_choices_still_published,
            choice_identity,
        )

        identities = {choice_identity(option['image_url']) for field in fields for option in field.get('image_choices') or ()}
        if not await all_choices_still_published(identities):
            raise Wan3PrimeValidationError('Варианты публикации изменились. Откройте её заново', status=409)
    return _apply_trend_photo_options(plan, fields)


async def verify_trend_in_transaction(db, context: dict[str, Any]) -> None:
    row = await (await db.execute('''SELECT recipe.*, prompt.status, prompt.is_public
        FROM wan3_prime_trend_recipes recipe JOIN user_prompts prompt ON prompt.id = recipe.trend_id
        WHERE recipe.trend_id = ? AND prompt.status = 'approved' AND prompt.is_public = 1
        ''' + (' FOR SHARE OF recipe, prompt' if db_backend.is_postgres() else ''), (context['trend_id'],))).fetchone()
    if not row:
        raise Wan3PrimeValidationError('Trend permission changed; open it again', status=409)
    plan = _plan(row)
    fields = await _trend_photo_options(db, row, plan, lock=True)
    updated = _apply_trend_photo_options(plan, fields)
    if (plan['hash'] != context['source_hash']
            or updated.get('personalization_hash') != context.get('personalization_hash')):
        raise Wan3PrimeValidationError('Параметры тренда изменились. Откройте повтор заново',
                                       status=409, code='repeat_plan_changed')


async def publish_manual_trend(actor, *, model: str, prompt: str, settings: dict,
                               title: str, description: str, preview_url: str) -> dict[str, Any]:
    """Publish one complete owned recipe atomically; never fabricate a source task."""
    from pathlib import Path

    from bot.services.wan3_manual_publication import manual_publication_input
    from bot.services.wan3_models import wan3_service_for_model
    from bot.services.wan3_prime_media import assert_public_url, validate_wan3_recipe
    from bot.services.wan3_prime_probe_cache import verified_metadata
    from bot.services.wan3_prime_repeat import source_slots
    from bot.services.wan3_prime_storage import (
        UPLOAD_ROOT,
        _sha256_file,
        wan3_prime_storage,
    )
    from bot.services.wan3_prime_storage_policy import lock_storage

    if not actor.is_admin:
        raise Wan3PrimeValidationError('Публикация трендов доступна администратору.', status=403)
    raw, replacement_keys = manual_publication_input(model, prompt, settings)
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 60:
        raise Wan3PrimeValidationError('Название должно содержать от 1 до 60 символов.')
    if not isinstance(description, str) or len(description) > 200:
        raise Wan3PrimeValidationError('Описание должно содержать не более 200 символов.')
    if not isinstance(preview_url, str) or not preview_url.strip():
        raise Wan3PrimeValidationError('Загрузите превью тренда.')
    await assert_public_url(preview_url)
    preview_type = settings.get('preview_type', 'video')
    if preview_type not in {'image', 'video'}:
        raise Wan3PrimeValidationError('Неверный тип превью.')
    await wan3_prime_storage.init_schema()
    await init_trend_schema()
    async with db_backend.connect(database.DATABASE_PATH) as db:
        db.row_factory = db_backend.Row
        await lock_storage(db)

        class OwnedPublicationProbe:
            async def probe_url(self, url, *, kind):
                row = await (await db.execute('SELECT * FROM wan3_prime_media WHERE public_url = ?', (url,))).fetchone()
                if not row or int(row['user_id']) != actor.user_id or int(row['telegram_id']) != actor.telegram_id:
                    raise Wan3PrimeValidationError('Загрузите собственные референсы в редакторе Wan.', status=403)
                if row['kind'] != kind:
                    raise Wan3PrimeValidationError('Тип файла не соответствует месту в рецепте.')
                local = Path(row['local_path']).resolve()
                if UPLOAD_ROOT.resolve() not in local.parents or not local.is_file():
                    raise Wan3PrimeValidationError('Референс недоступен. Загрузите его заново.', status=409)
                return await verified_metadata(row, local, _sha256_file)

        # The same lock is used by upload persistence and retention. Validation,
        # row insertion and durable recipe pinning cannot race file cleanup.
        if model in {'happywan', 'happywan_prime'}:
            from bot.services.happywan_preview import validate_preview_recipe
            from bot.services.preset_manager import preset_manager

            try:
                validated = await validate_preview_recipe(raw, probe=OwnedPublicationProbe(), price_config=preset_manager.get_price_config())
            except ValueError as exc:
                raise Wan3PrimeValidationError(str(exc)) from exc
        else:
            validated = await validate_wan3_recipe(raw, OwnedPublicationProbe())
            await wan3_service_for_model(model).prepare_request(**validated.raw_provider_args())
        recipe = {'model': model, **validated.raw_provider_args()}
        raw_photo_options = settings.get('happywan_repeat_fields')
        if raw_photo_options is not None and recipe['scenario'] not in {'reference', 'edit'}:
            raise Wan3PrimeValidationError('Варианты фото доступны в режиме референсов или редактирования.')
        # The manual input contract has already validated scalar field shape.
        raw_scalar_fields = settings.get('user_fields') or []
        if raw_photo_options is not None and (
            not isinstance(raw_photo_options, list) or not raw_photo_options
            or any(not isinstance(field, dict) or not field.get('image_choices') for field in raw_photo_options)
        ):
            raise Wan3PrimeValidationError('Выберите заменяемое фото и добавьте варианты.')
        raw_fields = [*(raw_photo_options or []), *raw_scalar_fields]
        keys = set(replacement_keys)
        slots = [{**slot, 'binding': 'upload' if slot['key'] in keys else 'fixed'} for slot in source_slots(recipe)]
        try:
            slots = apply_wan_captions(slots, settings.get('wan3_reference_labels'))
        except ValueError as exc:
            raise Wan3PrimeValidationError(str(exc)) from exc
        revision = {'manual_version': 1, 'owner': actor.user_id, 'recipe': recipe, 'slots': slots,
                    'title': title.strip(), 'description': description.strip(), 'preview_url': preview_url,
                    'preview_type': preview_type}
        if raw_fields:
            from bot.services.happywan_repeat_choices import manual_trend_fields

            fields = manual_trend_fields(raw_fields, prompt=prompt, trend_id=1)
            _apply_trend_photo_options({'slots': slots, 'hash': 'draft'}, fields)
            # Use canonical validated fields so a replay keeps the same key.
            revision['photo_options'] = fields
        publication_key = hashlib.sha256(_json(revision).encode()).hexdigest()
        existing = await (await db.execute('SELECT trend_id FROM wan3_prime_trend_recipes WHERE publication_key = ?',
                                           (publication_key,))).fetchone()
        if existing:
            # A repeated submit must never reactivate an intentionally hidden trend.
            return {'ok': True, 'trend_id': int(existing['trend_id']), 'replayed': True}
        public_settings = {
            'kind': 'video', 'model': model, 'scenario': recipe['scenario'],
            'ratio': recipe['aspect_ratio'], 'duration': recipe['duration'], 'resolution': recipe['resolution'],
            'preview_type': preview_type, 'wan3_recipe_version': 1, 'user_reference_count': len(keys),
            'reference_slots': [{'media_type': slot['kind'], 'position': slot['index'] + 1,
                                'label': slot['key'], 'role': 'user_upload' if slot['binding'] == 'upload' else 'fixed_hidden'}
                               for slot in slots],
        }
        inserted = await db.execute('''INSERT INTO user_prompts
            (author_id, title, description, category, prompt_text, preview_url, model, tags,
             generation_settings, is_public, status, source_generation_id)
            VALUES (?, ?, ?, 'video', 'Wan 3.0 curated recipe', ?, ?, ?, ?, 1, 'approved', NULL)''',
            (actor.user_id, title.strip(), description.strip(), preview_url, model,
             _json(['trend', 'trend-video', 'wan3-prime' if model == 'wan_3_prime' else 'wan3']), _json(public_settings)))
        trend_id = int(inserted.lastrowid)
        await db.execute('''INSERT INTO wan3_prime_trend_recipes
            (trend_id, source_task_id, owner_id, owner_telegram_id, recipe_json, slots_json, publication_key)
            VALUES (?, '', ?, ?, ?, ?, ?)''',
            (trend_id, actor.user_id, actor.telegram_id, _json(recipe), _json(slots), publication_key))
        if raw_fields:
            from bot.services.happywan_repeat_choices import attach_trend_choices

            fields = manual_trend_fields(raw_fields, prompt=prompt, trend_id=trend_id)
            await attach_trend_choices(db, trend_id=trend_id, owner_telegram_id=actor.telegram_id, fields=fields)
            await db.execute("UPDATE wan3_prime_trend_recipes SET recipe_json = ? WHERE trend_id = ?",
                             (_json({**recipe, '_manual_photo_options': fields}), trend_id))
        await db.commit()
    await _prepare_published_media(trend_id, preview_url)
    return {'ok': True, 'trend_id': trend_id, 'replayed': False}
