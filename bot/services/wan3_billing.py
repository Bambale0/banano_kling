"""Versioned retail settlement; supplier duration never rewrites fixed quotes."""
from __future__ import annotations

import math
from decimal import Decimal

from bot.services.happywan_billing import _round_up


def settlement_amounts(quote: dict, reserve: float, result_seconds: float) -> tuple[float, float]:
    reserve = float(reserve)
    result_seconds = float(result_seconds)
    if not math.isfinite(reserve) or reserve < 0 or not math.isfinite(result_seconds) or result_seconds <= 0:
        raise ValueError("Invalid Wan settlement measurement")
    if reserve == 0:
        return 0.0, 0.0
    if quote.get("happywan_input_rate") is not None and quote.get("billing_mode") == "auto_reserve":
        # Never charge beyond the accepted cap, including provider duration overshoot.
        cap = Decimal(str(quote["reserved_output_seconds"]))
        output = min(Decimal(str(result_seconds)), cap)
        charge = min(reserve, float(_round_up(
            Decimal(str(quote["input_video_seconds"])) * Decimal(quote["happywan_input_rate"])
            + output * Decimal(quote["happywan_output_rate"])
        )))
    elif quote.get("version") == 2 and quote.get("billing_mode") == "input_plus_selected_output":
        # Immutable accepted amount, including admin zero charge. Actual output
        # is validated independently and retained as supplier/quality telemetry.
        charge = reserve
    else:
        # Preserve legacy accepted snapshots and proven-cap Auto reserve policy.
        seconds = float(quote["input_video_seconds"]) + result_seconds
        charge = min(reserve, round(float(quote["rate_per_second"]) * seconds * 2) / 2)
    return charge, max(0.0, reserve - charge)
