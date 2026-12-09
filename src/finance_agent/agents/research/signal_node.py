"""Deterministic Signal aggregation from research manager plan + scorecard."""

from __future__ import annotations

from finance_agent.agents.research.state import ResearchState
from finance_agent.signals.models import Signal, SourceRef


def _stance_to_value(stance: str, conviction: float) -> float:
    base = {
        "lean_bull": 0.35,
        "neutral": 0.0,
        "lean_bear": -0.35,
    }.get(stance, 0.0)
    blended = 0.5 * base + 0.5 * conviction
    return max(-1.0, min(1.0, blended))


async def signal_aggregate(state: ResearchState) -> dict:
    plan = dict(state.get("investment_plan") or {})
    scorecard = dict(state.get("scorecard") or {})
    ticker = state["ticker"]
    as_of = state["as_of"]
    sources: list[SourceRef] = []
    for item in state.get("sources") or []:
        if isinstance(item, SourceRef):
            sources.append(item)
            continue
        if isinstance(item, dict):
            try:
                sources.append(SourceRef.model_validate(item))
            except Exception:  # noqa: BLE001
                continue
    value = _stance_to_value(str(plan.get("stance") or "neutral"), float(plan.get("conviction") or 0.0))
    # Soft tilt from scorecard before hard gates
    suit = scorecard.get("suitability")
    if suit == "unsuitable":
        value = min(value, -0.2)
    elif suit == "suitable":
        value = max(value, 0.1) if value >= 0 else value

    components = {
        "manager_conviction": float(plan.get("conviction") or 0.0),
        "scorecard_score": float(scorecard.get("score") or 0.0) / 100.0
        if scorecard.get("score") is not None
        else 0.0,
    }
    reasoning = str(plan.get("summary") or "")
    signal = Signal(
        model_name="research_manager",
        ticker=ticker,
        date=as_of,
        value=value,
        reasoning=reasoning,
        components=components,
        metadata={
            "stance": plan.get("stance"),
            "suitability": suit,
            "horizon": scorecard.get("horizon"),
        },
        sources=sources[:12],
    )
    return {"signal": signal.model_dump(mode="json")}
