from uuid import UUID

from finance_agent.agents.single_stock_graph import run_single_stock_job
from finance_agent.agents.strategy_backtest import run_strategy_backtest_job
from finance_agent.agents.strategy_eval_compare import run_strategy_eval_compare_job
from finance_agent.agents.strategy_screen import run_strategy_screen_job
from finance_agent.db import session as db_session
from finance_agent.db.models import Job


async def run_job(ctx: dict, job_id: str) -> None:
    """ARQ task: dispatch a persisted job by its type."""
    parsed_id = UUID(job_id)
    async with db_session.async_session_factory() as session:
        job = await session.get(Job, parsed_id)
        job_type = job.job_type if job else None
    if job_type == "strategy_screen":
        await run_strategy_screen_job(parsed_id)
    elif job_type == "strategy_backtest":
        await run_strategy_backtest_job(parsed_id)
    elif job_type == "strategy_eval_compare":
        await run_strategy_eval_compare_job(parsed_id)
    elif job_type in (None, "single_stock_analysis"):
        await run_single_stock_job(parsed_id)
    else:
        raise ValueError(f"Unsupported job_type: {job_type!r}")
