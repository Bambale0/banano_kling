"""Pure HappyWan billing policy; no wallet mutation or provider calls.

Use only measured durations from the trusted media pipeline and rates from
the authenticated configuration. A quote is an immutable settlement snapshot.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal, InvalidOperation

from bot.services.happywan_contract import MODELS, RESOLUTIONS

MAX_SECONDS = Decimal(45)
CREDIT_UNIT = Decimal("0.5")


def _number(value, *, minimum, maximum):
    if isinstance(value, bool):
        raise ValueError("Boolean is not a numeric tariff or duration")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Invalid numeric tariff or duration") from exc
    if not number.is_finite() or not minimum <= number <= maximum:
        raise ValueError("Numeric tariff or duration outside allowed bounds")
    return number


def _rate(value):
    # Reject missing, zero, non-finite and unreasonably large retail prices.
    return _number(value, minimum=Decimal("0.000001"), maximum=Decimal(10000))


def _round_up(credits):
    return (credits / CREDIT_UNIT).to_integral_value(rounding=ROUND_CEILING) * CREDIT_UNIT


def measured_seconds(durations):
    if not isinstance(durations, (tuple, list)) or len(durations) > 10:
        raise ValueError("Invalid media duration list")
    total = sum((_number(value, minimum=Decimal(2), maximum=MAX_SECONDS)
                 for value in durations), Decimal(0))
    if total > MAX_SECONDS:
        raise ValueError("Combined reference media exceeds 45 seconds")
    return total


@dataclass(frozen=True)
class HappyWanQuote:
    model: str
    resolution: str
    revision: str
    input_seconds: Decimal
    output_cap: Decimal
    input_rate: Decimal
    output_rate: Decimal
    auto: bool
    reserve: Decimal

    def settle_success(self, measured_output_seconds):
        # Unexpected duration must be reconciled, not silently undercharged.
        output = _number(measured_output_seconds, minimum=Decimal("0.001"),
                         maximum=self.output_cap if self.auto else MAX_SECONDS)
        # Fixed duration retail quotes are immutable; the actual duration
        # remains telemetry. Auto uses the actual measured output.
        billable = output if self.auto else self.output_cap
        charge = _round_up(self.input_seconds * self.input_rate + billable * self.output_rate)
        if charge > self.reserve:
            raise ValueError("Settlement exceeds reservation")
        return charge, self.reserve - charge

    def settle_failure(self):
        return Decimal(0), self.reserve


def build_quote(*, model, resolution, duration, video_durations, rates, revision):
    if model not in MODELS or resolution not in RESOLUTIONS:
        raise ValueError("Unknown HappyWan model or resolution")
    if not isinstance(revision, str) or not revision.strip():
        raise ValueError("Missing tariff revision")
    if type(duration) is not int or (duration != -1 and not 2 <= duration <= 45):
        raise ValueError("Invalid output duration")
    input_seconds = measured_seconds(video_durations)
    try:
        configured = rates[model][resolution]
        output_rate = _rate(configured["output"])
        input_rate = (_rate(configured["input"]) if model == "happywan/video-prime"
                      else output_rate)
    except (KeyError, TypeError) as exc:
        raise ValueError("HappyWan tariff is not configured") from exc
    output_cap = MAX_SECONDS if duration == -1 else Decimal(duration)
    if input_seconds + output_cap > 90:
        raise ValueError("Input and output exceed 90 seconds")
    reserve = _round_up(input_seconds * input_rate + output_cap * output_rate)
    return HappyWanQuote(model, resolution, revision, input_seconds, output_cap,
                         input_rate, output_rate, duration == -1, reserve)
