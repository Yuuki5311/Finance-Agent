from typing import Any
from uuid import UUID

from finance_agent.tools.audit import audited_tool_call
from finance_agent.tools.registry import get_data_service


async def get_bars_tool(
    job_id: UUID, ticker: str, start: str, end: str, adjust: str = "qfq"
) -> dict[str, Any]:
    args = {"ticker": ticker, "start": start, "end": end, "adjust": adjust}

    async def _run() -> tuple[Any, dict[str, Any]]:
        result = await get_data_service().get_bars(ticker, start, end, adjust)
        return result.model_dump(mode="json")["bars"], result.meta.model_dump(mode="json")

    return await audited_tool_call(job_id, "get_bars", args, _run)


async def get_fundamentals_tool(job_id: UUID, ticker: str, as_of: str) -> dict[str, Any]:
    args = {"ticker": ticker, "as_of": as_of}

    async def _run() -> tuple[Any, dict[str, Any]]:
        result = await get_data_service().get_fundamentals(ticker, as_of)
        return result.model_dump(mode="json")["fields"], result.meta.model_dump(mode="json")

    return await audited_tool_call(job_id, "get_fundamentals", args, _run)
