"""Deterministic single-ticker paper backtest for strategy DSL rules."""

from __future__ import annotations

from typing import Any

from finance_agent.strategies.backtest_multi import simulate_strategies
from finance_agent.strategies.dsl import StrategyRules

_SIGNAL_LABELS = {
    "entry": "买入",
    "exit": "卖出",
    "stop_loss": "卖出（止损）",
    "take_profit": "清仓（止盈）",
    "liquidate": "清仓",
    "scale_in": "加仓",
    "scale_out": "减仓",
}


def _signal_from_trade(trade: dict[str, Any]) -> dict[str, Any]:
    reason = str(trade.get("reason") or "")
    side = str(trade.get("side") or "")
    if reason in _SIGNAL_LABELS:
        note = _SIGNAL_LABELS[reason]
    elif side == "buy":
        note = "买入"
    elif side == "sell":
        note = "卖出"
    else:
        note = reason or side or "信号"
    return {
        "date": trade["date"],
        "kind": reason or side,
        "note": note,
        "side": side,
        "price": trade.get("price"),
        "shares": trade.get("shares"),
        "reason": reason,
    }


def simulate_strategy(
    rules: StrategyRules,
    bars: list[dict],
    start: str,
    end: str,
    *,
    initial_cash: float = 1_000_000.0,
) -> dict[str, Any]:
    """Day-end simulation: buy/sell at close when entry/exit/risk/grid rules fire."""
    result = simulate_strategies(
        [("single", "strategy", rules)],
        bars,
        start,
        end,
        orchestration_text="",
        initial_cash=initial_cash,
    )
    signal_days = []
    for item in result["signal_days"]:
        row = dict(item)
        note = str(row.get("note") or "")
        note = note.replace("strategy · ", "")
        row["note"] = note
        signal_days.append(row)
    result["signal_days"] = signal_days
    for trade in result["trades"]:
        trade.pop("strategy_version_id", None)
        trade.pop("strategy_name", None)
        trade.pop("conflict", None)
        trade.pop("suppressed_by", None)
    # round_trips / win_rate / payoff_ratio / avg_holding_days come from simulate_strategies
    return result
