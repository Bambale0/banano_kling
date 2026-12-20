import json

import pytest

from bot import database
from bot.repeat_reference_indicator import attach_reference_status


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["image", "video"])
async def test_live_status_is_batched_and_never_emits_recipe(kind):
    author = await database.get_or_create_user(9499101)
    repeater = await database.get_or_create_user(9499102)
    url = "https://example.test/hidden-asset.png"
    secret = "hidden-author-prompt"
    model = "banana_pro" if kind == "image" else "seedance_2_5"
    request = {"source_reference_images": [url], "reference_images": [url],
               "v_type": "video", "seedance25_scenario": "multimodal"}
    result = "https://example.test/result." + ("png" if kind == "image" else "mp4")
    await database.add_generation_task(author.id, author.telegram_id, "visible-root", kind,
                                       model, model=model, prompt=secret, request_data=request)
    await database.complete_video_task("visible-root", result)
    root = await database.share_to_feed("visible-root", author.id, repeat_reference_image_indices=[0])
    await database.add_generation_task(repeater.id, repeater.telegram_id, "visible-child", kind,
                                       model, model=model, prompt=secret, request_data=request,
                                       source_feed_gen_id=root["id"], parent_generation_id=root["id"], action_type="repeat")
    await database.complete_video_task("visible-child", result)
    child = await database.share_to_feed("visible-child", repeater.id)
    cards = [{"id": post["id"], "gen_type": kind} for post in (root, child)]
    await attach_reference_status(cards)
    assert [card["reference_permission"] for card in cards] == ["granted", "not_granted"]
    await database.share_to_feed("visible-root", author.id, repeat_reference_image_indices=[0], allow_downstream=True)
    await attach_reference_status(cards)
    assert [card["reference_permission"] for card in cards] == ["granted", "granted"]
    await database.share_to_feed("visible-root", author.id, repeat_reference_image_indices=[], allow_downstream=False)
    await attach_reference_status(cards)
    assert all(card["reference_permission"] == "replaceable" for card in cards)
    serialized = json.dumps(cards)
    assert secret not in serialized and url not in serialized
