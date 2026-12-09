"""Bounded bull/bear debate and research manager."""

from __future__ import annotations

import json
import logging
from uuid import UUID

from finance_agent.agents.research.debate_bounds import (
    MAX_BEAR_ROUNDS,
    MAX_BULL_ROUNDS,
    append_debate_round,
    empty_investment_debate_state,
)
from finance_agent.agents.research.state import ResearchState
from finance_agent.llm.gateway import LlmRoute, complete_json

logger = logging.getLogger(__name__)

_ROUND_SCHEMA = {
    "type": "object",
    "required": ["claims", "rebuttals"],
    "properties": {
        "claims": {"type": "array", "items": {"type": "string"}},
        "rebuttals": {"type": "array", "items": {"type": "string"}},
        "cites": {"type": "array", "items": {"type": "string"}},
    },
}

_PLAN_SCHEMA = {
    "type": "object",
    "required": ["stance", "conviction", "summary", "bull_points", "bear_points", "key_risks"],
    "properties": {
        "stance": {"type": "string"},
        "conviction": {"type": "number"},
        "summary": {"type": "string"},
        "bull_points": {"type": "array", "items": {"type": "string"}},
        "bear_points": {"type": "array", "items": {"type": "string"}},
        "key_risks": {"type": "array", "items": {"type": "string"}},
        "catalysts": {"type": "array", "items": {"type": "string"}},
        "horizon_note": {"type": "string"},
    },
}


def _views_payload(state: ResearchState) -> dict:
    return dict(state.get("view_reports") or {})


async def _one_side_round(
    *,
    job_id: UUID,
    side: str,
    round_no: int,
    views: dict,
    prior_rounds: list[dict],
    evidence: dict,
) -> dict:
    try:
        raw = await complete_json(
            LlmRoute.reasoner,
            (
                f"你是 A 股研究{'多头' if side == 'bull' else '空头'}辩手。"
                f"本轮为第 {round_no}/{MAX_BULL_ROUNDS if side == 'bull' else MAX_BEAR_ROUNDS} 轮，必须有界。"
                "只依据多视角报告与证据，禁止编造数字。"
            ),
            (
                f"side={side} round={round_no}\n"
                f"view_reports={json.dumps(views, ensure_ascii=False)}\n"
                f"prior_rounds={json.dumps(prior_rounds, ensure_ascii=False)}\n"
                f"locked_high_risks={json.dumps(evidence.get('fundamental_high_risk_titles') or [], ensure_ascii=False)}\n"
                "输出 claims/rebuttals（各 2-4 条中文要点）。"
            ),
            f"bull_bear_{side}_r{round_no}",
            _ROUND_SCHEMA,
            job_id=job_id,
            feature="有界多空辩论",
        )
        return {
            "claims": [str(x) for x in (raw.get("claims") or [])][:5],
            "rebuttals": [str(x) for x in (raw.get("rebuttals") or [])][:5],
            "cites": [str(x) for x in (raw.get("cites") or [])][:6],
        }
    except Exception as exc:  # noqa: BLE001
        logger.info("Debate %s r%s LLM unavailable (%s); template", side, round_no, exc)
        if side == "bull":
            claims = list(evidence.get("fundamental_strength_titles") or [])[:3] or [
                "价格与公开信息仍有可跟踪性"
            ]
            for view in views.values():
                claims.extend(list(view.get("bullish_factors") or [])[:1])
            rebuttals = ["需正视空方指出的数据滞后与不确定性"]
        else:
            claims = list(evidence.get("fundamental_weakness_titles") or [])[:3] or [
                "信息完整度与执行风险仍在"
            ]
            claims += [
                f"高风险：{t}" for t in (evidence.get("fundamental_high_risk_titles") or [])[:2]
            ]
            for view in views.values():
                claims.extend(list(view.get("bearish_factors") or [])[:1])
            rebuttals = ["多头优势需经风险门禁复核"]
        return {"claims": [str(c) for c in claims][:5], "rebuttals": rebuttals, "cites": []}


