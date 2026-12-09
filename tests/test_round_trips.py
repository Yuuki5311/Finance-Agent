import pytest

from finance_agent.strategies.round_trips import summarize_round_trips


def test_summarize_win_rate_payoff_and_holding_days():
    trades = [
        {"date": "2024-01-02", "side": "buy", "price": 10.0, "shares": 100, "reason": "entry"},
        {"date": "2024-01-12", "side": "sell", "price": 12.0, "shares": 100, "reason": "exit"},
        {"date": "2024-02-01", "side": "buy", "price": 10.0, "shares": 100, "reason": "entry"},
        {"date": "2024-02-06", "side": "sell", "price": 9.0, "shares": 100, "reason": "stop_loss"},
    ]
    out = summarize_round_trips(trades)
    assert out["round_trip_count"] == 2
    assert out["win_rate"] == 0.5
    assert out["payoff_ratio"] == pytest.approx(2.0)  # +20% / 10%
    assert out["avg_holding_days"] == 7.5  # 10 and 5
    assert out["round_trips"][0]["holding_days"] == 10
