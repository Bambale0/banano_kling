"""Pure HappyWan Creator rate overlay and immutable quotes."""
import unittest
from copy import deepcopy
from decimal import Decimal

from bot.services.happywan_settings import quote_from_config, validate_creator_rates


class HappyWanCreatorRatesTests(unittest.TestCase):
    def setUp(self):
        self.config = {"costs_reference": {"video_models": {
            "happywan": {"public_enabled": True, "billing_rates": {
                quality: {"output": 5} for quality in ("480P", "720P", "1080P")
            }},
            "happywan_prime": {"public_enabled": True, "billing_rates": {
                quality: {"input": 2, "output": 6} for quality in ("480P", "720P", "1080P")
            }},
        }}, "creator_tariff": {"enabled": True, "happywan_rates": {
            "happywan": {"720P": {"output": 3}},
            "happywan_prime": {"720P": {"input": 1}},
        }}}

    def quote(self, key, tariff="creator", duration=5, resolution="720P"):
        return quote_from_config(self.config, key=key, resolution=resolution,
                                 duration=duration, video_durations=[4], tariff=tariff)

    def test_partial_overrides_and_ordinary_fallback(self):
        before = deepcopy(self.config)
        self.assertEqual(self.quote("happywan").reserve, Decimal(27))
        self.assertEqual(self.quote("happywan", "standard").reserve, Decimal(45))
        self.assertEqual(self.quote("happywan_prime").reserve, Decimal(34))
        self.assertEqual(self.quote("happywan_prime", "standard").reserve, Decimal(38))
        self.assertEqual(self.quote("happywan", resolution="1080P").reserve, Decimal(45))
        self.assertEqual(self.config, before)

    def test_auto_settlement_uses_frozen_creator_rates(self):
        quote = self.quote("happywan_prime", duration=-1)
        self.assertEqual(quote.reserve, Decimal(274))
        self.config["creator_tariff"]["happywan_rates"]["happywan_prime"]["720P"]["input"] = 99
        self.assertEqual(quote.settle_success(5), (Decimal(34), Decimal(240)))
        self.assertNotEqual(quote.revision, self.quote("happywan_prime", duration=-1).revision)
        self.config["creator_tariff"]["enabled"] = False
        self.assertEqual(self.quote("happywan_prime").reserve, Decimal(38))

    def test_invalid_rates_rejected(self):
        for value in (0, -1, True, "NaN", "Infinity"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_creator_rates({"happywan": {"720P": {"output": value}}})
        with self.assertRaises(ValueError):
            validate_creator_rates({"happywan": {"720P": {"input": 1}}})


if __name__ == "__main__":
    unittest.main()
