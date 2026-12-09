"""LangGraph research subgraph + helpers for single-stock / screen."""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from langgraph.graph import END, START, StateGraph

from finance_agent.agents.research.compose import compose_report
from finance_agent.agents.research.debate import bull_bear_debate, research_manager
from finance_agent.agents.research.evidence import gather_evidence
from finance_agent.agents.research.risk import risk_debate, risk_hard_gates
from finance_agent.agents.research.signal_node import signal_aggregate
from finance_agent.agents.research.state import ResearchState
from finance_agent.agents.research.views import fundamental_view, news_view, technical_view
from finance_agent.agents.state import SingleStockState

logger = logging.getLogger(__name__)


def build_research_graph():
    g = StateGraph(ResearchState)
    g.add_node("gather_evidence", gather_evidence)
    g.add_node("fundamental_view", fundamental_view)
    g.add_node("news_view", news_view)
    g.add_node("technical_view", technical_view)
    g.add_node("bull_bear_debate", bull_bear_debate)
    g.add_node("research_manager", research_manager)
    g.add_node("signal_aggregate", signal_aggregate)
    g.add_node("risk_debate", risk_debate)
    g.add_node("risk_hard_gates", risk_hard_gates)
    g.add_node("compose_report", compose_report)

    g.add_edge(START, "gather_evidence")
    g.add_edge("gather_evidence", "fundamental_view")
    g.add_edge("fundamental_view", "news_view")
    g.add_edge("news_view", "technical_view")
    g.add_edge("technical_view", "bull_bear_debate")
    g.add_edge("bull_bear_debate", "research_manager")
    g.add_edge("research_manager", "signal_aggregate")
    g.add_edge("signal_aggregate", "risk_debate")
    g.add_edge("risk_debate", "risk_hard_gates")
    g.add_edge("risk_hard_gates", "compose_report")
    g.add_edge("compose_report", END)
    return g.compile()


_RESEARCH_KEYS = (
    "tool_payloads",
    "sources",
    "evidence",
    "factual_markdown",
    "fund_risk",
    "scorecard",
    "view_reports",
    "investment_debate_state",
    "investment_plan",
    "signal",
    "risk_debate_state",
    "risk_gate",
    "investment_memo",
    "report_markdown",
)


async def run_research_node(state: SingleStockState) -> dict:
    """LangGraph node for single-stock: run full research subgraph."""
    research_input: ResearchState = {
        "job_id": state["job_id"],
        "user_id": state.get("user_id") or "",
        "ticker": state["ticker"],
        "as_of": state["as_of"],
        "context_text": state.get("context_text") or "",
        "attachments": list(state.get("attachments") or []),
    }
    out = await build_research_graph().ainvoke(research_input)
    return {k: out[k] for k in _RESEARCH_KEYS if k in out}


async def run_research_for_ticker(
    *,
    job_id: UUID,
    user_id: UUID | str | None,
    ticker: str,
    as_of: str,
    context_text: str = "",
) -> dict[str, Any]:
    """Run research for one ticker (strategy screen Top-N)."""
    research_input: ResearchState = {
        "job_id": str(job_id),
        "user_id": str(user_id or ""),
        "ticker": ticker,
        "as_of": as_of,
        "context_text": context_text,
        "attachments": [],
    }
    try:
        out = await build_research_graph().ainvoke(research_input)
        return {
            "ticker": ticker,
            "as_of": as_of,
            "view_reports": out.get("view_reports"),
            "investment_debate_state": out.get("investment_debate_state"),
            "investment_plan": out.get("investment_plan"),
            "signal": out.get("signal"),
            "risk_debate_state": out.get("risk_debate_state"),
            "risk_gate": out.get("risk_gate"),
            "investment_memo": out.get("investment_memo"),
            "report_markdown": out.get("report_markdown"),
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("Research failed for %s", ticker)
        return {
            "ticker": ticker,
            "as_of": as_of,
            "error": f"{type(exc).__name__}: {exc}",
        }
