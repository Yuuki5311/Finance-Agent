"""Multi-strategy shared-account paper backtest with conflict adjudication."""

from __future__ import annotations

from typing import Any

from finance_agent.strategies.backtest_intent import BUY_LIKE, SELL_LIKE, Intent, compute_intent
from finance_agent.strategies.dsl import StrategyRules
from finance_agent.strategies.evaluate import max_entry_lookback
from finance_agent.strategies.orchestration import parse_orchestration, strategy_allowed
from finance_agent.strategies.round_trips import summarize_round_trips

_SIGNAL_LABELS = {
    "entry": "买入",
    "exit": "卖出",
    "stop_loss": "卖出（止损）",
    "take_profit": "清仓（止盈）",
    "liquidate": "清仓",
    "range_extreme_clear": "清仓（区间高低价达到倍数）",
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


def _intent_group(kind: str) -> str | None:
    if kind in BUY_LIKE:
        return "buy"
    if kind in SELL_LIKE:
        return "sell"
    return None


def _apply_intent(
    intent: Intent,
    *,
    date: str,
    price: float,
    cash: float,
    shares: float,
    avg_cost: float | None,
    anchor_price: float | None,
    initial_cash: float,
) -> tuple[float, float, float | None, float | None, dict[str, Any] | None]:
    """Apply one intent; return updated state and optional trade dict."""
    if intent["kind"] == "hold" or intent["side"] == "none" or price <= 0:
        return cash, shares, avg_cost, anchor_price, None

    if intent["side"] == "buy":
        pct = float(intent["budget_pct"] or 0.0)
        budget = initial_cash * pct
        spend = min(budget, cash)
        if spend <= 0:
            return cash, shares, avg_cost, anchor_price, None
        qty = spend / price
        new_cost = (avg_cost or 0.0) * shares + spend
        shares += qty
        cash -= spend
        avg_cost = new_cost / shares if shares > 0 else None
        anchor_price = price
        trade = {
            "date": date,
            "side": "buy",
            "price": price,
            "shares": qty,
            "reason": intent["kind"],
            "details": intent["details"],
        }
        return cash, shares, avg_cost, anchor_price, trade

    # sell
    if intent["qty_fraction_of_shares"] is not None:
        qty = shares * float(intent["qty_fraction_of_shares"])
    else:
        pct = float(intent["budget_pct"] or 0.0)
        qty = (initial_cash * pct) / price if price > 0 else 0.0
    qty = min(qty, shares)
    if qty <= 0:
        return cash, shares, avg_cost, anchor_price, None
    cash += qty * price
    shares -= qty
    if shares <= 1e-12:
        shares = 0.0
        avg_cost = None
        anchor_price = None
    else:
        anchor_price = price
    trade = {
        "date": date,
        "side": "sell",
        "price": price,
        "shares": qty,
        "reason": intent["kind"],
        "details": intent["details"],
    }
    return cash, shares, avg_cost, anchor_price, trade


def simulate_strategies(
    strategies: list[tuple[str, str, StrategyRules]],
    bars: list[dict],
    start: str,
    end: str,
    *,
    orchestration_text: str = "",
    initial_cash: float = 1_000_000.0,
) -> dict[str, Any]:
    """Simulate ordered strategies on one shared book.

    ``strategies`` items are ``(version_id, name, rules)`` in default priority order.
    """
    if not strategies:
        raise ValueError("at least one strategy is required")
    if not bars:
        raise ValueError("no bars for backtest")
    if start > end:
        raise ValueError("start must be <= end")

    labels = {sid: name for sid, name, _ in strategies}
    default_order = [sid for sid, _, _ in strategies]
    plan = parse_orchestration(
        orchestration_text,
        strategy_labels=labels,
        default_order=default_order,
    )
    # Resolve priority to known ids only, append any missing from default order.
    priority: list[str] = []
    for key in plan.priority:
        if key in labels and key not in priority:
            priority.append(key)
    for sid in default_order:
        if sid not in priority:
            priority.append(sid)
    plan = plan.model_copy(update={"priority": priority})

    rules_by_id = {sid: rules for sid, _, rules in strategies}
    name_by_id = {sid: name for sid, name, _ in strategies}
    lookback = max_entry_lookback([rules for _, _, rules in strategies])

    cash = float(initial_cash)
    shares = 0.0
    avg_cost: float | None = None
    # Per-strategy anchors so each grid bookkeeping stays coherent when compatible.
    anchors: dict[str, float | None] = {sid: None for sid in default_order}
    reentry_blocked = False
    range_low: float | None = None
    range_high: float | None = None
    # Use the strictest (lowest) extreme ratio among strategies that define one.
    extreme_ratios = [
        float(rules.risk.range_extreme_ratio)
        for _, _, rules in strategies
        if rules.risk.range_extreme_ratio is not None
    ]
    extreme_ratio = min(extreme_ratios) if extreme_ratios else None
    block_reentry = any(
        rules.risk.range_extreme_block_reentry for _, _, rules in strategies
    )

    trades: list[dict[str, Any]] = []
    signal_days: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []

    in_range_bars = [b for b in bars if start <= str(b["trade_date"]) <= end]
    if not in_range_bars:
        raise ValueError("no bars inside the requested date range")

    first_close = float(in_range_bars[0]["close"])
    last_close = float(in_range_bars[-1]["close"])
    buy_hold_return = (last_close / first_close - 1.0) if first_close else 0.0
    peak_equity = initial_cash
    max_drawdown = 0.0

    for index, bar in enumerate(bars):
        trade_date = str(bar["trade_date"])
        close = float(bar["close"])
        if trade_date < start or trade_date > end:
            continue
        # Track range extremes from backtest start using high/low.
        bar_low = float(bar.get("low") if bar.get("low") is not None else close)
        bar_high = float(bar.get("high") if bar.get("high") is not None else close)
        range_low = bar_low if range_low is None else min(range_low, bar_low)
        range_high = bar_high if range_high is None else max(range_high, bar_high)
        range_extreme_just_hit = False
        if (
            extreme_ratio is not None
            and not reentry_blocked
            and range_low is not None
            and range_high is not None
            and range_low > 0
            and range_high / range_low >= extreme_ratio
        ):
            range_extreme_just_hit = True

        window = bars[: index + 1]
        if len(window) < lookback:
            equity = cash + shares * close
            equity_curve.append({"date": trade_date, "equity": equity, "position": shares > 0})
            # Still allow extreme clear even during warmup if in position.
            if not (range_extreme_just_hit and shares > 0):
                continue

        in_position = shares > 0
        intents: list[tuple[str, Intent]] = []
        for sid in priority:
            if not strategy_allowed(plan, sid, in_position=in_position):
                continue
            intent = compute_intent(
                rules_by_id[sid],
                window,
                shares=shares,
                avg_cost=avg_cost,
                anchor_price=anchors.get(sid),
                initial_cash=initial_cash,
                reentry_blocked=reentry_blocked,
                range_low=range_low,
                range_high=range_high,
                range_extreme_just_hit=range_extreme_just_hit,
            )
            if intent["kind"] != "hold":
                intents.append((sid, intent))

        # Partition by group
        buy_intents = [(s, i) for s, i in intents if _intent_group(i["kind"]) == "buy"]
        sell_intents = [(s, i) for s, i in intents if _intent_group(i["kind"]) == "sell"]

        to_execute: list[tuple[str, Intent, bool, dict | None]] = []
        # tuple: sid, intent, conflict, suppressed_by
        if buy_intents and sell_intents:
            # Highest priority among all conflicting intents wins (first in priority list).
            ranked = sorted(
                intents,
                key=lambda item: priority.index(item[0]) if item[0] in priority else 999,
            )
            winner_sid, winner_intent = ranked[0]
            winner_group = _intent_group(winner_intent["kind"])
            to_execute.append((winner_sid, winner_intent, True, None))
            for sid, intent in ranked[1:]:
                if _intent_group(intent["kind"]) != winner_group:
                    to_execute.append(
                        (
                            sid,
                            intent,
                            True,
                            {
                                "strategy_version_id": winner_sid,
                                "strategy_name": name_by_id[winner_sid],
                                "reason": "selection_order",
                            },
                        )
                    )
                else:
                    # Same direction as winner: still execute (all strategies participate).
                    to_execute.append((sid, intent, True, None))
        else:
            for sid, intent in intents:
                to_execute.append((sid, intent, False, None))

        # Execute non-suppressed in priority order
        executable = [
            (sid, intent, conflict, suppressed)
            for sid, intent, conflict, suppressed in to_execute
            if suppressed is None
        ]
        executable.sort(key=lambda row: priority.index(row[0]) if row[0] in priority else 999)

        for sid, intent, conflict, _sup in executable:
            cash, shares, avg_cost, new_anchor, trade = _apply_intent(
                intent,
                date=trade_date,
                price=close,
                cash=cash,
                shares=shares,
                avg_cost=avg_cost,
                anchor_price=anchors.get(sid),
                initial_cash=initial_cash,
            )
            if new_anchor is not None or shares == 0:
                anchors[sid] = new_anchor
            if intent["kind"] == "range_extreme_clear" and block_reentry:
                reentry_blocked = True
            if trade is None:
                # Extreme hit while flat still blocks future entry.
                if intent["kind"] == "range_extreme_clear" and block_reentry:
                    reentry_blocked = True
                continue
            trade = {
                **trade,
                "strategy_version_id": sid,
                "strategy_name": name_by_id[sid],
                "conflict": conflict,
                "suppressed_by": None,
            }
            trades.append(trade)
            signal = _signal_from_trade(trade)
            note = signal["note"]
            note = f"{name_by_id[sid]} · {note}"
            if conflict:
                note += "（冲突日已执行）"
            if intent["kind"] == "range_extreme_clear" and block_reentry:
                note += "；此后禁止再开仓"
            signal.update(
                {
                    "note": note,
                    "strategy_version_id": sid,
                    "strategy_name": name_by_id[sid],
                    "conflict": conflict,
                    "suppressed_by": None,
                }
            )
            signal_days.append(signal)

        # Flat + extreme hit: still lock re-entry for the rest of the session.
        if range_extreme_just_hit and block_reentry:
            reentry_blocked = True

        # Record suppressed intents as signal markers (no fill)
        for sid, intent, conflict, suppressed in to_execute:
            if suppressed is None:
                continue
            kind = intent["kind"]
            label = _SIGNAL_LABELS.get(kind, kind)
            note = (
                f"{name_by_id[sid]} · {label}（冲突裁决：压制，"
                f"执行 {suppressed['strategy_name']}）"
            )
            signal_days.append(
                {
                    "date": trade_date,
                    "kind": kind,
                    "note": note,
                    "side": intent["side"],
                    "price": close,
                    "shares": None,
                    "reason": kind,
                    "strategy_version_id": sid,
                    "strategy_name": name_by_id[sid],
                    "conflict": True,
                    "suppressed_by": suppressed,
                }
            )

        equity = cash + shares * close
        equity_curve.append({"date": trade_date, "equity": equity, "position": shares > 0})
        peak_equity = max(peak_equity, equity)
        if peak_equity > 0:
            max_drawdown = max(max_drawdown, 1.0 - equity / peak_equity)

    final_close = float(in_range_bars[-1]["close"])
    final_date = str(in_range_bars[-1]["trade_date"])
    if shares > 0:
        cash += shares * final_close
        trade = {
            "date": final_date,
            "side": "sell",
            "price": final_close,
            "shares": shares,
            "reason": "liquidate",
            "details": [{"note": "end_of_range liquidation"}],
            "strategy_version_id": None,
            "strategy_name": None,
            "conflict": False,
            "suppressed_by": None,
        }
        trades.append(trade)
        signal = _signal_from_trade(trade)
        signal["note"] = "清仓（期末强平，非策略信号）"
        signal.update(
            {
                "strategy_version_id": None,
                "strategy_name": None,
                "conflict": False,
                "suppressed_by": None,
            }
        )
        signal_days.append(signal)
        shares = 0.0

    final_equity = cash
    strategy_return = final_equity / initial_cash - 1.0
    direction = "涨" if strategy_return > 0 else ("跌" if strategy_return < 0 else "平")
    buy_hold_direction = "涨" if buy_hold_return > 0 else ("跌" if buy_hold_return < 0 else "平")

    trip_stats = summarize_round_trips(trades)

    return {
        "initial_cash": initial_cash,
        "final_equity": final_equity,
        "strategy_return": strategy_return,
        "strategy_direction": direction,
        "buy_hold_return": buy_hold_return,
        "buy_hold_direction": buy_hold_direction,
        "max_drawdown": max_drawdown,
        "trade_count": len(trades),
        "round_trips": trip_stats["round_trips"],
        "win_rate": trip_stats["win_rate"],
        "payoff_ratio": trip_stats["payoff_ratio"],
        "avg_holding_days": trip_stats["avg_holding_days"],
        "avg_win_pct": trip_stats["avg_win_pct"],
        "avg_loss_pct": trip_stats["avg_loss_pct"],
        "round_trip_count": trip_stats["round_trip_count"],
        "trades": trades,
        "signal_days": signal_days,
        "equity_curve": equity_curve,
        "open_position": False,
        "first_close": first_close,
        "last_close": last_close,
        "orchestration": plan.model_dump(),
    }