async def bull_bear_debate(state: ResearchState) -> dict:
    job_id = UUID(state["job_id"])
    views = _views_payload(state)
    evidence = dict(state.get("evidence") or {})
    debate = empty_investment_debate_state()

    # Bounded alternating: bull1, bear1, bull2, bear2
    for round_no in range(1, MAX_BULL_ROUNDS + 1):
        bull = await _one_side_round(
            job_id=job_id,
            side="bull",
            round_no=round_no,
            views=views,
            prior_rounds=list(debate.get("rounds") or []),
            evidence=evidence,
        )
        debate = append_debate_round(
            debate,
            side="bull",
            round_no=round_no,
            claims=bull["claims"],
            rebuttals=bull["rebuttals"],
            cites=bull.get("cites"),
        )
        bear = await _one_side_round(
            job_id=job_id,
            side="bear",
            round_no=round_no,
            views=views,
            prior_rounds=list(debate.get("rounds") or []),
            evidence=evidence,
        )
        debate = append_debate_round(
            debate,
            side="bear",
            round_no=round_no,
            claims=bear["claims"],
            rebuttals=bear["rebuttals"],
            cites=bear.get("cites"),
        )

    return {"investment_debate_state": debate}


def _template_plan(state: ResearchState) -> dict:
    scorecard = dict(state.get("scorecard") or {})
    evidence = dict(state.get("evidence") or {})
    suit = scorecard.get("suitability") or "cautious"
    stance = {
        "suitable": "lean_bull",
        "cautious": "neutral",
        "unsuitable": "lean_bear",
    }.get(suit, "neutral")
    conv = {"lean_bull": 0.45, "neutral": 0.0, "lean_bear": -0.45}.get(stance, 0.0)
    if evidence.get("fundamental_has_high_risk"):
        stance = "lean_bear"
        conv = -0.2
    return {
        "stance": stance,
        "conviction": conv,
        "summary": "基于多视角与有界辩论的规则化裁决（模板）",
        "bull_points": list(evidence.get("fundamental_strength_titles") or [])[:4]
        or ["信息可追溯"],
        "bear_points": list(evidence.get("fundamental_weakness_titles") or [])[:4]
        or ["数据与执行不确定性"],
        "key_risks": [
            f"【高风险】{t}" for t in (evidence.get("fundamental_high_risk_titles") or [])
        ]
        or ["业绩与估值波动"],
        "catalysts": ["后续财报与行业景气验证"],
        "horizon_note": str(scorecard.get("horizon") or "mixed"),
        "source": "template",
    }


async def research_manager(state: ResearchState) -> dict:
    job_id = UUID(state["job_id"])
    scorecard = dict(state.get("scorecard") or {})
    try:
        raw = await complete_json(
            LlmRoute.reasoner,
            (
                "你是 Research Manager。根据多视角与有界多空辩论做裁决，"
                "输出投资计划 JSON。不得否认已锁定高风险；不得输出具体未引用数字。"
                "conviction ∈ [-1,1]。stance 取 lean_bull|neutral|lean_bear。"
            ),
            (
                f"scorecard={json.dumps(scorecard, ensure_ascii=False)}\n"
                f"views={json.dumps(state.get('view_reports') or {}, ensure_ascii=False)}\n"
                f"debate={json.dumps(state.get('investment_debate_state') or {}, ensure_ascii=False)}\n"
                f"high_risks={json.dumps((state.get('evidence') or {}).get('fundamental_high_risk_titles') or [], ensure_ascii=False)}"
            ),
            "research_manager_plan",
            _PLAN_SCHEMA,
            job_id=job_id,
            feature="研究裁决",
        )
        conv = float(raw.get("conviction") or 0.0)
        conv = max(-1.0, min(1.0, conv))
        plan = {
            "stance": str(raw.get("stance") or "neutral"),
            "conviction": conv,
            "summary": str(raw.get("summary") or ""),
            "bull_points": [str(x) for x in (raw.get("bull_points") or [])][:5],
            "bear_points": [str(x) for x in (raw.get("bear_points") or [])][:5],
            "key_risks": [str(x) for x in (raw.get("key_risks") or [])][:6],
            "catalysts": [str(x) for x in (raw.get("catalysts") or [])][:5],
            "horizon_note": str(raw.get("horizon_note") or ""),
            "source": "llm",
        }
    except Exception as exc:  # noqa: BLE001
        logger.info("Research manager LLM unavailable (%s); template", exc)
        plan = _template_plan(state)
    return {"investment_plan": plan}
