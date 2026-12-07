import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from finance_agent.config import get_settings
from finance_agent.data.providers.fake import FakeMarketDataProvider
from finance_agent.data.service import DataService
from finance_agent.data.types import DataMeta, FundamentalsResult
from finance_agent.db.models import Job, ToolCallLog, User
from finance_agent.tools import audit, registry
from finance_agent.tools.market_tools import get_bars_tool, get_fundamentals_tool


class _StubFundamentals:
    async def get_fundamentals(self, ticker: str, as_of: str) -> FundamentalsResult:
        return FundamentalsResult(
            ticker=ticker,
            fields={"pe": 12.5},
            meta=DataMeta(source="stub", as_of=as_of, adjust="none", fetched_at="2024-01-01T00:00:00Z"),
        )


@pytest.mark.asyncio
async def test_tools_persist_tool_call_logs(monkeypatch):
    # Per-test engine: the module-level engine's pool is bound to another test's event loop.
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    async_session_factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(audit, "async_session_factory", async_session_factory)
    service_no_fundamentals = DataService(
        market=FakeMarketDataProvider(),
        fundamentals=None,
        announcements=None,
        market_provider_name="fake",
    )
    service_with_fundamentals = DataService(
        market=FakeMarketDataProvider(),
        fundamentals=_StubFundamentals(),
        announcements=None,
        market_provider_name="fake",
    )
    registry.set_data_service(service_no_fundamentals)
    try:
        async with async_session_factory() as s:
            user = User(username=f"{uuid.uuid4().hex}@example.com", password_hash="x")
            s.add(user)
            await s.flush()
            job = Job(owner_user_id=user.id, job_type="single_stock_analysis", input_json={})
            s.add(job)
            await s.commit()
            job_id = job.id

        out = await get_bars_tool(job_id, "600000.SH", "2024-01-01", "2024-01-31")
        assert set(out) == {"tool_call_id", "data", "meta"}
        assert len(out["data"]) == 2
        assert out["meta"]["source"] == "fake"

        # fundamentals unavailable -> raises, but the failure is still logged
        with pytest.raises(RuntimeError, match="Fundamentals provider is not configured"):
            await get_fundamentals_tool(job_id, "600000.SH", "2024-01-31")

        registry.set_data_service(service_with_fundamentals)
        fout = await get_fundamentals_tool(job_id, "600000.SH", "2024-01-31")
        assert fout["data"] == {"pe": 12.5}

        async with async_session_factory() as s:
            rows = (
                (await s.execute(select(ToolCallLog).where(ToolCallLog.job_id == job_id)))
                .scalars()
                .all()
            )
        by_id = {str(r.id): r for r in rows}
        assert len(rows) == 3
        row = by_id[out["tool_call_id"]]
        assert row.tool_name == "get_bars"
        assert row.args_json["ticker"] == "600000.SH"
        assert row.result_meta_json["source"] == "fake"
        assert row.result_preview
        assert by_id[fout["tool_call_id"]].tool_name == "get_fundamentals"

        failed = [r for r in rows if r.tool_name == "get_fundamentals" and r.id != uuid.UUID(fout["tool_call_id"])]
        assert len(failed) == 1
        assert failed[0].args_json["ticker"] == "600000.SH"
        assert failed[0].result_meta_json["error"] == {
            "type": "RuntimeError",
            "message": "Fundamentals provider is not configured",
        }
        assert failed[0].result_preview == ""
    finally:
        registry.set_data_service(None)
        await engine.dispose()
