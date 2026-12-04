from finance_agent.strategies.backtest_multi import simulate_strategies
from finance_agent.strategies.dsl import RuleClause, RiskRules, StrategyRules
from finance_agent.strategies.orchestration import parse_orchestration


def _bar(d: str, close: float) -> dict:
    return {
        "trade_date": d,
        "open": close,
        "high": close,
        "low": close,
        "close": close,
        "volume": 1.0,
    }


def test_parse_orchestration_empty_uses_default_order():
    plan = parse_orchestration("", strategy_labels={"a": "A", "b": "B"}, default_order=["a", "b"])
    assert plan.priority == ["a", "b"]
    assert plan.conflict_policy == "selection_order"


def test_conflict_buy_vs_sell_prefers_selection_order():
    # Day1 enter; day2 -10%: A wants scale_in (buy), B wants stop_loss (sell) → conflict.
    rules_a = StrategyRules(
        entry=[RuleClause(id="e1", when="always", params={})],
        risk=RiskRules(max_position_pct=0.2),
        grid={"step_pct": 0.1, "buy_pct": 0.1, "sell_pct": 0.1},
        source_text="a",
    )
    rules_b = StrategyRules(
        entry=[RuleClause(id="e1", when="always", params={})],
        risk=RiskRules(max_position_pct=0.2, stop_loss_pct=0.05),
        source_text="b",
    )
    bars = [_bar("2024-01-01", 10.0), _bar("2024-01-02", 9.0)]
    out = simulate_strategies(
        [("a", "策略A", rules_a), ("b", "策略B", rules_b)],
        bars,
        "2024-01-01",
        "2024-01-02",
    )
    day2 = [s for s in out["signal_days"] if s["date"] == "2024-01-02"]
    executed = [s for s in day2 if not s.get("suppressed_by") and s.get("shares")]
    suppressed = [s for s in day2 if s.get("suppressed_by")]
    assert any(s.get("reason") == "scale_in" and s.get("strategy_version_id") == "a" for s in executed)
    assert any(s.get("strategy_version_id") == "b" for s in suppressed)
    assert any("冲突裁决" in str(s.get("note")) for s in suppressed)


def test_priority_b_first_takes_stop_loss():
    rules_a = StrategyRules(
        entry=[RuleClause(id="e1", when="always", params={})],
        risk=RiskRules(max_position_pct=0.2),
        grid={"step_pct": 0.1, "buy_pct": 0.1, "sell_pct": 0.1},
        source_text="a",
    )
    rules_b = StrategyRules(
        entry=[RuleClause(id="e1", when="always", params={})],
        risk=RiskRules(max_position_pct=0.2, stop_loss_pct=0.05),
        source_text="b",
    )
    bars = [_bar("2024-01-01", 10.0), _bar("2024-01-02", 9.0)]
    out = simulate_strategies(
        [("b", "策略B", rules_b), ("a", "策略A", rules_a)],
        bars,
        "2024-01-01",
        "2024-01-02",
    )
    day2_exec = [
        s
        for s in out["signal_days"]
        if s["date"] == "2024-01-02" and not s.get("suppressed_by") and s.get("shares")
    ]
    assert day2_exec
    assert day2_exec[0]["strategy_version_id"] == "b"
    assert day2_exec[0]["reason"] == "stop_loss"
