from unittest.mock import AsyncMock

import pytest


def published(task_id, parent=None, *, grant=None, visible=True):
    return {
        "id": task_id, "type": "image", "status": "completed", "user_id": 100 + task_id,
        "is_public_feed": visible, "parent_generation_id": parent,
        "action_type": "repeat" if parent else None, "prompt": f"Prompt {task_id}",
        "request_data": {"source_reference_images": [f"https://example.test/{task_id}.png"]},
        "feed_repeat_reference_selection": grant,
    }


@pytest.mark.asyncio
async def test_descendants_resolve_to_author_recipe_not_previous_upload():
    from bot.canonical_repeat_recipe import resolve_canonical_repeat_recipe

    tasks = {i: published(i, i-1 if i > 1 else None) for i in range(1, 6)}
    fetch = AsyncMock(side_effect=tasks.get)
    for i in range(2, 6):
        result = await resolve_canonical_repeat_recipe(tasks[i], fetch)
        assert result["id"] == 1
        assert result["user_id"] == 101
        assert result["prompt"] == "Prompt 1"
        assert result["request_data"]["source_reference_images"] == ["https://example.test/1.png"]


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["missing", "unpublished_root", "unpublished_entry", "cycle", "cross_type", "incomplete"])
async def test_canonical_recipe_fails_closed(invalid):
    from bot.canonical_repeat_recipe import (
        CanonicalRepeatError,
        resolve_canonical_repeat_recipe,
    )

    tasks = {1: published(1), 2: published(2, 1)}
    if invalid == "missing":
        del tasks[1]
    elif invalid == "unpublished_root":
        tasks[1]["is_public_feed"] = False
    elif invalid == "unpublished_entry":
        tasks[2]["is_public_feed"] = False
    elif invalid == "cycle":
        tasks[1].update(parent_generation_id=2, action_type="repeat")
    elif invalid == "cross_type":
        tasks[1]["type"] = "video"
    elif invalid == "incomplete":
        tasks[1]["status"] = "failed"
    with pytest.raises(CanonicalRepeatError):
        await resolve_canonical_repeat_recipe(tasks[2], AsyncMock(side_effect=tasks.get))


def test_downstream_opt_in_is_independent_and_explicit():
    from bot.canonical_repeat_recipe import downstream_fixed_reference_consent

    assert not downstream_fixed_reference_consent({"images": ["author"]})
    assert not downstream_fixed_reference_consent({"images": ["author"], "allow_downstream": "true"})
    assert not downstream_fixed_reference_consent({"images": ["author"], "allow_downstream": 1})
    assert not downstream_fixed_reference_consent("not json")
    assert downstream_fixed_reference_consent('{"images":["author"],"allow_downstream":true}')


def test_fixed_and_replaceable_positions_follow_root_even_with_duplicate_fixed_slots():
    from bot.canonical_repeat_recipe import assemble_canonical_image_slots

    fixed = "https://example.test/hidden.png"
    root = published(1, grant={"images": [fixed], "allow_downstream": True})
    root["request_data"]["source_reference_images"] = ["https://example.test/old.png", fixed, fixed]
    own = "https://example.test/viewers-photo.png"
    assert assemble_canonical_image_slots(root, [own, fixed], retained_grant=[fixed], prior_inherited=True) == (
        [own, fixed, fixed], [fixed, fixed],
    )


