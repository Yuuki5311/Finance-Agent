"""Run built-in eval set comparing two strategy rule sets."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from finance_agent.strategies.backtest_multi import simulate_strategies
from finance_agent.strategies.dsl import StrategyRules
from finance_agent.strategies.eval_set import EvalSet, load_eval_set
from finance_agent.strategies.evaluate import max_entry_lookback
from finance_agent.tools.registry import get_data_service


def _bars_payload(bars_result) -> list[dict]:
    return [
        {
            "trade_date": bar.trade_date,
            "open": float(bar.open),
            "high": float(bar.high),
            "low": float(bar.low),
            "close": float(bar.close),
            "volume": float(bar.volume),
            "amount": float(bar.amount) if bar.amount is not None else None,
            "turnover_rate": (
                float(bar.turnover_rate) if bar.turnover_rate is not None else None
            ),
        }
        for bar in bars_result.bars
    ]


def _metric_slice(metrics: dict[str, Any]) -> dict[str, Any]:
    return {
        "strategy_return": metrics.get("strategy_return"),
        "buy_hold_return": metrics.get("buy_hold_return"),
        "max_drawdown": metrics.get("max_drawdown"),
        "trade_count": metrics.get("trade_count"),
        "win_rate": metrics.get("win_rate"),
        "final_equity": metrics.get("final_equity"),
    }


async def run_eval_compare(
    *,
    old_rules: StrategyRules,
    new_rules: StrategyRules,
    old_label: str = "old",
    new_label: str = "new",
    eval_set_id: str = "default_v1",
    eval_set: EvalSet | None = None,
) -> dict[str, Any]:
    eset = eval_set or load_eval_set(eval_set_id)
    service = get_data_service()
    lookback = max_entry_lookback([old_rules, new_rules])
    per_case: list[dict[str, Any]] = []
    old_returns: list[float] = []
    new_returns: list[float] = []

    for case in eset.cases:
        fetch_start = (
            date.fromisoformat(case.start) - timedelta(days=max(lookback * 3, 40))
        ).isoformat()
        try:
            bars_result = await service.get_bars(case.ticker, fetch_start, case.end, "qfq")
            bars = _bars_payload(bars_result)
            if not bars:
                raise ValueError("no bars")
            old_m = simulate_strategies(
                [("old", old_label, old_rules)], bars, case.start, case.end
            )
            new_m = simulate_strategies(
                [("new", new_label, new_rules)], bars, case.start, case.end
            )
            old_slice = _metric_slice(old_m)
            new_slice = _metric_slice(new_m)
            old_returns.append(float(old_slice["strategy_return"] or 0.0))
            new_returns.append(float(new_slice["strategy_return"] or 0.0))
            per_case.append(
                {
                    "ticker": case.ticker,
                    "start": case.start,
                    "end": case.end,
                    "old": old_slice,
                    "new": new_slice,
                    "delta_return": float(new_slice["strategy_return"] or 0.0)
                    - float(old_slice["strategy_return"] or 0.0),
                    "error": None,
                }
            )
        except Exception as exc:  # noqa: BLE001
            per_case.append(
                {
                    "ticker": case.ticker,
                    "start": case.start,
                    "end": case.end,
                    "old": None,
                    "new": None,
                    "delta_return": None,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )

    n_ok = len(old_returns)
    summary = {
        "cases_ok": n_ok,
        "cases_total": len(eset.cases),
        "old_avg_return": sum(old_returns) / n_ok if n_ok else None,
        "new_avg_return": sum(new_returns) / n_ok if n_ok else None,
        "avg_delta_return": (
            (sum(new_returns) - sum(old_returns)) / n_ok if n_ok else None
        ),
    }
    return {
        "eval_set_id": eset.id,
        "eval_set_name": eset.name,
        "pit_approx": bool(eset.pit_approx),
        "per_case": per_case,
        "summary": summary,
    }
