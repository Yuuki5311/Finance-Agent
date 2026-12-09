from finance_agent.agents.strategy_backtest import normalize_job_ticker
from finance_agent.strategies.backtest import simulate_strategy
from finance_agent.strategies.dsl import RiskRules, RuleClause, StrategyRules


def test_normalize_job_ticker_corrects_wrong_exchange_suffix():
    assert normalize_job_ticker("002351.SH") == "002351.SZ"
    assert normalize_job_ticker("600000.SZ") == "600000.SH"
    assert normalize_job_ticker("600000") == "600000.SH"


def _bar(d: str, close: float) -> dict:
    return {
        "trade_date": d,
        "open": close,
        "high": close,
        "low": close,
        "close": close,
        "volume": 1.0,
    }


def test_simulate_always_entry_holds_and_goes_up():
    bars = [_bar("2024-01-02", 10.0), _bar("2024-01-03", 11.0), _bar("2024-01-04", 12.0)]
    rules = StrategyRules(
        entry=[RuleClause(id="e1", when="always", params={})],
        exit=[],
        risk=RiskRules(),
        source_text="always",
    )
    out = simulate_strategy(rules, bars, "2024-01-02", "2024-01-04")
    assert out["trade_count"] >= 2
    assert out["trades"][0]["side"] == "buy"
    assert out["trades"][-1]["reason"] == "liquidate"
    assert "清仓" in out["signal_days"][-1]["note"]
    assert out["open_position"] is False
    assert out["round_trips"]
    assert out["win_rate"] is not None
    assert out["avg_holding_days"] is not None
    assert out["strategy_direction"] == "涨"
    assert out["strategy_return"] > 0


def test_simulate_exit_on_close_below_ma():
    # rising then falling through MA2
    bars = [
        _bar("2024-01-01", 10),
        _bar("2024-01-02", 12),
        _bar("2024-01-03", 13),
        _bar("2024-01-04", 10),
    ]
    rules = StrategyRules(
        entry=[RuleClause(id="e1", when="close_above_ma", params={"window": 2})],
        exit=[RuleClause(id="x1", when="close_below_ma", params={"window": 2})],
        source_text="ma",
    )
    out = simulate_strategy(rules, bars, "2024-01-02", "2024-01-04")
    sides = [t["side"] for t in out["trades"]]
    assert "buy" in sides
    assert "sell" in sides
    notes = [s["note"] for s in out["signal_days"]]
    assert any(n.startswith("买入") for n in notes)
    assert any(n.startswith("卖出") for n in notes)
