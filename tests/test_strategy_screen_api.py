import asyncio
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from finance_agent.agents.strategy_screen import run_strategy_screen_job
from finance_agent.api.main import app
from finance_agent.api.routes.jobs import get_enqueue
from finance_agent.auth.passwords import hash_password
from finance_agent.auth.tokens import create_access_token
from finance_agent.config import get_settings
from finance_agent.data.providers.fake import FakeMarketDataProvider
from finance_agent.data.service import DataService
from finance_agent.db import session as db_session
from finance_agent.db.models import Job, RunSnapshot, Strategy, StrategyVersion, User
from finance_agent.tools import registry
from finance_agent.worker.tasks import run_job


@pytest.fixture
async def factory(monkeypatch):
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(db_session, "async_session_factory", factory)

    async def _session():
        async with factory() as session:
            yield session

    registry.set_data_service(
        DataService(FakeMarketDataProvider(), None, None, "fake")
    )

    async def inline_enqueue_dep():
        async def _enqueue(job_id: str) -> None:
            await run_job({}, job_id)

        return _enqueue

    app.dependency_overrides[db_session.get_session] = _session
    app.dependency_overrides[get_enqueue] = inline_enqueue_dep
    yield factory
    app.dependency_overrides.clear()
    registry.set_data_service(None)
    await engine.dispose()


@pytest.fixture
async def client(factory):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client


async def _strategy(factory) -> tuple[dict, str]:
    async with factory() as session:
        user = User(
            username=f"{uuid.uuid4().hex}@example.com",
            password_hash=hash_password("password123"),
            role="member",
        )
        session.add(user)
        await session.flush()
        strategy = Strategy(owner_user_id=user.id, name="always")
        session.add(strategy)
        await session.flush()
        version = StrategyVersion(
            strategy_id=strategy.id,
            version=1,
            rules_json={
                "schema_version": 1,
                "entry": [{"id": "always", "when": "always", "params": {}}],
            },
            created_by=user.id,
        )
        session.add(version)
        await session.commit()
        headers = {
            "Authorization": f"Bearer {create_access_token(user.id, user.role)}"
        }
        return headers, str(version.id)


async def test_screen_default_connect_sample_has_note(client, factory):
    headers, version_id = await _strategy(factory)
    response = await client.post(
        "/jobs/strategy-screen",
        headers=headers,
        json={
            "strategy_version_ids": [version_id],
            "start": "2024-01-02",
            "end": "2024-01-03",
            "sample_size": 3,
        },
    )

    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    job = (await client.get(f"/jobs/{job_id}", headers=headers)).json()
    assert job["status"] == "succeeded", job
    assert job["input"]["universe"] == "connect_sample"
    assert job["result_summary"]["universe"] == "connect_sample"
    assert job["result_summary"]["scanned"] == 3
    assert job["result_summary"]["match_count"] == 3
    assert job["result_summary"]["matches"] == [
        {
            "ticker": match["ticker"],
            "hit_dates": match["hit_dates"],
            "per_strategy": match["per_strategy"],
        }
        for match in job["result_summary"]["matches"]
    ]
    assert len(job["result_summary"]["matches"]) == 3
    assert "随机抽取" in job["result_summary"]["universe_note"]

    report = await client.get(f"/jobs/{job_id}/report", headers=headers)
    assert report.status_code == 200
    assert report.json()["report_markdown"].startswith("未指定股票池")


async def test_screen_empty_universe_uses_connect_sample_with_note(client, factory):
    headers, version_id = await _strategy(factory)
    response = await client.post(
        "/jobs/strategy-screen",
        headers=headers,
        json={
            "strategy_version_ids": [version_id],
            "start": "2024-01-02",
            "end": "2024-01-03",
            "universe": "",
            "sample_size": 3,
        },
    )

    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    job = (await client.get(f"/jobs/{job_id}", headers=headers)).json()
    assert job["status"] == "succeeded", job
    assert job["result_summary"]["universe"] == "connect_sample"
    assert "随机抽取" in job["result_summary"]["universe_note"]


async def test_screen_custom_normalizes_tickers_and_returns_matches(client, factory):
    class RecordingProvider(FakeMarketDataProvider):
        def __init__(self):
            self.requested_tickers: list[str] = []

        async def get_bars(self, ticker, start, end, adjust="qfq"):
            self.requested_tickers.append(ticker)
            return await super().get_bars(ticker, start, end, adjust)

    provider = RecordingProvider()
    registry.set_data_service(DataService(provider, None, None, "fake"))
    headers, version_id = await _strategy(factory)
    response = await client.post(
        "/jobs/strategy-screen",
        headers=headers,
        json={
            "strategy_version_ids": [version_id],
            "start": "2024-01-02",
            "end": "2024-01-03",
            "universe": "custom",
            "tickers": ["sh.600000", "600000.SH", "SZ.000001", "bad"],
        },
    )

    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    async with factory() as session:
        job = await session.get(Job, uuid.UUID(job_id))
        snapshot = (
            await session.execute(
                select(RunSnapshot).where(RunSnapshot.job_id == job.id)
            )
        ).scalar_one()
    assert job.status == "succeeded"
    assert job.result_json["sampled_tickers"] == ["600000", "000001"]
    assert job.result_json["progress"] == {"done": 2, "total": 2}
    assert provider.requested_tickers == ["600000.SH", "000001.SZ"]
    assert {match["ticker"] for match in job.result_json["matches"]} == {
        "600000",
        "000001",
    }
    assert all("per_strategy" in match for match in job.result_json["matches"])
    assert all("first_hit_notes" not in match for match in job.result_json["matches"])
    assert "600000" in snapshot.report_markdown


async def test_screen_cancellation_marks_job_failed(factory):
    class CancellingProvider(FakeMarketDataProvider):
        async def get_bars(self, ticker, start, end, adjust="qfq"):
            raise asyncio.CancelledError("timed out")

    headers, version_id = await _strategy(factory)
    del headers
    async with factory() as session:
        owner_id = (
            await session.execute(
                select(Strategy.owner_user_id)
                .join(StrategyVersion, StrategyVersion.strategy_id == Strategy.id)
                .where(StrategyVersion.id == uuid.UUID(version_id))
            )
        ).scalar_one()
        job = Job(
            owner_user_id=owner_id,
            job_type="strategy_screen",
            status="queued",
            input_json={
                "strategy_version_ids": [version_id],
                "start": "2024-01-02",
                "end": "2024-01-03",
                "universe": "custom",
                "tickers": ["600000"],
            },
            strategy_version_id=uuid.UUID(version_id),
        )
        session.add(job)
        await session.commit()
        job_id = job.id

    registry.set_data_service(DataService(CancellingProvider(), None, None, "fake"))
    with pytest.raises(asyncio.CancelledError):
        await run_strategy_screen_job(job_id)

    async with factory() as session:
        failed = await session.get(Job, job_id)
        assert failed.status == "failed"
        assert "CancelledError" in failed.error_text


async def test_screen_rejects_empty_custom_and_reversed_dates(client, factory):
    headers, version_id = await _strategy(factory)
    empty = await client.post(
        "/jobs/strategy-screen",
        headers=headers,
        json={
            "strategy_version_ids": [version_id],
            "start": "2024-01-02",
            "end": "2024-01-03",
            "universe": "custom",
            "tickers": ["bad"],
        },
    )
    reversed_dates = await client.post(
        "/jobs/strategy-screen",
        headers=headers,
        json={
            "strategy_version_ids": [version_id],
            "start": "2024-01-03",
            "end": "2024-01-02",
        },
    )

    assert empty.status_code == 400
    assert reversed_dates.status_code == 422
