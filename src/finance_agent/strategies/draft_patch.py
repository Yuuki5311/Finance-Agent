"""Constrained draft patches for strategy version promotion."""

from __future__ import annotations

import copy
import json
import logging
from typing import Any, get_args
from uuid import UUID

from finance_agent.llm.gateway import LlmRoute, complete_json
from finance_agent.strategies.attribution import build_structured_attribution
from finance_agent.strategies.dsl import RuleWhen, StrategyRules

logger = logging.getLogger(__name__)

_ALLOWED_WHEN: set[str] = set(get_args(RuleWhen))
_RISK_FIELDS = {
    "stop_loss_pct",
    "take_profit_pct",
    "max_position_pct",
    "range_extreme_ratio",
    "range_extreme_block_reentry",
}
_GRID_FIELDS = {"step_pct", "buy_pct", "sell_pct"}

_PATCH_SCHEMA = {
    "type": "object",
    "required": ["ops", "rationale", "changelog"],
    "properties": {
        "ops": {"type": "array", "items": {"type": "object"}},
        "rationale": {"type": "string"},
        "changelog": {"type": "string"},
    },
}

_ALLOWED_WHEN_LIST = ", ".join(sorted(_ALLOWED_WHEN))
_PATCH_SYSTEM = (
    "你是策略 DSL 补丁助手。只输出 ops/rationale/changelog JSON。\n"
    "ops 仅允许下列格式（字段名必须完全一致，禁止自造 op/字段/when）：\n"
    '1) {"op":"set_risk","field":"stop_loss_pct|take_profit_pct|max_position_pct|'
    'range_extreme_ratio|range_extreme_block_reentry","value":number|bool|null}\n'
    '2) {"op":"set_grid","field":"step_pct|buy_pct|sell_pct","value":number|null}\n'
    '3) {"op":"set_horizon","value":integer}\n'
    '4) {"op":"update_clause_params","section":"entry|exit","id":"已有clause.id",'
    '"params":{...}}\n'
    f'5) {{"op":"add_clause","section":"entry|exit","clause":{{"id":"新id","when":'
    f"one of [{_ALLOWED_WHEN_LIST}],"
    '"params":{...}}}}\n'
    '6) {"op":"remove_clause","section":"entry|exit","id":"已有id"}\n'
    "禁止：用 target/params 代替 field+value；禁止改不存在的 grid.max_*；"
    "禁止 when=entry_filter/ATR 等未列出类型。只做 1-5 条小步改进。"
)


def _rules_dict(rules: StrategyRules | dict) -> dict[str, Any]:
    if isinstance(rules, StrategyRules):
        return rules.model_dump(mode="json")
    return dict(rules)


