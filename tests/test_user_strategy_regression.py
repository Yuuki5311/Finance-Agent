"""Regression: user's dual-MA + grid + 1.75x extreme strategy must parse & execute."""

from finance_agent.strategies.backtest import simulate_strategy
from finance_agent.strategies.dsl import RuleClause, RiskRules, StrategyRules
from finance_agent.strategies.parse_nl import (
    assert_parse_coverage,
    heuristic_parse,
    refresh_rules_from_source,
)

USER_TEXT = (
    "1.在五日线，十日线向上，且五日线自下而上穿过十日线时建仓买入两成仓位 "
    "2.建仓后，每涨十个点减仓百分之十，跌十个点加仓百分之十，"
    "如果通过减仓实现清仓的效果，则需要达到条件1才能再次建仓 "
    "3.如果在时间区间内，最高价是最低价的1.75倍，则直接清仓，并不再建仓"
)


def test_heuristic_parses_user_strategy_completely():
    rules = heuristic_parse(USER_TEXT)
    assert_parse_coverage(USER_TEXT, rules)
    assert rules.entry[0].when == "ma_cross_up"
    assert rules.entry[0].params["short_window"] == 5
    assert rules.entry[0].params["long_window"] == 10
    assert rules.entry[0].params.get("require_rising") is True
    assert rules.risk.max_position_pct == 0.2
    assert rules.grid.enabled
    assert rules.grid.step_pct == 0.1
    assert rules.grid.buy_pct == 0.1
    assert rules.grid.sell_pct == 0.1
    assert rules.risk.range_extreme_ratio == 1.75
    assert rules.risk.range_extreme_block_reentry is True
    # Must not fall back to MA20 state rules
    assert not any(
        c.when in {"close_above_ma", "close_below_ma"} for c in rules.entry + rules.exit
    )


def test_refresh_overrides_stale_ma20_save():
    stale = StrategyRules(
        entry=[RuleClause(id="e1", when="close_above_ma", params={"window": 20})],
        exit=[RuleClause(id="x1", when="close_below_ma", params={"window": 20})],
        source_text=USER_TEXT,
    )
    rules, refreshed = refresh_rules_from_source(stale)
    assert refreshed is True
    assert rules.entry[0].when == "ma_cross_up"
    assert rules.risk.range_extreme_ratio == 1.75
    assert rules.grid.enabled


def test_range_extreme_clears_and_blocks_reentry():
    bars = [
        {"trade_date": "2024-01-01", "open": 10, "high": 10, "low": 10, "close": 10, "volume": 1},
        {"trade_date": "2024-01-02", "open": 10, "high": 10, "low": 10, "close": 10, "volume": 1},
        {"trade_date": "2024-01-03", "open": 10, "high": 10, "low": 10, "close": 10, "volume": 1},
        # Extreme: high/low = 18/10 = 1.8 >= 1.75
        {"trade_date": "2024-01-04", "open": 18, "high": 18, "low": 10, "close": 17, "volume": 1},
        # Would be entry day if not blocked
        {"trade_date": "2024-01-05", "open": 17, "high": 17, "low": 17, "close": 17, "volume": 1},
    ]
    rules = StrategyRules(
        entry=[RuleClause(id="e1", when="always", params={})],
        risk=RiskRules(
            max_position_pct=0.2,
            range_extreme_ratio=1.75,
            range_extreme_block_reentry=True,
        ),
        source_text="extreme",
    )
    out = simulate_strategy(rules, bars, "2024-01-01", "2024-01-05", initial_cash=1_000_000)
    reasons = [t["reason"] for t in out["trades"]]
    assert "entry" in reasons
    assert "range_extreme_clear" in reasons
    # After clear, no further entry despite always
    assert reasons.count("entry") == 1
    assert out["open_position"] is False
