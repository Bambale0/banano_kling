"""Pure tests for the admin-managed HappyWan tariff contract."""
import unittest
from decimal import Decimal

from bot.services.happywan_settings import (
    is_public_enabled,
    quote_from_config,
    read_model_config,
    validate_model_config,
)


def config(key, value):
    return {"costs_reference": {"video_models": {key: value}}}


class HappyWanSettingsTests(unittest.TestCase):
    def test_missing_config_is_disabled_and_has_reference_defaults(self):
        for key in ("happywan", "happywan_prime"):
            self.assertFalse(is_public_enabled({}, key))
            self.assertEqual(read_model_config({}, key)["defaults"]["scenario"], "reference")

    def test_enabled_prime_requires_all_rates(self):
        value = {"public_enabled": True, "billing_rates": {"720P": {"output": 3}}}
        with self.assertRaises(ValueError):
            validate_model_config("happywan_prime", value)
        self.assertFalse(is_public_enabled(config("happywan_prime", value), "happywan_prime"))

    def test_partial_disabled_tariff_and_default_configuration(self):
        value = {"billing_rates": {"720P": {"output": 3, "input": 1}},
                 "defaults": {"duration": 12, "audio": False}}
        result = validate_model_config("happywan_prime", value)
        self.assertEqual(result["defaults"]["duration"], 12)
        self.assertFalse(result["defaults"]["audio"])
        quote = quote_from_config(config("happywan_prime", value), key="happywan_prime",
                                  resolution="720P", duration=5, video_durations=(4,))
        self.assertEqual(quote.reserve, Decimal(19))

    def test_enable_requires_complete_rates_and_is_revisioned(self):
        value = {"public_enabled": True,
                 "billing_rates": {quality: {"output": 3, "input": 1}
                                   for quality in ("480P", "720P", "1080P")}}
        price = config("happywan_prime", value)
        self.assertTrue(is_public_enabled(price, "happywan_prime"))
        args = {"key": "happywan_prime", "resolution": "720P", "duration": 5, "video_durations": ()}
        before = quote_from_config(price, **args)
        value["billing_rates"]["720P"]["output"] = 4
        after = quote_from_config(price, **args)
        self.assertNotEqual(before.revision, after.revision)
        self.assertEqual(before.reserve, Decimal(15))
        self.assertEqual(after.reserve, Decimal(20))

    def test_invalid_defaults_and_prices(self):
        for value in ({"defaults": {"scenario": "text"}}, {"defaults": {"duration": True}},
                      {"billing_rates": {"480P": {"output": "NaN"}}},
                      {"public_enabled": "false"}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_model_config("happywan", value)


if __name__ == "__main__":
    unittest.main()
