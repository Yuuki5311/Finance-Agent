"""Derive round-trip stats from fill-level trades."""

from __future__ import annotations

from datetime import date
from typing import Any


def _holding_days(entry: str, exit_: str) -> int | None:
    try:
        return max(0, (date.fromisoformat(exit_) - date.fromisoformat(entry)).days)
    except ValueError:
        return None


def summarize_round_trips(trades: list[dict[str, Any]]) -> dict[str, Any]:
    """Build completed flat cycles + win_rate / payoff / avg holding days.

    A round trip starts at first buy after flat and ends when position returns
    to flat (including end-of-range liquidation sells). Grid scale-in/out within
    a cycle is averaged into one entry cost.
    """
    round_trips: list[dict[str, Any]] = []
    cycle_entry_date: str | None = None
    cycle_cost = 0.0
    cycle_bought = 0.0
    cycle_qty = 0.0

    for trade in trades:
        side = str(trade.get("side") or "")
        shares = float(trade.get("shares") or 0.0)
        price = float(trade.get("price") or 0.0)
        if side == "buy":
            if cycle_entry_date is None:
                cycle_entry_date = str(trade["date"])
            cycle_cost += price * shares
            cycle_bought += shares
            cycle_qty += shares
        elif side == "sell":
            cycle_qty -= shares
            if cycle_qty <= 1e-9 and cycle_entry_date is not None:
                avg_entry = (cycle_cost / cycle_bought) if cycle_bought > 0 else price
                pnl = (price / float(avg_entry) - 1.0) if avg_entry else 0.0
                exit_date = str(trade["date"])
                hold = _holding_days(cycle_entry_date, exit_date)
                round_trips.append(
                    {
                        "entry_date": cycle_entry_date,
                        "exit_date": exit_date,
                        "entry_price": avg_entry,
                        "exit_price": price,
                        "return_pct": pnl,
                        "holding_days": hold,
                        "exit_reason": trade.get("reason"),
                    }
                )
                cycle_entry_date = None
                cycle_cost = 0.0
                cycle_bought = 0.0
                cycle_qty = 0.0

    wins = [t for t in round_trips if t["return_pct"] > 0]
    losses = [t for t in round_trips if t["return_pct"] < 0]
    win_rate = (len(wins) / len(round_trips)) if round_trips else None

    avg_win = (
        sum(float(t["return_pct"]) for t in wins) / len(wins) if wins else None
    )
    avg_loss = (
        sum(float(t["return_pct"]) for t in losses) / len(losses) if losses else None
    )
    # 盈亏比 = 平均盈利幅度 / 平均亏损幅度（绝对值）
    if avg_win is not None and avg_loss is not None and abs(avg_loss) > 1e-12:
        payoff_ratio = avg_win / abs(avg_loss)
    elif avg_win is not None and not losses:
        payoff_ratio = None  # no losses to compare
    else:
        payoff_ratio = None

    holds = [t["holding_days"] for t in round_trips if t.get("holding_days") is not None]
    avg_holding_days = (sum(holds) / len(holds)) if holds else None

    return {
        "round_trips": round_trips,
        "win_rate": win_rate,
        "payoff_ratio": payoff_ratio,
        "avg_holding_days": avg_holding_days,
        "avg_win_pct": avg_win,
        "avg_loss_pct": avg_loss,
        "round_trip_count": len(round_trips),
    }
