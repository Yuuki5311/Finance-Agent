"""Deterministic risk hard gates and debate bounds."""

import pytest

from finance_agent.agents.research.debate_bounds import (
    MAX_BEAR_ROUNDS,
    MAX_BULL_ROUNDS,
    append_debate_round,
    append_risk_entry,
    empty_investment_debate_state,
    empty_risk_debate_state,
)
from finance_agent.agents.research.risk_gates import CAUTIOUS_ABS_CAP, apply_risk_hard_gates


def test_high_risk_blocks_and_zeros_signal():
    gate = apply_risk_hard_gates(
        {"model_name": "research", "ticker": "600000.SH", "date": "2024-01-01", "value": 0.8},
        suitability="suitable",
        fundamental_has_high_risk=True,
        ticker="600000.SH",
    )
    assert gate["allowed"] is False
    assert "fundamental_high_risk" in gate["blocked_reasons"]
    assert gate["signal_after"]["value"] == 0.0


def test_unsuitable_blocks():
    gate = apply_risk_hard_gates(
        {"model_name": "research", "ticker": "600000.SH", "date": "2024-01-01", "value": -0.5},
        suitability="unsuitable",
        fundamental_has_high_risk=False,
        ticker="600000.SH",
    )
    assert gate["allowed"] is False
    assert gate["signal_after"]["value"] == 0.0


def test_cautious_caps_abs_value():
    gate = apply_risk_hard_gates(
        {"model_name": "research", "ticker": "600000.SH", "date": "2024-01-01", "value": 0.9},
        suitability="cautious",
        fundamental_has_high_risk=False,
        ticker="600000.SH",
    )
    assert gate["allowed"] is True
    assert gate["signal_after"]["value"] == CAUTIOUS_ABS_CAP
    assert gate["caps_applied"]


def test_st_name_blocks():
    gate = apply_risk_hard_gates(
        {"model_name": "research", "ticker": "600000.SH", "date": "2024-01-01", "value": 0.4},
        suitability="suitable",
        fundamental_has_high_risk=False,
        ticker="600000.SH",
        evidence={"industry_profile": {"股票简称": "*ST示例"}},
    )
    assert gate["allowed"] is False
    assert "st_name" in gate["blocked_reasons"]


def test_debate_round_bound():
    state = empty_investment_debate_state()
    for i in range(1, MAX_BULL_ROUNDS + 1):
        state = append_debate_round(state, side="bull", round_no=i, claims=[f"b{i}"])
    with pytest.raises(ValueError):
        append_debate_round(state, side="bull", round_no=MAX_BULL_ROUNDS + 1, claims=["x"])
    for i in range(1, MAX_BEAR_ROUNDS + 1):
        state = append_debate_round(state, side="bear", round_no=i, claims=[f"s{i}"])
    with pytest.raises(ValueError):
        append_debate_round(state, side="bear", round_no=MAX_BEAR_ROUNDS + 1, claims=["y"])


def test_risk_stance_bound():
    state = empty_risk_debate_state()
    state = append_risk_entry(state, stance="aggressive", points=["a"])
    with pytest.raises(ValueError):
        append_risk_entry(state, stance="aggressive", points=["again"])
