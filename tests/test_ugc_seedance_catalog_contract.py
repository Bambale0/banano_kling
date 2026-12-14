"""UGC-03 characterization of existing Seedance 2.5 catalogue and adapter."""
from bot.handlers import seedance_25_fullstack
from bot.model_capabilities import require_video_capability
from bot.services.seedance_25_service import Seedance25Service


def test_seedance25_existing_catalogue_contract():
    meta_factory = getattr(
        seedance_25_fullstack,
        "_seedance25_model_meta_original",
        seedance_25_fullstack._seedance25_model_meta,
    )
    item = meta_factory(tariff="standard")
    assert item["id"] == "seedance_2_5"
    assert item["durations"] == [-1, *range(4, 31)]
    assert item["ratios"] == ["16:9", "adaptive", "9:16", "1:1", "4:3", "3:4", "21:9"]
    assert item["supports"] == ["text", "imgtxt", "video"]
    assert item["seedance25_resolutions"] == ["480p", "720p"]
    assert item["seedance25_output_formats"] == ["mp4", "mov"]
    assert item["seedance25_scenarios"] == ["text", "first_frame", "first_last", "multimodal"]
    assert item["admin_only"] is True
    assert (item["max_image_references"], item["max_video_references"],
            item["max_audio_references"]) == (30, 10, 10)
    for name in (
        "supports_generate_audio", "supports_return_last_frame", "supports_web_search",
        "supports_nsfw_checker", "supports_auto_duration", "camera_control_via_prompt",
    ):
        assert item[name] is True


def test_seedance25_wire_bounds_and_geometry_remain_unchanged():
    service = Seedance25Service
    assert service.MODEL_NAME == "bytedance/seedance-2-5"
    assert (service.MIN_DURATION, service.MAX_DURATION, service.AUTO_DURATION) == (4, 30, -1)
    assert (service.MAX_REFERENCE_IMAGES, service.MAX_REFERENCE_VIDEOS,
            service.MAX_REFERENCE_AUDIO) == (30, 10, 10)
    assert service.ALLOWED_RATIOS == {"1:1", "4:3", "3:4", "16:9", "9:16", "21:9", "adaptive"}
    assert service.ALLOWED_RESOLUTIONS == {"480p", "720p"}
    assert service.ALLOWED_OUTPUT_FORMATS == {"mp4", "mov"}
    assert service.normalize_aspect_ratio("9:16", scenario="first_last") == "adaptive"
    assert service.normalize_aspect_ratio("9:16", scenario="multimodal") == "9:16"
    assert service.normalize_duration(-1) == -1
    assert require_video_capability("bytedance/seedance-2-5").key == "seedance_2_5"
