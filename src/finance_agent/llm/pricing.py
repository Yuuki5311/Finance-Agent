"""DeepSeek USD cost estimation from cache hit/miss tokens and peak windows."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

logger = logging.getLogger(__name__)

_QUANT = Decimal("0.000001")
_MILLION = Decimal("1000000")


@dataclass(frozen=True)
class ModelRates:
    """USD per 1M tokens."""

    input_hit_peak: Decimal
    input_hit_offpeak: Decimal
    input_miss_peak: Decimal
    input_miss_offpeak: Decimal
    output_peak: Decimal
    output_offpeak: Decimal


# Official DeepSeek pricing (checked 2026-12): USD / 1M tokens.
_RATES: dict[str, ModelRates] = {
    "deepseek-flash": ModelRates(
        input_hit_peak=Decimal("0.006"),
        input_hit_offpeak=Decimal("0.003"),
        input_miss_peak=Decimal("0.30"),
        input_miss_offpeak=Decimal("0.15"),
        output_peak=Decimal("1.20"),
        output_offpeak=Decimal("0.60"),
    ),
    "deepseek-v4-pro": ModelRates(
        input_hit_peak=Decimal("0.044"),
        input_hit_offpeak=Decimal("0.022"),
        input_miss_peak=Decimal("1.32"),
        input_miss_offpeak=Decimal("0.66"),
        output_peak=Decimal("3.96"),
        output_offpeak=Decimal("1.98"),
    ),
}

_DEFAULT_MODEL = "deepseek-flash"


def is_peak_utc(dt: datetime) -> bool:
    """DeepSeek peak: UTC Mon–Fri [01:00,04:00) and [06:00,10:00)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    if dt.weekday() >= 5:  # Sat/Sun
        return False
    minutes = dt.hour * 60 + dt.minute
    return (60 <= minutes < 240) or (360 <= minutes < 600)


def _rates_for(model: str) -> ModelRates:
    key = (model or "").strip().lower()
    if key in _RATES:
        return _RATES[key]
    # Legacy aliases still billed at flash.
    if key in {"deepseek-v4-flash", "deepseek-v4-flash-vision-exp", "deepseek-chat"}:
        return _RATES["deepseek-flash"]
    if key in {"deepseek-reasoner"}:
        return _RATES["deepseek-v4-pro"]
    logger.warning("Unknown LLM model %r; using %s rates", model, _DEFAULT_MODEL)
    return _RATES[_DEFAULT_MODEL]


def estimate_cost_usd(
    model: str,
    *,
    hit: int,
    miss: int,
    completion: int,
    at: datetime,
) -> Decimal:
    rates = _rates_for(model)
    peak = is_peak_utc(at)
    hit_rate = rates.input_hit_peak if peak else rates.input_hit_offpeak
    miss_rate = rates.input_miss_peak if peak else rates.input_miss_offpeak
    out_rate = rates.output_peak if peak else rates.output_offpeak
    total = (
        Decimal(max(0, hit)) * hit_rate
        + Decimal(max(0, miss)) * miss_rate
        + Decimal(max(0, completion)) * out_rate
    ) / _MILLION
    return total.quantize(_QUANT, rounding=ROUND_HALF_UP)
