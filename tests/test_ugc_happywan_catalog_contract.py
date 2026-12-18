"""UGC-03 characterization: preserve existing catalog and wire contracts."""
from bot.services.happywan_contract import build_request
from bot.services.happywan_preview import happywan_catalog_entries
from bot.services.happywan_settings import read_model_config
from bot.services.wan3_models import wan3_model_spec


def test_happywan_catalog_contract_remains_stable():
    assert happywan_catalog_entries({}, is_admin=False) == []
    entries = happywan_catalog_entries({}, is_admin=True)
    assert [(item["id"], item["label"]) for item in entries] == [
        ("happywan", "HappyWan"), ("happywan_prime", "HappyWan Prime"),
    ]
    for item in entries:
        assert item["durations"] == list(range(2, 46))
        assert item["ratios"] == ["adaptive", "9:16", "16:9", "1:1", "4:3", "3:4", "21:9"]
        assert item["qualities"] == ["480P", "720P", "1080P"]
        assert item["supports"] == ["video", "text", "imgtxt", "first_last", "edit"]
        assert (item["max_image_references"], item["max_video_references"],
                item["max_audio_references"]) == (50, 10, 10)
        assert item["happywan_public_enabled"] is False
        assert item["costs"] == {}


def test_happywan_wire_identity_and_order_remain_stable():
    images = ["https://example.com/second.jpg", "https://example.com/first.jpg"]
    audio = ["https://example.com/second.mp3", "https://example.com/first.mp3"]
    for key, wire_model in [
        ("happywan", "happywan/video"), ("happywan_prime", "happywan/video-prime"),
    ]:
        assert wan3_model_spec(key).provider_model == wire_model
        assert wan3_model_spec(wire_model).key == key
        request = build_request(model=wire_model, images=images, audio_refs=audio,
                                duration=-1, audio=False)
        assert request["model"] == wire_model
        assert request["input"]["reference_image_urls"] == images
        assert request["input"]["reference_audio_urls"] == audio
        assert request["input"]["duration"] == -1
        assert request["input"]["audio"] is False
        config = {"costs_reference": {"video_models": {key: {"defaults": {"duration": -1}}}}}
        assert read_model_config(config, key)["defaults"]["duration"] == -1
