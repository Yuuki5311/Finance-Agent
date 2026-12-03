from finance_agent.strategies.dsl import RuleClause, StrategyRules
from finance_agent.strategies.evaluate import scan_strategies_in_range


def _bar(d: str, close: float) -> dict:
    return {
        "trade_date": d,
        "open": close,
        "high": close,
        "low": close,
        "close": close,
        "volume": 1.0,
    }


def test_scan_and_hit_on_middle_day_only():
    # 5 days; MA2: day3 close above ma of day2-3
    bars = [
        _bar("2024-01-01", 10),
        _bar("2024-01-02", 10),
        _bar("2024-01-03", 12),  # above ma(10,12)=11
        _bar("2024-01-04", 9),  # below
        _bar("2024-01-05", 9),
    ]
    r1 = StrategyRules(
        entry=[RuleClause(id="e1", when="close_above_ma", params={"window": 2})],
        source_text="t",
    )
    r2 = StrategyRules(
        entry=[RuleClause(id="e1", when="always", params={})],
        source_text="t",
    )
    out = scan_strategies_in_range(
        {"v1": r1, "v2": r2}, bars, start="2024-01-02", end="2024-01-05"
    )
    assert "2024-01-03" in out["hit_dates"]
    assert "2024-01-04" not in out["hit_dates"]


def test_scan_and_fails_if_one_strategy_fails():
    bars = [_bar("2024-01-01", 10), _bar("2024-01-02", 12)]
    r_ok = StrategyRules(
        entry=[RuleClause(id="e1", when="always", params={})], source_text="t"
    )
    r_fail = StrategyRules(
        entry=[RuleClause(id="e1", when="close_below_ma", params={"window": 2})],
        source_text="t",
    )
    out = scan_strategies_in_range(
        {"a": r_ok, "b": r_fail}, bars, start="2024-01-02", end="2024-01-02"
    )
    assert out["hit_dates"] == []