def diff_summary(base: dict[str, Any], proposed: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    br = base.get("risk") or {}
    pr = proposed.get("risk") or {}
    for key in sorted(_RISK_FIELDS):
        if br.get(key) != pr.get(key):
            lines.append(f"risk.{key}: {br.get(key)} → {pr.get(key)}")
    if (base.get("entry") or []) != (proposed.get("entry") or []):
        lines.append(
            f"entry: {len(base.get('entry') or [])} 条 → {len(proposed.get('entry') or [])} 条"
        )
    if (base.get("exit") or []) != (proposed.get("exit") or []):
        lines.append(
            f"exit: {len(base.get('exit') or [])} 条 → {len(proposed.get('exit') or [])} 条"
        )
    bg = base.get("grid") or {}
    pg = proposed.get("grid") or {}
    for key in sorted(_GRID_FIELDS):
        if bg.get(key) != pg.get(key):
            lines.append(f"grid.{key}: {bg.get(key)} → {pg.get(key)}")
    if base.get("horizon_days") != proposed.get("horizon_days"):
        lines.append(
            f"horizon_days: {base.get('horizon_days')} → {proposed.get('horizon_days')}"
        )
    if not lines:
        lines.append("（无实质规则变更）")
    return lines


def normalize_llm_ops(ops: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rewrite common LLM shape mistakes into allowed ops; drop unusable ones."""
    out: list[dict[str, Any]] = []
    for raw in ops:
        op = dict(raw or {})
        kind = str(op.get("op") or "")

        # {"op":"set_risk","params":{"stop_loss_pct":0.12}} → field/value ops
        if kind == "set_risk" and "field" not in op and isinstance(op.get("params"), dict):
            for field, value in op["params"].items():
                out.append({"op": "set_risk", "field": str(field), "value": value})
            continue

        # {"op":"update_clause_params","target":"risk","params":{...}}
        target = str(op.get("target") or op.get("section") or "")
        if kind == "update_clause_params" and target in {"risk", "grid"} and isinstance(
            op.get("params"), dict
        ):
            mapped = "set_risk" if target == "risk" else "set_grid"
            for field, value in op["params"].items():
                out.append({"op": mapped, "field": str(field), "value": value})
            continue

        # {"op":"set_grid","params":{...}}
        if kind == "set_grid" and "field" not in op and isinstance(op.get("params"), dict):
            for field, value in op["params"].items():
                out.append({"op": "set_grid", "field": str(field), "value": value})
            continue

        if "section" not in op and target in {"entry", "exit"}:
            op["section"] = target
            op.pop("target", None)

        out.append(op)
    return out


def apply_patch_ops(base_rules: dict[str, Any], ops: list[dict[str, Any]]) -> dict[str, Any]:
    """Apply constrained ops; raises ValueError on invalid op."""
    out = copy.deepcopy(base_rules)
    for op in ops:
        kind = str(op.get("op") or "")
        if kind == "set_risk":
            field = str(op.get("field") or "")
            if field not in _RISK_FIELDS:
                raise ValueError(f"invalid risk field: {field}")
            value = op.get("value")
            out.setdefault("risk", {})
            if field == "range_extreme_block_reentry":
                out["risk"][field] = bool(value) if value is not None else False
            else:
                out["risk"][field] = None if value is None else float(value)
        elif kind == "set_grid":
            field = str(op.get("field") or "")
            if field not in _GRID_FIELDS:
                raise ValueError(f"invalid grid field: {field}")
            value = op.get("value")
            out.setdefault("grid", {})
            out["grid"][field] = None if value is None else float(value)
        elif kind == "set_horizon":
            out["horizon_days"] = int(op["value"])
        elif kind == "update_clause_params":
            section = str(op.get("section") or "")
            if section not in ("entry", "exit"):
                raise ValueError(f"invalid section: {section}")
            clause_id = str(op.get("id") or "")
            params = dict(op.get("params") or {})
            found = False
            for clause in out.get(section) or []:
                if clause.get("id") == clause_id:
                    clause["params"] = {**(clause.get("params") or {}), **params}
                    found = True
                    break
            if not found:
                raise ValueError(f"clause not found: {section}/{clause_id}")
        elif kind == "add_clause":
            section = str(op.get("section") or "")
            if section not in ("entry", "exit"):
                raise ValueError(f"invalid section: {section}")
            clause = dict(op.get("clause") or {})
            when = str(clause.get("when") or "")
            if when not in _ALLOWED_WHEN:
                raise ValueError(f"unsupported when: {when}")
            if not clause.get("id"):
                raise ValueError("clause.id required")
            out.setdefault(section, []).append(
                {
                    "id": str(clause["id"]),
                    "when": when,
                    "params": dict(clause.get("params") or {}),
                }
            )
        elif kind == "remove_clause":
            section = str(op.get("section") or "")
            if section not in ("entry", "exit"):
                raise ValueError(f"invalid section: {section}")
            clause_id = str(op.get("id") or "")
            before = list(out.get(section) or [])
            out[section] = [c for c in before if c.get("id") != clause_id]
            if len(out[section]) == len(before):
                raise ValueError(f"clause not found: {section}/{clause_id}")
        else:
            raise ValueError(f"unsupported op: {kind}")
    # Validate via DSL
    return StrategyRules.model_validate(out).model_dump(mode="json")


def apply_patch_ops_soft(
    base_rules: dict[str, Any], ops: list[dict[str, Any]]
) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    """Apply ops one-by-one; skip invalid ops. Returns (rules, applied, errors)."""
    current = copy.deepcopy(base_rules)
    applied: list[dict[str, Any]] = []
    errors: list[str] = []
    for op in ops:
        try:
            current = apply_patch_ops(current, [op])
            applied.append(op)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{op}: {exc}")
    return current, applied, errors


def heuristic_patch_ops(rules: StrategyRules, attribution: dict[str, Any]) -> list[dict[str, Any]]:
    ops: list[dict[str, Any]] = []
    codes = {d.get("code") for d in (attribution.get("drivers") or [])}
    risk = rules.risk
    if "deep_drawdown" in codes or "low_win_rate" in codes:
        current = risk.stop_loss_pct
        target = 0.05 if current is None else max(0.02, min(0.15, float(current) * 0.8))
        if current != target:
            ops.append({"op": "set_risk", "field": "stop_loss_pct", "value": target})
    if "no_trades" in codes and rules.entry:
        clause = rules.entry[0]
        params = dict(clause.params)
        if clause.when in ("close_above_ma", "close_below_ma") and "window" in params:
            params["window"] = max(2, int(params["window"]) - 5)
            ops.append(
                {
                    "op": "update_clause_params",
                    "section": "entry",
                    "id": clause.id,
                    "params": params,
                }
            )
        elif clause.when in ("close_up_pct_from_low", "close_down_pct_from_high"):
            pct = float(params.get("pct", 0.05))
            params["pct"] = max(0.01, min(1.0, pct * 0.8))
            ops.append(
                {
                    "op": "update_clause_params",
                    "section": "entry",
                    "id": clause.id,
                    "params": params,
                }
            )
    if "high_turnover" in codes and risk.take_profit_pct is None:
        ops.append({"op": "set_risk", "field": "take_profit_pct", "value": 0.12})
    if not ops and risk.stop_loss_pct is None:
        ops.append({"op": "set_risk", "field": "stop_loss_pct", "value": 0.08})
    return ops


async def generate_draft_patch(
    *,
    job_id: UUID,
    strategy_id: UUID,
    base_version_id: UUID,
    rules: StrategyRules,
    metrics: dict[str, Any],
    critique: dict[str, Any],
    ticker: str,
    start: str,
    end: str,
    signal_days: list[dict] | None = None,
    round_trips: list[dict] | None = None,
    eval_set_id: str = "default_v1",
) -> dict[str, Any]:
    attribution = build_structured_attribution(
        metrics=metrics,
        rules=rules,
        critique=critique,
        ticker=ticker,
        start=start,
        end=end,
        signal_days=signal_days,
        round_trips=round_trips,
    )
    base = _rules_dict(rules)
    ops: list[dict[str, Any]] = []
    rationale = ""
    changelog = ""
    source = "heuristic"
    skipped_errors: list[str] = []
    try:
        raw = await complete_json(
            LlmRoute.coder,
            _PATCH_SYSTEM,
            (
                f"attribution={json.dumps(attribution, ensure_ascii=False)}\n"
                f"rules={json.dumps(base, ensure_ascii=False)}\n"
                "给出 1-5 条符合格式的 ops。"
            ),
            "strategy_draft_patch",
            _PATCH_SCHEMA,
            job_id=job_id,
            feature="归因升版",
        )
        ops = normalize_llm_ops(list(raw.get("ops") or []))
        rationale = str(raw.get("rationale") or "")
        changelog = str(raw.get("changelog") or "")
        source = "llm"
    except Exception as exc:  # noqa: BLE001
        logger.info("draft patch LLM unavailable (%s); heuristic", exc)

    if not ops:
        ops = heuristic_patch_ops(rules, attribution)
        rationale = rationale or "基于归因驱动的启发式小步风控/入场调整"
        changelog = changelog or "归因升版：启发式微调"
        source = "heuristic" if source != "llm" else "llm+heuristic_fallback"

    patch_failed = False
    patch_error = None
    proposed, applied, skipped_errors = apply_patch_ops_soft(base, ops)
    if applied:
        ops = applied
        if skipped_errors and source.startswith("llm"):
            source = "llm_partial"
            rationale = (rationale or "LLM 补丁部分生效") + (
                f"（已跳过 {len(skipped_errors)} 条非法 op）"
            )
    else:
        logger.info("LLM/heuristic ops invalid (%s); retry heuristic only", skipped_errors)
        ops = heuristic_patch_ops(rules, attribution)
        try:
            proposed = apply_patch_ops(base, ops)
            source = "heuristic"
            rationale = "LLM 补丁校验失败，已回退启发式调整"
            changelog = changelog or "归因升版：启发式回退"
            patch_error = "; ".join(skipped_errors[:5]) if skipped_errors else None
        except Exception as exc2:  # noqa: BLE001
            proposed = base
            patch_failed = True
            patch_error = f"{type(exc2).__name__}: {exc2}"
            ops = []
            source = "failed"

    return {
        "attribution": attribution,
        "draft_patch": {
            "status": "pending" if not patch_failed else "patch_failed",
            "base_strategy_version_id": str(base_version_id),
            "strategy_id": str(strategy_id),
            "base_rules_json": base,
            "proposed_rules_json": proposed,
            "ops": ops,
            "diff_summary": diff_summary(base, proposed),
            "rationale": rationale,
            "changelog": changelog or "归因升版",
            "source_job_id": str(job_id),
            "source": source,
            "patch_error": patch_error,
            "skipped_ops": skipped_errors[:8] or None,
        },
        "eval_set_id": eval_set_id,
    }
