"""UGC-03: pin existing native options before sharing their projection."""

import pytest

from bot.model_catalog_service import native_model_metadata, public_browser_catalog


@pytest.mark.parametrize(
    ("model", "durations", "ratios", "limits", "modes"),
    [
        (
            "seedance_2", [5, 10, 15], ["16:9", "9:16", "1:1"], (9, 3, 3),
            ["text", "imgtxt", "video"],
        ),
        *[
            (
                model, [-1, *range(2, 31)],
                ["adaptive", "16:9", "4:3", "1:1", "3:4", "9:16"], (10, 5, 5),
                ["text", "imgtxt", "first_last", "video", "edit", "file", "link"],
            )
            for model in ("wan_3", "wan_3_prime")
        ],
    ],
)
def test_native_video_catalog_preserves_existing_options(model, durations, ratios, limits, modes):
    catalog = native_model_metadata(tariff="standard", is_admin=False)
    entries = [item for item in catalog["video_models"] if item["id"] == model]
    assert len(entries) == 1
    item = entries[0]
    assert item["durations"] == durations
    assert item["ratios"] == ratios
    assert item["supports"] == modes
    assert (
        item["max_image_references"],
        item["max_video_references"],
        item["max_audio_references"],
    ) == limits
    if model in ("wan_3", "wan_3_prime"):
        assert item["wan_resolutions"] == ["480P", "720P", "1080P"]
        assert item["requires_quality_pricing"] is True


@pytest.mark.parametrize("model", ["seedance_2", "wan_3", "wan_3_prime"])
def test_browser_video_catalog_preserves_native_options_without_price_or_access(model):
    native = native_model_metadata(tariff="standard", is_admin=False)
    browser = public_browser_catalog()
    expected = next(item for item in native["video_models"] if item["id"] == model)
    entries = [item for item in browser["video_models"] if item["id"] == model]
    assert len(entries) == 1
    entry = entries[0]
    for key in ("durations", "ratios", "supports", "max_image_references",
                "max_video_references", "max_audio_references"):
        assert entry[key] == expected[key]
    assert browser["catalog_scope"] == "read_only"
    assert browser["web_generate_enabled"] is False
    assert entry["web_generate_enabled"] is False
    assert {"costs", "quality_costs", "price", "admin_price"}.isdisjoint(entry)
