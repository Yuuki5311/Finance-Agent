from datetime import datetime, timezone
from decimal import Decimal

from finance_agent.llm.pricing import estimate_cost_usd, is_peak_utc


def test_peak_weekday_windows():
    assert is_peak_utc(datetime(2026, 12, 7, 1, 0, tzinfo=timezone.utc))  # Mon 01:00
    assert is_peak_utc(datetime(2026, 12, 7, 3, 59, tzinfo=timezone.utc))
    assert not is_peak_utc(datetime(2026, 12, 7, 4, 0, tzinfo=timezone.utc))
    assert is_peak_utc(datetime(2026, 12, 7, 6, 0, tzinfo=timezone.utc))
    assert is_peak_utc(datetime(2026, 12, 7, 9, 59, tzinfo=timezone.utc))
    assert not is_peak_utc(datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc))
    assert not is_peak_utc(datetime(2026, 12, 5, 2, 0, tzinfo=timezone.utc))  # Sat
    assert not is_peak_utc(datetime(2026, 12, 6, 7, 0, tzinfo=timezone.utc))  # Sun


def test_flash_peak_cost():
    # 1M hit @0.006 + 1M miss @0.30 + 1M out @1.20 = 1.506 at peak
    at = datetime(2026, 12, 7, 2, 0, tzinfo=timezone.utc)
    c = estimate_cost_usd(
        "deepseek-flash", hit=1_000_000, miss=1_000_000, completion=1_000_000, at=at
    )
    assert c == Decimal("1.506000")


def test_flash_offpeak_cost():
    at = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
    c = estimate_cost_usd(
        "deepseek-flash", hit=1_000_000, miss=1_000_000, completion=1_000_000, at=at
    )
    assert c == Decimal("0.753000")


def test_v4_pro_peak_cost():
    at = datetime(2026, 12, 7, 7, 0, tzinfo=timezone.utc)
    c = estimate_cost_usd(
        "deepseek-v4-pro", hit=0, miss=1_000_000, completion=500_000, at=at
    )
    # miss 1.32 + out 3.96*0.5 = 3.30 at peak
    assert c == Decimal("3.300000")


def test_unknown_model_falls_back_to_flash():
    at = datetime(2026, 12, 7, 2, 0, tzinfo=timezone.utc)
    c = estimate_cost_usd("mystery-model", hit=0, miss=1_000_000, completion=0, at=at)
    assert c == Decimal("0.300000")
