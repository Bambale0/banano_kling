"""Offline HappyWan request contract; no paid requests."""
import unittest
from bot.services.happywan_contract import build_request

class HappyWanContractTests(unittest.TestCase):
    def test_reference_is_default_for_both_tiers(self):
        for model in ("happywan/video", "happywan/video-prime"):
            with self.subTest(model=model):
                req = build_request(model=model, images=["https://example.com/ref.jpg"])
                self.assertEqual(req["model"], model)
                self.assertEqual(req["input"]["reference_task_type"], "reference")
                self.assertEqual(req["input"]["reference_image_urls"], ["https://example.com/ref.jpg"])

    def test_reference_never_silently_becomes_text(self):
        with self.assertRaises(ValueError):
            build_request(model="happywan/video", prompt="A scene")
        req = build_request(model="happywan/video", scenario="text", prompt="A scene")
        self.assertEqual(req["input"]["reference_task_type"], "auto")

    def test_last_frame_only(self):
        req = build_request(model="happywan/video-prime", scenario="frames", last_frame="https://example.com/end.jpg")
        self.assertEqual(req["input"]["last_frame_url"], "https://example.com/end.jpg")
        self.assertNotIn("first_frame_url", req["input"])

    def test_edit_constraints(self):
        args = dict(model="happywan/video", scenario="edit", videos=["https://example.com/source.mp4"])
        with self.assertRaises(ValueError):
            build_request(**args, duration=5)
        with self.assertRaises(ValueError):
            build_request(**args, duration=-1, aspect_ratio="9:16")
        req = build_request(**args, duration=-1)
        self.assertEqual(req["input"]["reference_task_type"], "edit")

    def test_incompatible_inputs_and_unknown_model(self):
        with self.assertRaises(ValueError):
            build_request(model="happywan/video", images=["https://example.com/a.jpg"], first_frame="https://example.com/b.jpg")
        with self.assertRaises(ValueError):
            build_request(model="wan/3-0-video", scenario="text", prompt="A scene")

if __name__ == "__main__":
    unittest.main()
