import json
import uuid
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from finance_agent.db.models import ToolCallLog
from finance_agent.db.session import async_session_factory

PREVIEW_MAX_CHARS = 500


def _jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return value


async def audited_tool_call(
    job_id: UUID,
    tool_name: str,
    args: dict[str, Any],
    fn: Callable[[], Awaitable[tuple[Any, dict[str, Any]]]],
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> dict[str, Any]:
    """Run `fn` (returns (data, meta)), persist a ToolCallLog, return the audited payload."""
    factory = session_factory or async_session_factory
    log_id = uuid.uuid4()

    async def _persist(result_meta: dict[str, Any], preview: str) -> None:
        async with factory() as session:
            session.add(
                ToolCallLog(
                    id=log_id,
                    job_id=job_id,
                    tool_name=tool_name,
                    args_json=args,
                    result_meta_json=result_meta,
                    result_preview=preview,
                )
            )
            await session.commit()

    try:
        data, meta = await fn()
    except Exception as exc:
        await _persist({"error": {"type": type(exc).__name__, "message": str(exc)}}, "")
        raise
    data = _jsonable(data)
    meta = _jsonable(meta)
    preview = json.dumps(data, ensure_ascii=False, default=str)[:PREVIEW_MAX_CHARS]
    await _persist(meta, preview)
    return {"tool_call_id": str(log_id), "data": data, "meta": meta}
