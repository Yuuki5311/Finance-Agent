"""Constrained draft patch merge + attribution."""

import pytest

from finance_agent.strategies.attribution import build_structured_attribution
from finance_agent.strategies.draft_patch import (
    apply_patch_ops,
    apply_patch_ops_soft,
    diff_summary,
    heuristic_patch_ops,
    normalize_llm_ops,
)
from finance_agent.strategies.dsl import StrategyRules
from finance_agent.strategies.eval_set import load_eval_set


def _basic_rules(**kwargs) -> StrategyRules:
    data = {
        "schema_version": 1,
        "entry": [{"id": "e1", "when": "close_above_ma", "params": {"window": 20}}],
        "exit": [],
        "risk": {},
        "source_text": "ma20",
    }
    data.update(kwargs)
    return StrategyRules.model_validate(data)


def test_apply_set_risk_and_validate():
    base = _basic_rules().model_dump(mode="json")
    out = apply_patch_ops(base, [{"op": "set_risk", "field": "stop_loss_pct", "value": 0.08}])
    assert out["risk"]["stop_loss_pct"] == 0.08
    StrategyRules.model_validate(out)


def test_invalid_op_raises():
    base = _basic_rules().model_dump(mode="json")
    with pytest.raises(ValueError):
        apply_patch_ops(base, [{"op": "drop_table"}])


def test_diff_summary_lists_risk_change():
    base = _basic_rules().model_dump(mode="json")
    proposed = apply_patch_ops(base, [{"op": "set_risk", "field": "stop_loss_pct", "value": 0.05}])
    summary = diff_summary(base, proposed)
    assert any("stop_loss_pct" in s for s in summary)


def test_heuristic_adds_stop_when_missing():
    rules = _basic_rules()
    attr = build_structured_attribution(
        metrics={
            "strategy_return": -0.1,
            "buy_hold_return": 0.05,
            "max_drawdown": -0.2,
            "trade_count": 5,
            "win_rate": 0.3,
        },
        rules=rules,
        critique={"worth_iterating": True},
        ticker="600000.SH",
        start="2024-01-01",
        end="2024-06-01",
    )
    ops = heuristic_patch_ops(rules, attr)
    assert ops
    out = apply_patch_ops(rules.model_dump(mode="json"), ops)
    StrategyRules.model_validate(out)


def test_normalize_llm_ops_rewrites_params_shape():
    raw = [
        {"op": "set_risk", "params": {"stop_loss_pct": 0.12}},
        {
            "op": "update_clause_params",
            "target": "grid",
            "params": {"step_pct": 0.08, "max_add_times": 3},
        },
        {
            "op": "add_clause",
            "clause": {"id": "e2", "when": "entry_filter", "params": {}},
        },
    ]
    normalized = normalize_llm_ops(raw)
    assert {"op": "set_risk", "field": "stop_loss_pct", "value": 0.12} in normalized
    assert {"op": "set_grid", "field": "step_pct", "value": 0.08} in normalized
    proposed, applied, errors = apply_patch_ops_soft(
        _basic_rules().model_dump(mode="json"), normalized
    )
    assert proposed["risk"]["stop_loss_pct"] == 0.12
    assert any(a.get("field") == "step_pct" for a in applied)
    assert errors  # entry_filter / max_add_times skipped


def test_load_default_eval_set():
    eset = load_eval_set("default_v1")
    assert eset.id == "default_v1"
    assert len(eset.cases) >= 3
