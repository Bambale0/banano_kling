"""Private photo-option parity for the ordinary trend publication and repeat APIs."""
import io
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import web
from bot.config import config
from bot.services.wan3_prime_lifecycle import Wan3PrimeActor
from PIL import Image

from bot import database, miniapp, trend_api
from bot.services import generic_trend_photo_choices as generic
from bot.services import happywan_repeat_choices as choices
from bot.services import media_input_utils
from bot.trend_visibility import sanitize_prompt_for_public


def upload_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (320, 320), "red").save(buf, "PNG")
    return buf.getvalue()


async def setup(monkeypatch, tmp_path, model, kind):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(choices, "_ROOT", tmp_path / "private-options")
    monkeypatch.setattr(type(config), "static_base_url", property(lambda _: "https://owned.test"))
    monkeypatch.setattr(type(config), "mini_app_url", property(lambda _: "https://owned.test/mini-app/"))
    monkeypatch.setattr(media_input_utils, "_static_upload_hosts", lambda: {"owned.test"})
    from bot.services import trend_catalog_live_video, trend_catalog_publish_thumbnail
    monkeypatch.setattr(trend_catalog_publish_thumbnail, "ensure_published_trend_poster", AsyncMock())
    monkeypatch.setattr(trend_catalog_live_video, "schedule_published_live_preview", Mock())
    owner = await database.get_or_create_user(717171)
    viewer = await database.get_or_create_user(818181)
    monkeypatch.setattr(config, "is_admin", lambda telegram_id: telegram_id == owner.telegram_id)
    actor = Wan3PrimeActor(owner.id, owner.telegram_id, is_admin=True)
    draft = await choices.stage_choice(upload_bytes(), actor_telegram_id=owner.telegram_id)
    folder = tmp_path / "static/uploads/refs/image/818181"
    folder.mkdir(parents=True)
    for name in ("face.jpg", "own.jpg"):
        Image.new("RGB", (320, 320), "blue").save(folder / name)
    settings = {
        "kind": kind, "model": model, "user_input": "photo", "ratio": "1:1",
        "preview_type": "image", "count": 1, "quality": "2K",
        generic.DRAFT_COUNT: 2,
        generic.DRAFT_FIELDS: [{"key": "clothes", "label": "Одежда", "type": "text",
                                "image_slot_index": 1, "allow_custom_image": True,
                                "image_choices": [{"id": "coat", "label": "Coat", "image_url": draft}]}],
    }
    if kind == "video":
        settings.update(scenario="imgtxt", duration=5)
    kwargs = {"model": model, "prompt": "Keep Image1, use Image2 for clothes", "settings": settings,
                  "title": "Synthetic ordinary trend", "description": "", "preview_url": "https://owned.test/preview.jpg"}
    return actor, viewer, kwargs, draft


