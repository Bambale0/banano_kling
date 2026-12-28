"""Full application/SQLite publication tests; executed by maintained CI only."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from bot import database
from bot.services.wan3_prime_lifecycle import Wan3PrimeActor
from bot.services.wan3_prime_media import Wan3PrimeValidationError
from bot.services.wan3_prime_repeat import compile_repeat, public_plan
from bot.services.wan3_prime_storage import wan3_prime_probe, wan3_prime_storage
from bot.services.wan3_prime_trends import get_trend_plan, publish_manual_trend


async def setup_publication(monkeypatch, tmp_path, model='wan_3'):
    from bot.config import config
    from bot.handlers import trend_success_compat

    monkeypatch.setattr(trend_success_compat, 'DATABASE_PATH', database.DATABASE_PATH)
    monkeypatch.setattr(trend_success_compat, '_SCHEMA_READY', False)
    monkeypatch.setattr(trend_success_compat, '_SCHEMA_LOCK', None)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(type(config), 'static_base_url', property(lambda _self: 'https://owned.test'))
    user = await database.get_or_create_user(717171)
    actor = Wan3PrimeActor(user.id, user.telegram_id, is_admin=True)
    urls = []
    for index in range(2):
        path = tmp_path / f'input-{index}.png'
        Image.new('RGB', (320, 240), (index * 50, 30, 40)).save(path)
        media = await wan3_prime_storage.save_owned_file(actor, kind='image', filename=path.name, path=path)
        urls.append(media['url'])
    recipe = {'model': model, 'prompt': 'PRIVATE Image1 beside Image2', 'scenario': 'reference', 'resolution': '720P',
                  'aspect_ratio': '9:16', 'duration': 5, 'audio': True, 'nsfw_checker': False, 'reference_image_urls': urls}
    if model in {'happywan', 'happywan_prime'}:
        recipe.update(output_format='mp4', return_last_frame=False, nsfw_checker=True)
    settings = {'model': model, 'preview_type': 'video', 'wan3_recipe': recipe, 'wan3_replacement_keys': ['image:0']}
    kwargs = {'model': model, 'prompt': recipe['prompt'], 'settings': settings, 'title': 'Synthetic trend', 'description': '',
                  'preview_url': 'https://owned.test/preview.mp4'}
    return actor, kwargs


@pytest.mark.asyncio
@pytest.mark.parametrize('model', ['wan_3', 'wan_3_prime'])
async def test_manual_publish_plan_and_replacement_keep_private_recipe(monkeypatch, tmp_path, model):
    actor, kwargs = await setup_publication(monkeypatch, tmp_path, model)
    created = await publish_manual_trend(actor, **kwargs)
    again = await publish_manual_trend(actor, **kwargs)
    assert again['trend_id'] == created['trend_id'] and again['replayed']
    prompt = await database.get_prompt_by_id(created['trend_id'])
    assert prompt['model'] == model
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        original = await (await db.execute('SELECT source_generation_id FROM user_prompts WHERE id = ?', (created['trend_id'],))).fetchone()
    assert original[0] is None
    assert 'PRIVATE' not in str(prompt) and 'input-' not in str(prompt)
    plan = await get_trend_plan(actor, created['trend_id'])
    public = public_plan(plan)
    assert [slot['binding'] for slot in public['slots']] == ['upload', 'fixed']
    assert 'PRIVATE' not in str(public) and 'owned.test' not in str(public)
    viewer = SimpleNamespace(user_id=actor.user_id + 100, telegram_id=818181)
    request = {**public['recipe'], 'trend_id': created['trend_id'], 'repeat_plan_hash': public['repeat_plan_hash'],
               'repeat_replacements': {'image:0': 'https://viewer.test/own.png'}}
    compiled, _, _, _ = await compile_repeat(viewer, request, wan3_prime_probe)
    assert compiled['reference_image_urls'] == ['https://viewer.test/own.png', kwargs['settings']['wan3_recipe']['reference_image_urls'][1]]
    assert compiled['prompt'] == kwargs['prompt']
    # Stored recipe pins inputs through ordinary cleanup, including temporary
    # author inputs which will be replaced by the viewer later.
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        await db.execute("UPDATE wan3_prime_media SET created_at = '2000-01-01'")
        await db.commit()
    from bot.services.wan3_prime_retention import cleanup_expired
    assert (await cleanup_expired())['removed_media'] == 0
    await database.deactivate_prompt(created['trend_id'], author_id=actor.user_id)
    assert (await publish_manual_trend(actor, **kwargs))['replayed']
    with pytest.raises(Wan3PrimeValidationError):
        await get_trend_plan(actor, created['trend_id'])


@pytest.mark.asyncio
async def test_foreign_media_and_nonadmin_rejected_before_publication(monkeypatch, tmp_path):
    actor, kwargs = await setup_publication(monkeypatch, tmp_path)
    for stranger in (Wan3PrimeActor(actor.user_id, actor.telegram_id, is_admin=False),
                     Wan3PrimeActor(actor.user_id + 1, actor.telegram_id + 1, is_admin=True)):
        with pytest.raises(Wan3PrimeValidationError) as error:
            await publish_manual_trend(stranger, **kwargs)
        assert error.value.status == 403
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        count = await (await db.execute('SELECT COUNT(*) FROM user_prompts')).fetchone()
    assert count[0] == 0


@pytest.mark.asyncio
async def test_recipe_insert_failure_rolls_back_public_prompt(monkeypatch, tmp_path):
    actor, kwargs = await setup_publication(monkeypatch, tmp_path)
    from bot.services import wan3_prime_trends as trends
    await trends.init_trend_schema()
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        await db.execute("CREATE TRIGGER reject_manual_recipe BEFORE INSERT ON wan3_prime_trend_recipes BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END")
        await db.commit()
    with pytest.raises(Exception, match='synthetic failure'):
        await publish_manual_trend(actor, **kwargs)
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        assert (await (await db.execute('SELECT COUNT(*) FROM user_prompts')).fetchone())[0] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize('model', ['wan_3', 'wan_3_prime'])
@pytest.mark.parametrize('installer', ['active', 'video', 'legacy'])
async def test_generic_submit_routes_wan_before_legacy_create(monkeypatch, tmp_path, model, installer):
    from bot import miniapp
    actor, kwargs = await setup_publication(monkeypatch, tmp_path, model)
    user = await database.get_or_create_user(actor.telegram_id)
    monkeypatch.setattr(miniapp.config, 'is_admin', lambda tid: tid == actor.telegram_id)
    monkeypatch.setattr(miniapp, '_get_user_context', AsyncMock(return_value=(actor.telegram_id, {'user': user})))
    body = {'init_data': 'synthetic', 'model': model, 'prompt_text': '  ' + kwargs['prompt'] + '  ', 'title': kwargs['title'],
            'description': '', 'preview_url': kwargs['preview_url'], 'tags': ['trend', 'trend-video'],
            'generation_settings': kwargs['settings']}
    body['generation_settings']['wan3_recipe']['prompt'] = '  ' + kwargs['prompt'] + '  '
    monkeypatch.setattr(miniapp, '_miniapp_payload', AsyncMock(return_value=body))
    legacy = AsyncMock(side_effect=AssertionError('WAN cannot create a generic orphan'))
    monkeypatch.setattr(miniapp, 'create_prompt', legacy)
    module = SimpleNamespace(**vars(miniapp))
    if installer == 'video':
        from bot.handlers.trend_video_compat import _install_miniapp_video_submit
        _install_miniapp_video_submit(module)
    elif installer == 'legacy':
        from bot.handlers.trends_compat import _install_miniapp_trends
        _install_miniapp_trends(module)
    response = await module.miniapp_prompt_submit(SimpleNamespace(app={}))
    assert response.status == 200, response.text
    import json
    published = json.loads(response.text)['prompt']
    assert (await get_trend_plan(actor, published['id']))['recipe']['model'] == model
    legacy.assert_not_called()
    broken = deepcopy(body)
    broken['generation_settings'].pop('wan3_recipe')
    monkeypatch.setattr(miniapp, '_miniapp_payload', AsyncMock(return_value=broken))
    module._miniapp_payload = miniapp._miniapp_payload
    response = await module.miniapp_prompt_submit(SimpleNamespace(app={}))
    assert response.status == 400
    legacy.assert_not_called()


@pytest.mark.asyncio
async def test_manual_submit_unexpected_storage_error_is_not_public(monkeypatch):
    from bot import miniapp
    from bot.services import wan3_prime_trends

    monkeypatch.setattr(miniapp.config, 'is_admin', lambda _tid: True)
    monkeypatch.setattr(wan3_prime_trends, 'publish_manual_trend',
                        AsyncMock(side_effect=RuntimeError('internal-provider-secret-location')))
    response = await miniapp._miniapp_publish_wan_trend(
        {'model': 'wan_3', 'prompt_text': 'A landscape', 'generation_settings': {}},
        717171, SimpleNamespace(id=1),
    )
    assert response.status == 500
    assert 'internal-provider-secret-location' not in response.text
    assert 'wan_publication_unavailable' in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize('model', ['wan_3', 'wan_3_prime'])
@pytest.mark.parametrize('prompt_size', [12001, 20000])
async def test_manual_wan_full_prompt_budget_and_public_marker(monkeypatch, tmp_path, model, prompt_size):
    from bot import miniapp
    from bot.trend_visibility import sanitize_prompt_for_public

    actor, kwargs = await setup_publication(monkeypatch, tmp_path, model)
    user = await database.get_or_create_user(actor.telegram_id)
    monkeypatch.setattr(miniapp.config, 'is_admin', lambda tid: tid == actor.telegram_id)
    prompt = 'я' * prompt_size
    kwargs['settings']['wan3_recipe']['prompt'] = prompt
    response = await miniapp._miniapp_publish_wan_trend(
        {'model': model, 'prompt_text': prompt, 'title': kwargs['title'],
         'description': '', 'preview_url': kwargs['preview_url'], 'generation_settings': kwargs['settings']},
        actor.telegram_id, user,
    )
    assert response.status == 200, response.text
    import json
    public = sanitize_prompt_for_public(json.loads(response.text)['prompt'])
    assert public['generation_settings']['wan3_recipe_version'] == 1
    assert public['model'] is None and public['prompt_text'] == ''
    assert 'wan3_recipe' not in public['generation_settings']
    assert prompt not in str(public)


@pytest.mark.asyncio
@pytest.mark.parametrize('model', ['happywan', 'happywan_prime'])
async def test_happywan_trend_persists_owned_media_and_public_repeat_load_is_read_only(monkeypatch, tmp_path, model):
    import asyncio

    from bot.services import happywan_preview
    from bot.trend_visibility import sanitize_prompt_for_public

    actor, kwargs = await setup_publication(monkeypatch, tmp_path, model)
    path = tmp_path / 'fixture.mp4'
    process = await asyncio.create_subprocess_exec(
        'ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=black:s=320x240:r=24',
        '-t', '3', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(path),
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await process.communicate()
    assert process.returncode == 0, stderr.decode()
    video = await wan3_prime_storage.save_owned_file(actor, kind='video', filename=path.name, path=path)
    kwargs['settings']['wan3_recipe']['reference_video_urls'] = [video['url']]
    kwargs['settings']['wan3_replacement_keys'] = ['video:0']
    created = await publish_manual_trend(actor, **kwargs)
    assert (await publish_manual_trend(actor, **kwargs))['replayed']
    prompt = await database.get_prompt_by_id(created['trend_id'])
    visible = sanitize_prompt_for_public(prompt)
    assert visible['generation_settings']['happywan_recipe'] is True
    assert visible['generation_settings']['wan3_recipe_version'] == 1
    assert visible['model'] is None and visible['prompt_text'] == ''
    assert video['url'] not in str(visible)

    viewer = Wan3PrimeActor(actor.user_id + 100, 818181, is_admin=False)
    monkeypatch.setattr(happywan_preview, 'is_public_enabled', lambda _config, key: key == model)
    public = public_plan(await get_trend_plan(viewer, created['trend_id']))
    assert public['recipe']['model'] == model
    assert public['recipe']['duration'] == 5
    assert public['recipe']['prompt'] == ''
    assert [(slot['kind'], slot['binding']) for slot in public['slots']] == [
        ('image', 'fixed'), ('image', 'fixed'), ('video', 'upload')
    ]
    assert video['url'] not in str(public)
    compiled, _, context, _ = await compile_repeat(viewer, {
        **public['recipe'], 'trend_id': created['trend_id'], 'repeat_plan_hash': public['repeat_plan_hash'],
        'repeat_replacements': {'video:0': 'https://viewer.test/own.mp4'},
    }, wan3_prime_probe)
    assert context['trend_id'] == created['trend_id']
    assert compiled['reference_video_urls'] == ['https://viewer.test/own.mp4']
    assert compiled['reference_image_urls'] == kwargs['settings']['wan3_recipe']['reference_image_urls']
    assert compiled['prompt'] == kwargs['prompt']
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        tasks = await (await db.execute('SELECT COUNT(*) FROM generation_tasks')).fetchone()
    assert tasks[0] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize('model', ['wan_3', 'wan_3_prime', 'happywan', 'happywan_prime'])
async def test_manual_curated_catalog_replaces_only_second_photo_and_revokes(monkeypatch, tmp_path, model):
    import io

    from bot.services import happywan_repeat_choices as choices
    from bot.services import media_input_utils
    from bot.services import wan3_prime_repeat as repeat

    admin, kwargs = await setup_publication(monkeypatch, tmp_path, model)
    monkeypatch.setattr(choices, '_ROOT', tmp_path / 'private-options')
    monkeypatch.setattr(repeat, 'ensure_repeat_model_available', lambda *_: None)
    monkeypatch.setattr(media_input_utils, '_static_upload_hosts', lambda: {'miniapp.test'})
    image = io.BytesIO()
    Image.new('RGB', (320, 320), 'red').save(image, 'PNG')
    viewer_row = await database.get_or_create_user(818181)
    viewer = Wan3PrimeActor(viewer_row.id, viewer_row.telegram_id, is_admin=False)
    foreign = await choices.stage_choice(image.getvalue(), actor_telegram_id=viewer.telegram_id)
    settings = kwargs['settings']
    settings['wan3_replacement_keys'] = ['image:0', 'image:1']
    group = {'key': 'clothes', 'label': 'Одежда', 'image_slot_index': 1,
             'image_choices': [{'id': 'coat', 'label': 'Пальто', 'image_url': foreign}]}
    settings['happywan_repeat_fields'] = [group]
    settings['user_fields'] = [{'key': 'caption', 'label': 'Надпись', 'type': 'text', 'original_value': 'PRIVATE'}]
    with pytest.raises(ValueError, match='своего аккаунта'):
        await publish_manual_trend(admin, **kwargs)
    async with database.db_backend.connect() as conn:
        assert (await (await conn.execute('SELECT COUNT(*) FROM user_prompts')).fetchone())[0] == 0
    draft = await choices.stage_choice(image.getvalue(), actor_telegram_id=admin.telegram_id)
    group['image_choices'][0]['image_url'] = draft
    proposed = choices.choice_url(-1, draft.split(':')[1])
    assert await choices.published_path(*choices.choice_identity(proposed)) is None
    created = await publish_manual_trend(admin, **kwargs)
    assert (await publish_manual_trend(admin, **kwargs))['trend_id'] == created['trend_id']
    public = public_plan(await get_trend_plan(viewer, created['trend_id']))
    assert public['recipe']['model'] == model
    assert [slot['binding'] for slot in public['slots']] == ['upload', 'choice']
    assert public['repeat_user_fields'][0]['allow_custom_image'] is True
    assert 'PRIVATE' not in repr(public) and 'input-' not in repr(public) and draft not in repr(public)
    url = public['repeat_user_fields'][0]['image_choices'][0]['image_url']
    identity = choices.choice_identity(url)
    assert identity[0] == -created['trend_id']
    assert (await choices.published_path(*identity)).is_file()
    first = 'https://miniapp.test/uploads/refs/image/818181/first.jpg'
    own = 'https://miniapp.test/uploads/refs/image/818181/own.jpg'
    request = {**public['recipe'], 'trend_id': created['trend_id'], 'repeat_plan_hash': public['repeat_plan_hash'],
               'repeat_replacements': {'image:0': first}, 'repeat_user_values': {'clothes': 'coat', 'caption': 'HELLO'}}
    effective, _, context, _ = await compile_repeat(viewer, request, wan3_prime_probe)
    assert effective['reference_image_urls'] == [first, url]
    assert 'HELLO' in effective['prompt'] and 'PRIVATE' not in effective['prompt']
    request['repeat_user_values']['clothes'] = f'upload:{own}'
    active_context = context
    effective, _, _, _ = await compile_repeat(viewer, request, wan3_prime_probe)
    assert effective['reference_image_urls'] == [first, own]
    await database.deactivate_prompt(created['trend_id'], author_id=admin.user_id)
    assert await choices.published_path(*identity) is None
    async with database.db_backend.connect() as conn:
        assert (await (await conn.execute('SELECT COUNT(*) FROM generation_tasks')).fetchone())[0] == 0
        conn.row_factory = database.db_backend.Row
        with pytest.raises(Wan3PrimeValidationError):
            await repeat.verify_repeat_in_transaction(conn, active_context)



@pytest.mark.asyncio
@pytest.mark.parametrize('model', ['wan_3', 'wan_3_prime', 'happywan', 'happywan_prime'])
async def test_manual_wan_scalar_fields_are_private_required_and_rendered(monkeypatch, tmp_path, model):
    from bot.services import wan3_prime_repeat as repeat

    admin, kwargs = await setup_publication(monkeypatch, tmp_path, model)
    monkeypatch.setattr(repeat, 'ensure_repeat_model_available', lambda *_: None)
    kwargs['prompt'] = 'PRIVATE Alice holds a sign with 37 beside Image1 and Image2'
    kwargs['settings']['wan3_recipe']['prompt'] = kwargs['prompt']
    kwargs['settings']['user_fields'] = [
        {'key': 'name', 'label': 'Номер', 'type': 'text', 'original_value': 'Alice'},
        {'key': 'amount', 'label': 'Табличка', 'type': 'number', 'original_value': '37'},
    ]
    invalid_publication = deepcopy(kwargs)
    invalid_publication['settings']['user_fields'][0].pop('original_value')
    with pytest.raises(Wan3PrimeValidationError, match='исходное значение'):
        await publish_manual_trend(admin, **invalid_publication)
    created = await publish_manual_trend(admin, **kwargs)
    assert (await publish_manual_trend(admin, **kwargs))['trend_id'] == created['trend_id']
    viewer_row = await database.get_or_create_user(818181)
    viewer = Wan3PrimeActor(viewer_row.id, viewer_row.telegram_id, is_admin=False)
    public = public_plan(await get_trend_plan(viewer, created['trend_id']))
    assert [field['type'] for field in public['repeat_user_fields']] == ['text', 'number']
    assert all('original_value' not in field and '_explicit_type' not in field
               for field in public['repeat_user_fields'])
    assert 'Alice' not in repr(public) and 'PRIVATE' not in repr(public)
    request = {**public['recipe'], 'trend_id': created['trend_id'], 'repeat_plan_hash': public['repeat_plan_hash'],
               'repeat_replacements': {'image:0': 'https://viewer.test/own.jpg'}}
    with pytest.raises(Wan3PrimeValidationError, match='Заполните параметры'):
        await compile_repeat(viewer, request, wan3_prime_probe)
    for invalid in ({}, {'name': 'Bob', 'amount': 'many'}, {'name': 'Bob', 'amount': '5', 'extra': 'bad'}):
        with pytest.raises(Wan3PrimeValidationError):
            await compile_repeat(viewer, {**request, 'repeat_user_values': invalid}, wan3_prime_probe)
    effective, _, context, _ = await compile_repeat(
        viewer, {**request, 'repeat_user_values': {'name': 'Bob', 'amount': '0'}}, wan3_prime_probe,
    )
    assert 'Bob holds a sign with 0 beside Image1 and Image2' in effective['prompt']
    assert 'Alice' not in effective['prompt']
    assert effective['reference_image_urls'][0] == 'https://viewer.test/own.jpg'
    async with database.db_backend.connect() as conn:
        conn.row_factory = database.db_backend.Row
        await repeat.verify_repeat_in_transaction(conn, context)


@pytest.mark.asyncio
async def test_manual_trend_custom_photo_caption_is_public_without_changing_binding(monkeypatch, tmp_path):
    actor, kwargs = await setup_publication(monkeypatch, tmp_path)
    kwargs['settings']['wan3_reference_labels'] = {'image:0': 'Ваше лицо с макияжем'}
    created = await publish_manual_trend(actor, **kwargs)
    public = public_plan(await get_trend_plan(actor, created['trend_id']))
    assert public['slots'][0]['label'] == 'Ваше лицо с макияжем'
    assert 'label' not in public['slots'][1]
    assert [(s['key'], s['binding']) for s in public['slots']] == [('image:0', 'upload'), ('image:1', 'fixed')]
    assert 'owned.test' not in str(public)
    from bot.handlers.wan3_prime import _repeat_slot_label
    assert _repeat_slot_label(public['slots'][0]) == 'Ваше лицо с макияжем'


@pytest.mark.asyncio
async def test_published_happywan_trend_result_keeps_only_original_fixed_slots(monkeypatch, tmp_path):
    from bot.services import happywan_preview
    from bot.services.wan3_prime_repeat import (
        get_repeat_plan,
        verify_repeat_in_transaction,
    )

    author, kwargs = await setup_publication(monkeypatch, tmp_path, 'happywan')
    monkeypatch.setattr(happywan_preview, 'is_public_enabled', lambda *_: True)
    created = await publish_manual_trend(author, **kwargs)
    trend_id = created['trend_id']
    user = await database.get_or_create_user(818181)
    viewer = await database.get_or_create_user(919191)
    first_face = 'https://viewer.test/first.png'
    next_face = 'https://viewer.test/next.png'
    fixed = kwargs['settings']['wan3_recipe']['reference_image_urls'][1]
    raw = {**kwargs['settings']['wan3_recipe'], 'trend_id': trend_id, 'action_type': 'trend',
           'private_recipe': True, 'reference_image_urls': [first_face, fixed]}
    await database.add_generation_task(user.id, user.telegram_id, 'trend-result', 'video', 'happywan',
        model='happywan', prompt=raw['prompt'], duration=5, cost=10, request_data=raw)
    await database.complete_video_task('trend-result', 'https://owned.test/result.mp4')
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        await db.execute("UPDATE generation_tasks SET action_type='trend' WHERE task_id='trend-result'")
        await db.execute('INSERT INTO trend_generation_runs(task_id,trend_id,user_id) VALUES (?,?,?)', ('trend-result', trend_id, user.id))
        await db.commit()
    card = await database.share_to_feed('trend-result', user.id, references_visible=False,
                                        repeat_reference_image_indices=[], repeat_reference_video_indices=[])
    actor = Wan3PrimeActor(viewer.id, viewer.telegram_id, is_admin=False)
    plan = public_plan(await get_repeat_plan(actor, card['id']))
    assert [s['binding'] for s in plan['slots']] == ['upload', 'fixed']
    assert plan['source_feed_gen_id'] == card['id'] and 'trend_id' not in plan
    assert first_face not in str(plan) and fixed not in str(plan)
    submitted = {**plan['recipe'], 'source_feed_gen_id': card['id'], 'repeat_plan_hash': plan['repeat_plan_hash'],
                 'repeat_replacements': {'image:0': next_face}}
    compiled, _, context, _ = await compile_repeat(actor, submitted, wan3_prime_probe)
    assert compiled['reference_image_urls'] == [next_face, fixed]
    assert context['owner_id'] == user.id and 'trend_id' not in context
    with pytest.raises(Wan3PrimeValidationError):
        await compile_repeat(actor, {**submitted, 'repeat_replacements': {'image:0': next_face, 'image:1': first_face}}, wan3_prime_probe)
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        db.row_factory = database.db_backend.Row
        await verify_repeat_in_transaction(db, context)
    # Descendants retain the same canonical source without pinning their own uploads.
    derived = {**raw, 'action_type': 'repeat', 'reference_image_urls': [next_face, fixed], 'canonical_fixed_video_slots': True}
    await database.add_generation_task(viewer.id, viewer.telegram_id, 'trend-descendant', 'video', 'happywan',
        model='happywan', prompt=raw['prompt'], duration=5, cost=10, request_data=derived)
    await database.complete_video_task('trend-descendant', 'https://owned.test/descendant.mp4')
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        await db.execute("UPDATE generation_tasks SET action_type='repeat',source_feed_gen_id=? WHERE task_id='trend-descendant'", (card['id'],))
        await db.commit()
    child = await database.share_to_feed('trend-descendant', viewer.id, references_visible=False,
                                         repeat_reference_image_indices=[], repeat_reference_video_indices=[])
    child_plan = public_plan(await get_repeat_plan(actor, child['id']))
    assert [s['binding'] for s in child_plan['slots']] == ['upload', 'fixed']
    assert child_plan['source_feed_gen_id'] == child['id']
    downstream, _, child_context, _ = await compile_repeat(actor, {
        **submitted, 'source_feed_gen_id': child['id'], 'repeat_plan_hash': child_plan['repeat_plan_hash'],
        'repeat_replacements': {'image:0': 'https://viewer.test/third.png'},
    }, wan3_prime_probe)
    assert downstream['reference_image_urls'] == ['https://viewer.test/third.png', fixed]
    assert child_context['owner_id'] == user.id
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        db.row_factory = database.db_backend.Row
        await verify_repeat_in_transaction(db, child_context)
    await database.deactivate_prompt(trend_id, author_id=author.user_id)
    async with database.db_backend.connect(database.DATABASE_PATH) as db:
        db.row_factory = database.db_backend.Row
        with pytest.raises(Wan3PrimeValidationError):
            await verify_repeat_in_transaction(db, context)
