from finance_agent.strategies.dsl import RuleClause, RiskRules, StrategyRules
from finance_agent.strategies.evaluate import _eval_clause, evaluate_strategy_fit
from finance_agent.strategies.parse_nl import heuristic_parse
from finance_agent.strategies.backtest import simulate_strategy


def test_heuristic_parse_ma_stop_position():
    text = "站上20日均线买入，跌破20日均线卖出，止损8%，单票仓位不超过20%"
    rules = heuristic_parse(text)
    assert rules.entry and rules.entry[0].when == "close_above_ma"
    assert rules.entry[0].params["window"] == 20
    assert rules.exit and rules.exit[0].when == "close_below_ma"
    assert rules.risk.stop_loss_pct == 0.08
    assert rules.risk.max_position_pct == 0.2
    assert rules.source_text == text


def test_heuristic_parse_associates_pct_with_nearest_risk_keyword():
    rules = heuristic_parse("止盈20%，止损8%")
    assert rules.risk.take_profit_pct == 0.2
    assert rules.risk.stop_loss_pct == 0.08


def test_heuristic_parse_keeps_out_of_range_pct_unparsed():
    rules = heuristic_parse("止损150%")
    assert rules.risk.stop_loss_pct is None
    assert rules.unparsed_clauses == ["止损150%"]
    StrategyRules.model_validate(rules.model_dump())


def test_heuristic_unparsed_only():
    rules = heuristic_parse("根据板块轮动和情绪择时")
    assert rules.unparsed_clauses
    StrategyRules.model_validate(rules.model_dump())


def test_evaluate_close_above_ma():
    rules = heuristic_parse("站上5日均线买入")
    # rising closes so last > MA5
    bars = [
        {"trade_date": f"2024-01-{i:02d}", "open": 10, "high": 11, "low": 9, "close": 10.0 + i, "volume": 1}
        for i in range(1, 8)
    ]
    fit = evaluate_strategy_fit(rules, bars)
    assert fit["passed"]
    assert fit["score"] == 1.0


def test_evaluate_unknown_when_insufficient_bars():
    rules = heuristic_parse("站上60日均线买入")
    bars = [
        {"trade_date": "2024-01-02", "open": 10, "high": 11, "low": 9, "close": 10.0, "volume": 1},
        {"trade_date": "2024-01-03", "open": 10, "high": 11, "low": 9, "close": 11.0, "volume": 1},
    ]
    fit = evaluate_strategy_fit(rules, bars)
    assert fit["unknown"]
    assert fit["score"] is None


def test_heuristic_parse_dual_ma_cross_and_profit_take():
    text = "在五日线与十日线向上走且第一次相交时买入，若盈利达到百分之五十就清仓，停止策略"
    rules = heuristic_parse(text)
    assert rules.entry[0].when == "ma_cross_up"
    assert rules.entry[0].params["short_window"] == 5
    assert rules.entry[0].params["long_window"] == 10
    assert rules.risk.take_profit_pct == 0.5


def test_heuristic_parse_grid_scale_strategy():
    text = (
        "在五日线与十日线向上走且第一次相交时买入百分之二十的仓位，"
        "之后每涨十个点卖出百分之十，每跌十个点就买百分之十，"
        "若盈利达到百分之五十就清仓"
    )
    rules = heuristic_parse(text)
    assert rules.entry[0].when == "ma_cross_up"
    assert rules.risk.max_position_pct == 0.2
    assert rules.risk.take_profit_pct == 0.5
    assert rules.grid.step_pct == 0.1
    assert rules.grid.sell_pct == 0.1
    assert rules.grid.buy_pct == 0.1


def test_backtest_grid_scales_partial_and_clears_at_50pct():
    # Day1 entry always @10; day2 +10% scale-out; day3 -10% from anchor scale-in;
    # later +50% from avg cost full clear.
    bars = [
        {"trade_date": "2024-01-01", "open": 10, "high": 10, "low": 10, "close": 10, "volume": 1},
        {"trade_date": "2024-01-02", "open": 11, "high": 11, "low": 11, "close": 11, "volume": 1},
        {"trade_date": "2024-01-03", "open": 9.9, "high": 9.9, "low": 9.9, "close": 9.9, "volume": 1},
        {"trade_date": "2024-01-04", "open": 16, "high": 16, "low": 16, "close": 16, "volume": 1},
    ]
    rules = StrategyRules(
        entry=[RuleClause(id="e1", when="always", params={})],
        risk=RiskRules(max_position_pct=0.2, take_profit_pct=0.5),
        grid={"step_pct": 0.1, "buy_pct": 0.1, "sell_pct": 0.1},
        source_text="grid",
    )
    out = simulate_strategy(rules, bars, "2024-01-01", "2024-01-04", initial_cash=1_000_000)
    reasons = [t["reason"] for t in out["trades"]]
    assert reasons[0] == "entry"
    assert "scale_out" in reasons
    assert "scale_in" in reasons
    assert "take_profit" in reasons
    # entry uses 20% capital
    assert abs(out["trades"][0]["shares"] * 10 - 200_000) < 1e-6


def test_eval_ma_cross_up_on_first_cross_day():
    # Flat then bounce: first golden cross is on the first up bar after 10 flats.
    closes = [10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 11]
    bars = [
        {
            "trade_date": f"2024-01-{i+1:02d}",
            "open": c,
            "high": c,
            "low": c,
            "close": c,
            "volume": 1,
        }
        for i, c in enumerate(closes)
    ]
    clause = RuleClause(
        id="e1",
        when="ma_cross_up",
        params={"short_window": 5, "long_window": 10},
    )
    status, _ = _eval_clause(clause, bars)
    assert status == "passed"
    status_prev, _ = _eval_clause(clause, bars[:-1])
    assert status_prev != "passed"


def test_backtest_take_profit_sells_before_end():
    bars = [
        {
            "trade_date": f"2024-01-{d:02d}",
            "open": p,
            "high": p,
            "low": p,
            "close": p,
            "volume": 1,
        }
        for d, p in [(1, 10.0), (2, 10.0), (3, 16.0)]
    ]
    rules = StrategyRules(
        entry=[RuleClause(id="e1", when="always", params={})],
        exit=[],
        risk=RiskRules(take_profit_pct=0.5),
        source_text="tp",
    )
    out = simulate_strategy(rules, bars, "2024-01-01", "2024-01-03")
    reasons = [t["reason"] for t in out["trades"]]
    assert "take_profit" in reasons
    assert reasons[-1] != "liquidate" or out["trades"][-2]["reason"] == "take_profit"
