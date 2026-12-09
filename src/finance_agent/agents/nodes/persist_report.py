from uuid import UUID

from sqlalchemy import select

from finance_agent.agents.state import SingleStockState
from finance_agent.db import session as db_session
from finance_agent.db.models import Job, RunSnapshot


async def persist_report(state: SingleStockState) -> dict:
    job_id = UUID(state["job_id"])
    state_json = {k: v for k, v in state.items() if k != "report_markdown"}
    async with db_session.async_session_factory() as session:
        session.add(
            RunSnapshot(
                job_id=job_id,
                state_json=state_json,
                report_markdown=state["report_markdown"],
                sources_json=state["sources"],
            )
        )
        job = (await session.execute(select(Job).where(Job.id == job_id))).scalar_one()
        job.status = "succeeded"
        job.error_text = None
        fit = state.get("strategy_fit")
        job.result_json = {
            "ticker": state["ticker"],
            "as_of": state["as_of"],
            "report_markdown": state["report_markdown"],
            "sources": state["sources"],
            "strategy_version_id": (fit or {}).get("strategy_version_id") if fit else None,
            "strategy_fit": fit,
            "view_reports": state.get("view_reports"),
            "investment_debate_state": state.get("investment_debate_state"),
            "investment_plan": state.get("investment_plan"),
            "signal": state.get("signal"),
            "risk_debate_state": state.get("risk_debate_state"),
            "risk_gate": state.get("risk_gate"),
            "investment_memo": state.get("investment_memo"),
            "scorecard": state.get("scorecard"),
        }
        await session.commit()
    return {}
