"""Risk debate node + hard gates wiring."""

from __future__ import annotations

import json
import logging
from uuid import UUID

from finance_agent.agents.research.debate_bounds import (
    RISK_STANCES,
    append_risk_entry,
    empty_risk_debate_state,
)
from finance_agent.agents.research.risk_gates import apply_risk_hard_gates
from finance_agent.agents.research.state import ResearchState
from finance_agent.llm.gateway import LlmRoute, complete_json

logger = logging.getLogger(__name__)

_RISK_SCHEMA = {
    "type": "object",
    "required": ["points"],
    "properties": {
        "points": {"type": "array", "items": {"type": "string"}},
        "cites": {"type": "array", "items": {"type": "string"}},
    },
}


def _template_risk_points(stance: str, evidence: dict, plan: dict) -> list[str]:
    highs = list(evidence.get("fundamental_high_risk_titles") or [])
    if stance == "aggressive":
        return [
            "若催化兑现可适度提高关注度，但仍受门禁约束",
            *(f"需消化：{t}" for t in highs[:1]),
        ][:3]
    if stance == "conservative":
        return [
            "优先规避报表与流动性风险",
            *(f"高风险：{t}" for t in highs[:2]),
            "仓位与介入节奏应偏保守",
        ][:4]
    return [
        "维持中性：多空证据并存",
        str(plan.get("summary") or "等待更多验证"),
        *(f"关注：{t}" for t in highs[:1]),
    ][:3]


async def risk_debate(state: ResearchState) -> dict:
    job_id = UUID(state["job_id"])
    evidence = dict(state.get("evidence") or {})
    plan = dict(state.get("investment_plan") or {})
    signal = dict(state.get("signal") or {})
    debate = empty_risk_debate_state()

    for stance in RISK_STANCES:
        try:
            raw = await complete_json(
                LlmRoute.reasoner,
                (
                    f"你是 A 股风险委员会的{stance}立场委员。"
                    "只发表本立场一轮短论；不得要求撤销硬门禁；不得编造数字。"
                ),
                (
                    f"stance={stance}\n"
                    f"signal={json.dumps(signal, ensure_ascii=False)}\n"
                    f"plan={json.dumps({k: plan.get(k) for k in ('stance', 'conviction', 'summary', 'key_risks')}, ensure_ascii=False)}\n"
                    f"high_risks={json.dumps(evidence.get('fundamental_high_risk_titles') or [], ensure_ascii=False)}"
                ),
                f"risk_debate_{stance}",
                _RISK_SCHEMA,
                job_id=job_id,
                feature="风险辩论",
            )
            points = [str(x) for x in (raw.get("points") or [])][:5]
            cites = [str(x) for x in (raw.get("cites") or [])][:5]
        except Exception as exc:  # noqa: BLE001
            logger.info("Risk debate %s LLM unavailable (%s); template", stance, exc)
            points = _template_risk_points(stance, evidence, plan)
            cites = []
        debate = append_risk_entry(debate, stance=stance, points=points, cites=cites)

    return {"risk_debate_state": debate}


async def risk_hard_gates(state: ResearchState) -> dict:
    signal = dict(state.get("signal") or {})
    scorecard = dict(state.get("scorecard") or {})
    evidence = dict(state.get("evidence") or {})
    gate = apply_risk_hard_gates(
        signal,
        suitability=str(scorecard.get("suitability") or ""),
        fundamental_has_high_risk=bool(evidence.get("fundamental_has_high_risk")),
        ticker=state["ticker"],
        evidence=evidence,
    )
    # Persist gated signal as the canonical signal
    return {"risk_gate": gate, "signal": gate["signal_after"]}
