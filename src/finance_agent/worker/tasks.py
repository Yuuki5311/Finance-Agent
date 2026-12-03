from uuid import UUID

from finance_agent.agents.single_stock_graph import run_single_stock_job


async def run_job(ctx: dict, job_id: str) -> None:
    """ARQ task: run a single-stock analysis job by id."""
    await run_single_stock_job(UUID(job_id))
