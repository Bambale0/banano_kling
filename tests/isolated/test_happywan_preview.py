"""Admin preview contract and ownership boundary without provider calls."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from bot.services.happywan_preview import (
    admin_catalog_entries,
    require_preview_admin,
    validate_preview_recipe,
)
from bot.services.wan3_models import wan3_model_spec


class HappyWanPreviewTests(unittest.IsolatedAsyncioTestCase):
    def test_admin_only_all_model_ids(self):
        for value in ("happywan", "happywan_prime", "happywan/video", "happywan/video-prime"):
            with self.subTest(value=value), self.assertRaises(PermissionError):
                require_preview_admin(value, False)
            require_preview_admin(value, True)
        require_preview_admin("wan_3", False)

    def test_catalog_entries_and_provider_identity(self):
        entries = admin_catalog_entries({})
        self.assertEqual([x["id"] for x in entries], ["happywan", "happywan_prime"])
        self.assertTrue(all(x["happywan_defaults"]["scenario"] == "reference" for x in entries))
        self.assertEqual(wan3_model_spec("happywan_prime").provider_model, "happywan/video-prime")
        self.assertEqual(wan3_model_spec("wan_3").provider_model, "wan/3-0-video")

    async def test_owned_reference_and_provider_input(self):
        url = "https://example.com/image.jpg"
        info = SimpleNamespace(kind="image", url=url, sha256="test", path="/tmp/owned.jpg",
                               extension=".jpg", size_bytes=12345, width=640, height=480,
                               has_alpha=False)
        probe = SimpleNamespace(probe_url=AsyncMock(return_value=info))
        recipe = await validate_preview_recipe(
            {"model": "happywan_prime", "reference_image_urls": [url]},
            probe=probe, price_config={},
        )
        self.assertEqual(recipe.provider_model, "happywan/video-prime")
        self.assertEqual(recipe.prepared_input["reference_task_type"], "reference")
        self.assertEqual(recipe.prepared_input["reference_image_urls"], [url])
        probe.probe_url.assert_awaited_once_with(url, kind="image")

    async def test_unowned_media_and_unavailable_options(self):
        url = "https://example.com/image.jpg"
        info = SimpleNamespace(kind="image", url=url, sha256=None, path=None)
        probe = SimpleNamespace(probe_url=AsyncMock(return_value=info))
        with self.assertRaises(ValueError):
            await validate_preview_recipe(
                {"model": "happywan", "reference_image_urls": [url]},
                probe=probe, price_config={},
            )
        with self.assertRaises(ValueError):
            await validate_preview_recipe(
                {"model": "happywan", "scenario": "text", "prompt": "test", "return_last_frame": True},
                probe=probe, price_config={},
            )
        with self.assertRaises(ValueError):
            await validate_preview_recipe(
                {"model": "happywan", "source_feed_gen_id": 1},
                probe=probe, price_config={},
            )


if __name__ == "__main__":
    unittest.main()
