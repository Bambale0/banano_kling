"""Versioned retail settlement; supplier duration never rewrites fixed quotes."""
from __future__ import annotations

import math
from decimal import Decimal

from bot.services.happywan_billing import build_quote


def settlement_amounts(quote: dict, reserve: float, result_seconds: float) -> tuple[float, float]:
    reserve = float(reserve)
    result_seconds = float(result_seconds)
    if not math.isfinite(reserve) or reserve < 0 or not math.isfinite(result_seconds) or result_seconds <= 0:
        raise ValueError("Invalid Wan settlement measurement")
    if "happywan_tariff" in quote:
        tariff = quote["happywan_tariff"]
        model = quote["provider_model"]
        resolution = tariff["resolution"]
        input_seconds = Decimal(tariff["input_seconds"])
        requested_seconds = quote["requested_output_seconds"]
        nominal = build_quote(
            model=model, resolution=resolution,
            duration=-1 if requested_seconds is None else requested_seconds,
            video_durations=[input_seconds] if input_seconds else [],
            rates={model: {resolution: {"input": tariff["input"], "output": tariff["output"]}}},
            revision=quote["rate_revision"],
        )
        if nominal.reserve != Decimal(str(reserve)):
            raise ValueError("HappyWan reservation does not match the stored tariff")
        charge, refund = nominal.settle_success(result_seconds)
        return float(charge), float(refund)
    if quote.get("version") == 2 and quote.get("billing_mode") == "input_plus_selected_output":
        # Immutable accepted amount, including admin zero charge. Actual output
        # is validated independently and retained as supplier/quality telemetry.
        charge = reserve
    else:
        # Preserve legacy accepted snapshots and proven-cap Auto reserve policy.
        seconds = float(quote["input_video_seconds"]) + result_seconds
        charge = min(reserve, round(float(quote["rate_per_second"]) * seconds * 2) / 2)
    return charge, max(0.0, reserve - charge)
