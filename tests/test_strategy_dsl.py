from finance_agent.strategies.dsl import StrategyRules
from finance_agent.strategies.evaluate import evaluate_strategy_fit
from finance_agent.strategies.parse_nl import heuristic_parse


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