@pytest.mark.asyncio
@pytest.mark.parametrize(("model", "kind"), [("banana_pro", "image"), ("v3_pro", "video")])
async def test_generic_photo_trend_publication_repeat_and_revocation(monkeypatch, tmp_path, model, kind):
    actor, viewer, kwargs, draft = await setup(monkeypatch, tmp_path, model, kind)
    foreign = await choices.stage_choice(upload_bytes(), actor_telegram_id=viewer.telegram_id)
    invalid = deepcopy(kwargs)
    invalid["settings"][generic.DRAFT_FIELDS][0]["image_choices"][0]["image_url"] = foreign
    with pytest.raises(ValueError):
        await generic.publish_trend(actor, **invalid)
    invalid = deepcopy(kwargs)
    invalid["settings"][generic.DRAFT_COUNT] = 1
    with pytest.raises(ValueError):
        await generic.publish_trend(actor, **invalid)
    published = await generic.publish_trend(actor, **kwargs)
    assert published["model"] == model
    assert (await generic.publish_trend(actor, **kwargs))["id"] == published["id"]
    public = sanitize_prompt_for_public(published)
    settings = public["generation_settings"]
    assert settings[generic.VERSION] == 1
    assert settings["reference_count"] == 2
    assert [slot["position"] for slot in settings["reference_slots"]] == [1, 2]
    option = settings["reference_slots"][1]["image_choices"][0]["image_url"]
    assert choices.choice_identity(option)[0] == -published["id"]
    assert (await choices.published_path(*choices.choice_identity(option))).is_file()
    assert draft not in repr(public) and generic.FINGERPRINT not in repr(public)

    face = "https://owned.test/uploads/refs/image/818181/face.jpg"
    own = "https://owned.test/uploads/refs/image/818181/own.jpg"
    inputs = [{"media_type": "image", "position": 1, "url": face},
              {"media_type": "image", "position": 2, "url": option}]
    run = trend_api.trusted_trend_run(published, (face, option), reference_inputs=inputs)
    assert run.provider_image_urls == (face, option)
    assert "@Image2" in run.prompt and "Одежда" in run.prompt
    assert await trend_api._verify_generic_trend_selection(run, viewer.telegram_id) == {option}
    custom = trend_api.trusted_trend_run(published, (face, own))
    assert await trend_api._verify_generic_trend_selection(custom, viewer.telegram_id) == set()
    # No extra references, no catalog URL in a different slot, no arbitrary URL,
    # no other user's local photo; fail before any provider or debit.
    for urls in [(option, face), (face, option, own)]:
        with pytest.raises(trend_api.TrendRunValidationError):
            trend_api.trusted_trend_run(published, urls)
    with pytest.raises(trend_api.TrendRunValidationError):
        trend_api.trusted_trend_run(published, (face, option), reference_inputs=list(reversed(inputs)))
    foreign_input = trend_api.trusted_trend_run(
        published, (face, "https://owned.test/uploads/refs/image/717171/foreign.jpg")
    )
    with pytest.raises(trend_api.TrendRunValidationError):
        await trend_api._verify_generic_trend_selection(foreign_input, viewer.telegram_id)
    await database.deactivate_prompt(published["id"], author_id=actor.user_id)
    assert await choices.published_path(*choices.choice_identity(option)) is None
    with pytest.raises(trend_api.TrendRunValidationError):
        await trend_api._verify_generic_trend_selection(run, viewer.telegram_id)


@pytest.mark.asyncio
async def test_generic_image_http_run_checks_catalog_before_dispatch(monkeypatch, tmp_path):
    actor, viewer, kwargs, _ = await setup(monkeypatch, tmp_path, "banana_pro", "image")
    published = await generic.publish_trend(actor, **kwargs)
    face = "https://owned.test/uploads/refs/image/818181/face.jpg"
    option = published["generation_settings"]["reference_slots"][1]["image_choices"][0]["image_url"]
    monkeypatch.setattr(miniapp, "_get_user_context", AsyncMock(return_value=(viewer.telegram_id, {"user": viewer})))
    launch = AsyncMock(return_value=web.json_response({"ok": True}))
    monkeypatch.setattr(trend_api, "_run_image_trend", launch)
    debit = AsyncMock(side_effect=AssertionError("No paid generation"))
    monkeypatch.setattr(trend_api, "_debit_for_generation", debit)

    async def call(urls):
        body = {"init_data": "synthetic", "trend_id": published["id"], "reference_urls": list(urls),
                "reference_inputs": [{"media_type": "image", "position": i + 1, "url": url}
                                     for i, url in enumerate(urls)]}
        req = SimpleNamespace(app={}, json=AsyncMock(return_value=body))
        return await trend_api.miniapp_run_trend(req)

    bad = await call((option, face))
    assert bad.status == 400
    launch.assert_not_awaited()
    good = await call((face, option))
    assert good.status == 200, good.text
    assert launch.await_args.kwargs["trend"].provider_image_urls == (face, option)
    debit.assert_not_awaited()
