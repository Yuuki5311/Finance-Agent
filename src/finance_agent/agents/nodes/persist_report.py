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
        job.result_json = {
            "ticker": state["ticker"],
            "as_of": state["as_of"],
            "report_markdown": state["report_markdown"],
            "sources": state["sources"],
        }
        await session.commit()
    return {}
