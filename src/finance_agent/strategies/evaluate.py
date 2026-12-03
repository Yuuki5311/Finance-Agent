"""Deterministic strategy fit evaluation against OHLCV bars."""

from __future__ import annotations

from typing import Any

from finance_agent.strategies.dsl import RuleClause, StrategyRules


def _closes(bars: list[dict]) -> list[float]:
    return [float(b["close"]) for b in bars]


def _sma(values: list[float], window: int) -> float | None:
    if len(values) < window:
        return None
    chunk = values[-window:]
    return sum(chunk) / window


def _eval_clause(clause: RuleClause, bars: list[dict]) -> tuple[str, str]:
    """Return (status, note) where status in passed|failed|unknown."""
    if not bars:
        return "unknown", "no bars"
    closes = _closes(bars)
    last = closes[-1]
    when = clause.when
    params = clause.params

    if when == "always":
        return "passed", "always"

    if when in ("close_above_ma", "close_below_ma"):
        window = int(params.get("window", 20))
        ma = _sma(closes, window)
        if ma is None:
            return "unknown", f"need {window} bars for MA, have {len(closes)}"
        if when == "close_above_ma":
            ok = last > ma
            return ("passed" if ok else "failed"), f"close={last:.4f} ma{window}={ma:.4f}"
        ok = last < ma
        return ("passed" if ok else "failed"), f"close={last:.4f} ma{window}={ma:.4f}"

    if when == "close_up_pct_from_low":
        window = int(params.get("window", 20))
        pct = float(params.get("pct", 0.05))
        if len(bars) < window:
            return "unknown", f"need {window} bars, have {len(bars)}"
        window_bars = bars[-window:]
        low = min(float(b["low"]) for b in window_bars)
        if low <= 0:
            return "unknown", "invalid low"
        move = last / low - 1.0
        ok = move >= pct
        return ("passed" if ok else "failed"), f"up_from_low={move:.2%} threshold={pct:.2%}"

    if when == "close_down_pct_from_high":
        window = int(params.get("window", 20))
        pct = float(params.get("pct", 0.05))
        if len(bars) < window:
            return "unknown", f"need {window} bars, have {len(bars)}"
        window_bars = bars[-window:]
        high = max(float(b["high"]) for b in window_bars)
        if high <= 0:
            return "unknown", "invalid high"
        move = 1.0 - last / high
        ok = move >= pct
        return ("passed" if ok else "failed"), f"down_from_high={move:.2%} threshold={pct:.2%}"

    return "unknown", f"unsupported when={when}"


def max_entry_lookback(rules_list: list[StrategyRules]) -> int:
    windows = [20]
    for rules in rules_list:
        for clause in rules.entry:
            windows.append(int(clause.params.get("window", 20)))
    return max(windows)


def entries_passed(
    rules: StrategyRules, bars: list[dict]
) -> tuple[bool, list[dict]]:
    details = []
    ok = True
    if not rules.entry:
        return True, [{"note": "no entry clauses", "status": "passed"}]
    for clause in rules.entry:
        status, note = _eval_clause(clause, bars)
        details.append(
            {
                "id": clause.id,
                "when": clause.when,
                "status": status,
                "note": note,
            }
        )
        if status != "passed":
            ok = False
    return ok, details


def scan_strategies_in_range(
    rules_by_id: dict[str, StrategyRules],
    bars: list[dict],
    start: str,
    end: str,
) -> dict:
    hit_dates: list[str] = []
    per_day: dict[str, dict] = {}
    first_hit_notes: list[dict] = []

    for index, bar in enumerate(bars):
        trade_date = str(bar["trade_date"])
        if trade_date < start or trade_date > end:
            continue

        strategy_results = {}
        for strategy_id, rules in rules_by_id.items():
            passed, details = entries_passed(rules, bars[: index + 1])
            strategy_results[strategy_id] = {
                "passed": passed,
                "details": details,
            }
        per_day[trade_date] = strategy_results

        if all(result["passed"] for result in strategy_results.values()):
            hit_dates.append(trade_date)
            if not first_hit_notes:
                first_hit_notes = [
                    {"strategy_id": strategy_id, **detail}
                    for strategy_id, result in strategy_results.items()
                    for detail in result["details"]
                ]

    return {
        "hit_dates": hit_dates,
        "per_day": per_day,
        "first_hit_notes": first_hit_notes,
    }


