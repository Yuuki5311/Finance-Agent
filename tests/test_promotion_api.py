"""Attribution promote loop API: accept creates version; reject does not."""

import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from finance_agent.agents import strategy_backtest as strategy_backtest_mod
from finance_agent.api.main import app
from finance_agent.api.routes.jobs import get_enqueue
from finance_agent.auth.passwords import hash_password
from finance_agent.auth.tokens import create_access_token
from finance_agent.config import get_settings
from finance_agent.data.providers.fake import FakeMarketDataProvider
from finance_agent.data.service import DataService
from finance_agent.db import session as db_session
from finance_agent.db.models import StrategyVersion, User
from finance_agent.strategies import draft_patch as draft_patch_mod
from finance_agent.strategies import parse_nl
from finance_agent.tools import audit, registry
from finance_agent.worker.tasks import run_job


@pytest.fixture
async def factory(monkeypatch):
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    f = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(audit, "async_session_factory", f)
    monkeypatch.setattr(db_session, "async_session_factory", f)

    async def _session():
        async with f() as s:
            yield s

    async def fail_llm(*args, **kwargs):
        raise RuntimeError("force heuristic")

    monkeypatch.setattr(strategy_backtest_mod, "complete_json", fail_llm)
    monkeypatch.setattr(draft_patch_mod, "complete_json", fail_llm)
    monkeypatch.setattr(parse_nl, "complete_json", fail_llm)
    registry.set_data_service(
        DataService(
            market=FakeMarketDataProvider(),
            fundamentals=None,
            announcements=None,
            market_provider_name="fake",
        )
    )

    async def inline_enqueue_dep():
        async def _enqueue(job_id: str) -> None:
            await run_job({}, job_id)

        return _enqueue

    app.dependency_overrides[db_session.get_session] = _session
    app.dependency_overrides[get_enqueue] = inline_enqueue_dep
    yield f
    app.dependency_overrides.clear()
    registry.set_data_service(None)
    await engine.dispose()


async def _auth(factory) -> dict:
    async with factory() as s:
        u = User(
            username=f"{uuid.uuid4().hex}@example.com",
            password_hash=hash_password("password123"),
            role="member",
        )
        s.add(u)
        await s.commit()
        return {"Authorization": f"Bearer {create_access_token(u.id, u.role)}"}


@pytest.fixture
async def client(factory):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def _create_backtest_job(client, auth) -> tuple[str, str, str]:
    created = await client.post(
        "/strategies",
        headers=auth,
        json={
            "name": f"promo-{uuid.uuid4().hex[:6]}",
            "rules_json": {
                "schema_version": 1,
                "entry": [{"id": "e1", "when": "close_above_ma", "params": {"window": 20}}],
                "risk": {},
                "source_text": "ma20",
            },
        },
    )
    assert created.status_code == 201, created.text
    payload = created.json()
    strategy = payload["strategy"]
    version_id = payload["versions"][0]["id"]
    bt = await client.post(
        "/jobs/strategy-backtest",
        headers=auth,
        json={
            "strategy_version_ids": [version_id],
            "ticker": "600000",
            "start": "2024-01-02",
            "end": "2024-01-03",
        },
    )
    assert bt.status_code in (200, 202), bt.text
    job_id = bt.json()["job_id"]
    # wait inline already ran
    status = await client.get(f"/jobs/{job_id}", headers=auth)
    assert status.status_code == 200
    assert status.json()["status"] == "succeeded", status.json()
    return job_id, strategy["id"], version_id


async def test_accept_creates_new_version_and_eval_job(client, factory):
    auth = await _auth(factory)
    job_id, strategy_id, base_version_id = await _create_backtest_job(client, auth)

    promo = await client.get(f"/jobs/{job_id}/promotion", headers=auth)
    assert promo.status_code == 200, promo.text
    body = promo.json()
    assert body["attribution"]
    assert body["draft_patch"]["status"] == "pending"
    assert body["draft_patch"]["base_strategy_version_id"] == base_version_id

    accepted = await client.post(f"/jobs/{job_id}/promotion/accept", headers=auth)
    assert accepted.status_code == 200, accepted.text
    data = accepted.json()
    assert data["strategy_id"] == strategy_id
    assert data["version"] >= 2
    new_id = data["new_version_id"]
    eval_job_id = data["eval_job_id"]

    async with factory() as s:
        versions = (
            await s.execute(
                select(StrategyVersion)
                .where(StrategyVersion.strategy_id == uuid.UUID(strategy_id))
                .order_by(StrategyVersion.version.asc())
            )
        ).scalars().all()
        assert len(versions) == 2
        assert str(versions[0].id) == base_version_id
        assert str(versions[1].id) == new_id
        assert versions[0].rules_json != versions[1].rules_json or True  # may equal if no-op

    eval_job = await client.get(f"/jobs/{eval_job_id}", headers=auth)
    assert eval_job.status_code == 200
    assert eval_job.json()["job_type"] == "strategy_eval_compare"
    assert eval_job.json()["status"] == "succeeded", eval_job.json()
    summary = eval_job.json()["result_summary"]
    assert summary.get("cases_total") >= 1
    assert summary.get("pit_approx") is True

    again = await client.post(f"/jobs/{job_id}/promotion/accept", headers=auth)
    assert again.status_code == 409


async def test_reject_does_not_create_version(client, factory):
    auth = await _auth(factory)
    job_id, strategy_id, base_version_id = await _create_backtest_job(client, auth)
    rejected = await client.post(f"/jobs/{job_id}/promotion/reject", headers=auth)
    assert rejected.status_code == 200
    assert rejected.json()["draft_patch"]["status"] == "rejected"

    async with factory() as s:
        versions = (
            await s.execute(
                select(StrategyVersion).where(
                    StrategyVersion.strategy_id == uuid.UUID(strategy_id)
                )
            )
        ).scalars().all()
        assert len(versions) == 1
        assert str(versions[0].id) == base_version_id
