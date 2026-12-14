"""HappyWan repeat must preserve the recipe and respect publication consent."""
import json

import pytest

from bot.services.wan3_manual_publication import manual_publication_input
from bot.services.wan3_prime_repeat import build_repeat_plan, public_plan, source_recipe


@pytest.mark.parametrize("model", ["happywan", "happywan_prime"])
def test_happywan_source_and_public_plan_preserve_settings_without_leaking_media(model):
    image = "https://example.test/owner-image.jpg"
    video = "https://example.test/owner-video.mp4"
    raw = {"model": model, "scenario": "reference", "prompt": "private instructions",
           "resolution": "720P", "aspect_ratio": "21:9", "duration": 12, "audio": True,
           "nsfw_checker": True, "output_format": "mp4", "return_last_frame": False,
           "reference_image_urls": [image], "reference_video_urls": [video]}
    task = {"id": 101, "user_id": 12, "telegram_id": 34, "model": model,
            "request_data": json.dumps(raw), "status": "completed", "is_public_feed": True}
    recipe = source_recipe(task)
    assert recipe["output_format"] == "mp4"
    assert recipe["reference_video_urls"] == [video]
    plan = public_plan(build_repeat_plan(task))
    assert plan["recipe"]["model"] == model
    assert plan["recipe"]["duration"] == 12 and plan["recipe"]["aspect_ratio"] == "21:9"
    assert plan["recipe"]["prompt"] == ""
    assert {slot["key"] for slot in plan["slots"]} == {"image:0", "video:0"}
    assert all(slot["binding"] == "upload" for slot in plan["slots"])
    assert "owner-image" not in json.dumps(plan) and "private instructions" not in json.dumps(plan)
    manual, keys = manual_publication_input(model, raw["prompt"], {
        "model": model, "wan3_recipe": raw, "wan3_replacement_keys": ["image:0"],
    })
    assert manual == raw and keys == ["image:0"]
