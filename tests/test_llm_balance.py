from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from finance_agent.config import Settings, get_settings
from finance_agent.db.models import LlmBalanceSnapshot
from finance_agent.llm.balance import BalanceConfigError, fetch_and_store_balance
from finance_agent.worker.settings import WorkerSettings


def _settings(**over) -> Settings:
    base = {
        "llm_lite_api_key": "k-lite",
        "llm_lite_base_url": "https://api.deepseek.com",
        "llm_coder_api_key": "",
        "llm_reasoner_api_key": "",
    }
    base.update(over)
    return Settings(_env_file=None, **base)


async def test_fetch_and_store_balance_persists_snapshot():
    body = {
        "is_available": True,
        "balance_infos": [
            {
                "currency": "USD",
                "total_balance": "12.50",
                "granted_balance": "2.50",
                "topped_up_balance": "10.00",
            }
        ],
    }

    def handler(req: httpx.Request) -> httpx.Response:
        assert str(req.url) == "https://api.deepseek.com/user/balance"
        assert req.headers["authorization"] == "Bearer k-lite"
        return httpx.Response(200, json=body)

    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        snap = await fetch_and_store_balance(
            session_factory=factory,
            settings=_settings(),
            transport=httpx.MockTransport(handler),
        )
        assert snap.currency == "USD"
        assert snap.total_balance == Decimal("12.5000")
        assert snap.granted_balance == Decimal("2.5000")
        assert snap.topped_up_balance == Decimal("10.0000")
        assert snap.is_available is True
        assert snap.provider == "api.deepseek.com"

        async with factory() as s:
            rows = (await s.execute(select(LlmBalanceSnapshot))).scalars().all()
        assert any(r.id == snap.id for r in rows)
    finally:
        await engine.dispose()


async def test_fetch_and_store_balance_requires_api_key():
    with pytest.raises(BalanceConfigError, match="API key"):
        await fetch_and_store_balance(settings=_settings(llm_lite_api_key=""))


async def test_fetch_and_store_balance_http_error():
    def handler(req):
        return httpx.Response(402, text="Insufficient Balance")

    with pytest.raises(httpx.HTTPStatusError):
        await fetch_and_store_balance(
            settings=_settings(),
            transport=httpx.MockTransport(handler),
        )


def test_worker_registers_hourly_balance_cron():
    names = [getattr(j, "name", None) or getattr(j, "coroutine", None).__name__ for j in WorkerSettings.cron_jobs]
    assert "llm_balance_hourly" in names or any("balance" in str(n).lower() for n in names)
    fns = WorkerSettings.functions
    assert any(getattr(f, "__name__", "") == "refresh_llm_balance" for f in fns)
