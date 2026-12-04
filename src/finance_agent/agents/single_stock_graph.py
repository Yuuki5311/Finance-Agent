import logging
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from sqlalchemy import select

from finance_agent.agents.nodes.apply_user_strategy import apply_user_strategy
from finance_agent.agents.nodes.fetch_and_report import fetch_and_report
from finance_agent.agents.nodes.parse_intent import parse_intent
from finance_agent.agents.nodes.persist_report import persist_report
from finance_agent.agents.state import SingleStockState
from finance_agent.db import session as db_session
from finance_agent.db.models import Job

logger = logging.getLogger(__name__)


def build_single_stock_graph():
    g = StateGraph(SingleStockState)
    g.add_node("parse_intent", parse_intent)
    g.add_node("fetch_and_report", fetch_and_report)
    g.add_node("apply_user_strategy", apply_user_strategy)
    g.add_node("persist_report", persist_report)
    g.add_edge(START, "parse_intent")
    g.add_edge("parse_intent", "fetch_and_report")
    g.add_edge("fetch_and_report", "apply_user_strategy")
    g.add_edge("apply_user_strategy", "persist_report")
    g.add_edge("persist_report", END)
    return g.compile()


async def _set_status(job_id: UUID, status: str, error_text: str | None = None) -> Job | None:
    async with db_session.async_session_factory() as session:
        job = (await session.execute(select(Job).where(Job.id == job_id))).scalar_one_or_none()
        if job is None:
            return None
        job.status = status
        if error_text is not None:
            job.error_text = error_text
        await session.commit()
        return job


async def run_single_stock_job(job_id: UUID) -> None:
    job = await _set_status(job_id, "running")
    if job is None:
        raise LookupError(f"Job {job_id} not found")
    input_json = job.input_json or {}
    state: SingleStockState = {
        "job_id": str(job_id),
        "user_id": str(job.owner_user_id),
        "raw_query": str(input_json.get("query") or input_json.get("raw_query") or ""),
        "context_text": str(input_json.get("context_text") or ""),
        "attachments": list(input_json.get("attachments") or []),
    }
    if input_json.get("as_of"):
        state["as_of"] = str(input_json["as_of"])
    try:
        await build_single_stock_graph().ainvoke(state)
    except Exception as exc:
        logger.exception("Single-stock job %s failed", job_id)
        await _set_status(job_id, "failed", f"{type(exc).__name__}: {exc}")