@pytest.mark.parametrize("grant", [{"images": ["fixed"]}, {"images": [], "allow_downstream": True}])
def test_old_or_revoked_private_root_consent_never_becomes_a_replacement(grant):
    from bot.canonical_repeat_recipe import (
        CanonicalRepeatError,
        assemble_canonical_image_slots,
    )

    root = published(1, grant=grant)
    with pytest.raises(CanonicalRepeatError):
        assemble_canonical_image_slots(root, ["https://example.test/viewer.png"], retained_grant=[], prior_inherited=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", ["feed", "fallback"])
async def test_photo_chain_launches_only_root_prompt_and_fixed_slots(monkeypatch, endpoint):
    import json
    from types import SimpleNamespace

    from bot import database, miniapp

    monkeypatch.setattr(miniapp, "DATABASE_PATH", database.DATABASE_PATH)
    author = await database.get_or_create_user(971001)
    fixed = "https://example.test/hidden-chain-outfit.png"
    private = "https://example.test/root-replaceable-person.png"
    root_prompt = "Canonical marker only from author"
    await database.add_generation_task(
        author.id, author.telegram_id, "chain-a", "image", "banana_pro",
        model="banana_pro", prompt=root_prompt,
        request_data={"source_reference_images": [fixed, private]},
    )
    await database.complete_video_task("chain-a", "https://example.test/a-result.png")
    root = await database.share_to_feed(
        "chain-a", author.id, repeat_reference_image_indices=[0],
    )
    assert root["id"]
    previous = root["id"]
    viewers = [await database.get_or_create_user(i) for i in range(971002, 971006)]
    debit, launch = AsyncMock(return_value=True), AsyncMock(return_value={"status": "queued", "task_id": "synthetic"})
    monkeypatch.setattr(miniapp, "check_can_afford", AsyncMock(return_value=True))
    monkeypatch.setattr(miniapp, "deduct_credits", debit)
    monkeypatch.setattr(miniapp.config, "is_admin", lambda _: False)
    monkeypatch.setattr(miniapp, "touch_saved_references", AsyncMock())
    monkeypatch.setattr(miniapp, "_start_image_generation_task_lazy", launch)
    monkeypatch.setattr(miniapp, "_notify_miniapp_image_task_queued", AsyncMock())
    monkeypatch.setattr(miniapp, "credit_feed_prompt_repeat", AsyncMock())
    async def request_payload(request):
        return await request.json()

    monkeypatch.setattr(miniapp, "_miniapp_payload", request_payload)
    handler = miniapp.miniapp_feed_remix if endpoint == "feed" else miniapp.miniapp_generate_image

    for idx, viewer in enumerate(viewers, start=2):
        own = f"https://example.test/viewer-{idx}.png"
        monkeypatch.setattr(miniapp, "_get_user_context", AsyncMock(return_value=(viewer.telegram_id, {"user": viewer})))
        request = SimpleNamespace(app={}, json=AsyncMock(return_value={
            "init_data": "signed", "gen_id": previous, "source_feed_gen_id": previous,
            "reference_images": [own],
        }))
        if idx == 3:
            # Existing B originally launched under A's old direct-only grant;
            # only the original author updating the existing post can recover it.
            debit.reset_mock()
            launch.reset_mock()
            blocked = await handler(request)
            assert blocked.status == 400
            assert "по цепочке" in json.loads(blocked.text)["error"]
            debit.assert_not_awaited()
            launch.assert_not_awaited()
            changed = await database.share_to_feed(
                "chain-a", author.id, repeat_reference_image_indices=[0], allow_downstream=True,
            )
            assert changed["id"] == root["id"]
        response = await handler(request)
        assert response.status == 200, response.text
        assert root_prompt not in response.text and fixed not in response.text and private not in response.text
        payload = launch.await_args.kwargs
        assert payload["prompt"] == root_prompt
        assert payload["reference_images"] == [fixed, own]
        assert payload["source_feed_gen_id"] == root["id"]
        assert payload["parent_generation_id"] == previous
        key = f"chain-user-{idx}"
        await database.add_generation_task(
            viewer.id, viewer.telegram_id, key, "image", "banana_pro",
            model="banana_pro", prompt=f"Intermediary client text {idx}",
            source_feed_gen_id=payload["source_feed_gen_id"],
            parent_generation_id=payload["parent_generation_id"], action_type="remix",
            request_data={
                "source_reference_images": payload["reference_images"],
                "private_repeat_reference_images": payload["private_repeat_reference_images"],
            },
        )
        await database.complete_video_task(key, f"https://example.test/result-{idx}.png")
        previous = (await database.share_to_feed(key, viewer.id))["id"]

    # Revocation through the same author update endpoint contract is immediate,
    # even with the originally fixed positions remaining enabled for direct use.
    await database.share_to_feed(
        "chain-a", author.id, repeat_reference_image_indices=[0], allow_downstream=False,
    )
    debit.reset_mock()
    launch.reset_mock()
    monkeypatch.setattr(miniapp, "_get_user_context", AsyncMock(return_value=(author.telegram_id, {"user": author})))
    request = SimpleNamespace(app={}, json=AsyncMock(return_value={
        "init_data": "signed", "gen_id": previous, "source_feed_gen_id": previous,
        "reference_images": ["https://example.test/root-as-viewer.png"],
    }))
    response = await handler(request)
    assert response.status == 400
    assert "по цепочке" in json.loads(response.text)["error"]
    assert fixed not in response.text
    debit.assert_not_awaited()
    launch.assert_not_awaited()