def evaluate_strategy_fit(rules: StrategyRules, bars: list[dict]) -> dict[str, Any]:
    passed: list[dict] = []
    failed: list[dict] = []
    unknown: list[dict] = []

    def _bucket(kind: str, clause: RuleClause) -> None:
        status, note = _eval_clause(clause, bars)
        item = {
            "kind": kind,
            "id": clause.id,
            "when": clause.when,
            "params": clause.params,
            "status": status,
            "note": note,
        }
        if status == "passed":
            passed.append(item)
        elif status == "failed":
            failed.append(item)
        else:
            unknown.append(item)

    for c in rules.entry:
        _bucket("entry", c)
    for c in rules.exit:
        _bucket("exit", c)

    # Risk rules are documented constraints, not market conditions — mark as documented.
    risk_notes: list[str] = []
    if rules.risk.stop_loss_pct is not None:
        risk_notes.append(f"stop_loss_pct={rules.risk.stop_loss_pct}")
    if rules.risk.take_profit_pct is not None:
        risk_notes.append(f"take_profit_pct={rules.risk.take_profit_pct}")
    if rules.risk.max_position_pct is not None:
        risk_notes.append(f"max_position_pct={rules.risk.max_position_pct}")

    scored = len(passed) + len(failed)
    score = (len(passed) / scored) if scored else None

    return {
        "passed": passed,
        "failed": failed,
        "unknown": unknown,
        "score": score,
        "risk_documented": risk_notes,
        "unparsed_clauses": list(rules.unparsed_clauses),
        "horizon_days": rules.horizon_days,
        "reserved": rules.reserved.model_dump(),
        "notes": (
            "MVP evaluates entry/exit against latest bars only; "
            "reserved.target_action/weight are not produced."
        ),
    }


def format_fit_markdown(
    fit: dict[str, Any],
    *,
    bars_cite: str,
    heading_level: int = 2,
    title: str = "策略契合度",
) -> str:
    heading = "#" * heading_level
    subsection = "#" * (heading_level + 1)
    lines = [f"{heading} {title}", ""]
    score = fit.get("score")
    if score is None:
        lines.append(f"- 可评分条款不足（数据不足或仅有风控文档）。价格依据 {bars_cite}")
    else:
        lines.append(f"- 综合得分（entry/exit 可计算项）: {score:.0%} {bars_cite}")
    lines.append("")

    def _section(title: str, items: list[dict]) -> None:
        lines.append(f"{subsection} {title}")
        if not items:
            lines.append("- （无）")
        else:
            for it in items:
                lines.append(
                    f"- [{it['kind']}] `{it['when']}` {it.get('params')}: "
                    f"**{it['status']}** — {it['note']} {bars_cite}"
                )
        lines.append("")

    _section("命中", fit.get("passed") or [])
    _section("未命中", fit.get("failed") or [])
    _section("无法判定", fit.get("unknown") or [])

    risk = fit.get("risk_documented") or []
    lines.append(f"{subsection} 风控约束（文档化，本轮不自动下单）")
    if risk:
        for r in risk:
            lines.append(f"- {r}")
    else:
        lines.append("- （无）")
    lines.append("")

    unparsed = fit.get("unparsed_clauses") or []
    if unparsed:
        lines.append(f"{subsection} 未结构化条款（不参与打分）")
        for u in unparsed:
            lines.append(f"- {u}")
        lines.append("")

    lines.append(
        "_本 MVP 仅输出契合度评估；`reserved.target_action` / `target_weight` 预留，不生成买卖指令。_"
    )
    return "\n".join(lines)


def format_multi_fit_markdown(strategy_fit: dict[str, Any], *, bars_cite: str) -> str:
    and_ok = bool(strategy_fit.get("and_ok"))
    lines = [
        "## 多策略 AND 策略契合度",
        "",
        f"- AND 条件（所有策略入场条款均通过）: **{'通过' if and_ok else '未通过'}**",
        "",
    ]
    for item in strategy_fit.get("strategies") or []:
        version_id = item["strategy_version_id"]
        version_num = item.get("strategy_version")
        title = f"策略版本 `{version_id}`"
        if version_num is not None:
            title += f" (v{version_num})"
        lines.append(
            format_fit_markdown(
                item["fit"],
                bars_cite=bars_cite,
                heading_level=3,
                title=title,
            )
        )
        lines.append("")
    return "\n".join(lines).rstrip()
