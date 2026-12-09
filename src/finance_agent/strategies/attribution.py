"""Structured attribution from a completed strategy backtest."""

from __future__ import annotations

from typing import Any

from finance_agent.strategies.dsl import StrategyRules


def build_structured_attribution(
    *,
    metrics: dict[str, Any],
    rules: StrategyRules,
    critique: dict[str, Any] | None = None,
    ticker: str,
    start: str,
    end: str,
    signal_days: list[dict] | None = None,
    round_trips: list[dict] | None = None,
) -> dict[str, Any]:
    """Deterministic attribution skeleton + critique-derived drivers."""
    critique = critique or {}
    signals = list(signal_days or [])
    trips = list(round_trips or [])
    strat_ret = float(metrics.get("strategy_return") or 0.0)
    bh_ret = float(metrics.get("buy_hold_return") or 0.0)
    mdd = float(metrics.get("max_drawdown") or 0.0)
    trades = int(metrics.get("trade_count") or 0)
    win_rate = float(metrics.get("win_rate") or 0.0)
    gap = strat_ret - bh_ret

    drivers: list[dict[str, str]] = []
    if gap < -0.02:
        drivers.append(
            {
                "code": "underperform_buy_hold",
                "detail": f"策略收益相对买入持有落后约 {gap:.2%}",
            }
        )
    elif gap > 0.02:
        drivers.append(
            {
                "code": "outperform_buy_hold",
                "detail": f"策略收益相对买入持有领先约 {gap:.2%}",
            }
        )
    if mdd <= -0.15:
        drivers.append(
            {
                "code": "deep_drawdown",
                "detail": f"最大回撤 {mdd:.2%}，风控可能偏松或入场过密",
            }
        )
    if trades == 0:
        drivers.append(
            {
                "code": "no_trades",
                "detail": "区间内无成交，入场条件可能过严或行情不匹配",
            }
        )
    elif trades >= 20:
        drivers.append(
            {
                "code": "high_turnover",
                "detail": f"成交 {trades} 次，周转偏高，费用与滑点敏感",
            }
        )
    if win_rate and win_rate < 0.4 and trades >= 3:
        drivers.append(
            {
                "code": "low_win_rate",
                "detail": f"胜率 {win_rate:.0%}，出场或止损参数可能需收紧",
            }
        )

    rule_issues: list[str] = []
    if not rules.risk.stop_loss_pct:
        rule_issues.append("未设置止损 stop_loss_pct")
    if not rules.entry:
        rule_issues.append("无结构化入场条款")
    if rules.unparsed_clauses:
        rule_issues.append(
            "存在未结构化条款：" + "；".join(rules.unparsed_clauses[:3])
        )

    for item in critique.get("cons") or []:
        drivers.append({"code": "critique_con", "detail": str(item)})
    for item in critique.get("improvements") or []:
        drivers.append({"code": "critique_improvement", "detail": str(item)})

    # Simple half-split narrative using signal dates if available
    mid = None
    if start and end:
        mid = start  # placeholder label only
    period_notes = [
        f"回测区间 {start} ~ {end}，标的 {ticker}",
        f"信号事件 {len(signals)} 条，完整往返 {len(trips)} 笔",
    ]

    return {
        "ticker": ticker,
        "start": start,
        "end": end,
        "pit_approx": True,
        "period_notes": period_notes,
        "relative_to_buy_hold": {
            "strategy_return": strat_ret,
            "buy_hold_return": bh_ret,
            "gap": gap,
        },
        "risk": {"max_drawdown": mdd, "trade_count": trades, "win_rate": win_rate},
        "rule_issues": rule_issues,
        "drivers": drivers[:12],
        "critique_summary": critique.get("summary"),
        "worth_iterating": bool(critique.get("worth_iterating", True)),
        "source": "structured+critique",
        "mid_split_note": mid,
    }
