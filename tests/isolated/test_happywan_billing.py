"""Offline billing contract; independent literal expected amounts."""
import unittest
from decimal import Decimal

from bot.services.happywan_billing import build_quote, measured_seconds
from bot.services.wan3_billing import settlement_amounts


class HappyWanBillingTests(unittest.TestCase):
    def setUp(self):
        self.rates = {
            "happywan/video": {"720P": {"output": "2"}},
            "happywan/video-prime": {"720P": {"output": "3", "input": "1"}},
        }

    def quote(self, model="happywan/video", duration=5, videos=(4,)):
        return build_quote(model=model, resolution="720P", duration=duration,
                           video_durations=videos, rates=self.rates, revision="r1")

    def test_standard_and_prime_use_different_rates(self):
        self.assertEqual(self.quote().reserve, Decimal(18))
        self.assertEqual(self.quote(model="happywan/video-prime").reserve, Decimal(19))

    def test_auto_reserve_and_refund(self):
        quote = self.quote(model="happywan/video-prime", duration=-1)
        self.assertEqual(quote.reserve, Decimal(139))
        self.assertEqual(quote.settle_success("5.1"), (Decimal("19.5"), Decimal("119.5")))
        self.assertEqual(quote.settle_failure(), (Decimal(0), Decimal(139)))
        with self.assertRaises(ValueError):
            quote.settle_success(46)

    def test_fixed_quote_unchanged_after_rate_edit(self):
        quote = self.quote()
        self.rates["happywan/video"]["720P"]["output"] = "900"
        self.assertEqual(quote.settle_success("4.1"), (Decimal(18), Decimal(0)))

    def test_paid_settlement_uses_stored_prime_tariff(self):
        quote = {
            "provider_model": "happywan/video-prime",
            "requested_output_seconds": None,
            "input_video_seconds": 4,
            "rate_revision": "r1",
            "happywan_tariff": {"resolution": "720P", "input": "1", "input_seconds": "4", "output": "3"},
        }
        self.assertEqual(settlement_amounts(quote, 139, 5.1), (19.5, 119.5))
        with self.assertRaises(ValueError):
            settlement_amounts(quote, 140, 5.1)
        with self.assertRaises(ValueError):
            settlement_amounts(quote, 139, 46)
        quote["requested_output_seconds"] = 5
        self.assertEqual(settlement_amounts(quote, 19, 4.1), (19, 0))

    def test_missing_rate_fails_closed(self):
        del self.rates["happywan/video-prime"]["720P"]["input"]
        with self.assertRaises(ValueError):
            self.quote(model="happywan/video-prime")

    def test_bad_rates_fail_closed(self):
        for value in (None, True, 0, -1, "NaN", "Infinity"):
            self.rates["happywan/video"]["720P"]["output"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.quote()

    def test_duration_limits(self):
        for values in ((1,), (46,), (23, 23), (float("nan"),), (True,), (2,) * 11):
            with self.subTest(values=values), self.assertRaises(ValueError):
                measured_seconds(values)
        self.assertEqual(measured_seconds((20, 25)), Decimal(45))


if __name__ == "__main__":
    unittest.main()
