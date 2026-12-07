import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from finance_agent.agents.nodes import parse_intent as pi
from finance_agent.api.main import app
from finance_agent.api.routes.jobs import get_enqueue
from finance_agent.auth.passwords import hash_password
from finance_agent.auth.tokens import create_access_token
from finance_agent.config import get_settings
from finance_agent.data.providers.fake import FakeMarketDataProvider
from finance_agent.data.service import DataService
from finance_agent.db import session as db_session
from finance_agent.db.models import User
from finance_agent.tools import audit, registry
from finance_agent.worker.settings import WorkerSettings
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

    async def fake_complete_json(route, system, user, schema_name, schema, job_id=None, **kw):
        return {"ticker": "600000.SH", "as_of": "2024-01-31", "focus": "price"}

    monkeypatch.setattr(pi, "complete_json", fake_complete_json)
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


async def _user(factory, role="member") -> dict:
    async with factory() as s:
        u = User(username=f"{uuid.uuid4().hex}@example.com", password_hash=hash_password("password123"), role=role)
        s.add(u)
        await s.commit()
        return {"Authorization": f"Bearer {create_access_token(u.id, u.role)}"}


@pytest.fixture
async def client(factory):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def test_requires_auth(client):
    r = await client.post("/jobs/single-stock", json={"query": "x"})
    assert r.status_code == 401
    r = await client.get(f"/jobs/{uuid.uuid4()}")
    assert r.status_code == 401


async def test_create_and_read_job(client, factory):
    h = await _user(factory)
    r = await client.post("/jobs/single-stock", json={"query": "帮我分析一下浦发银行"}, headers=h)
    assert r.status_code in (200, 202)
    job_id = r.json()["job_id"]

    r = await client.get(f"/jobs/{job_id}", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "succeeded", body
    assert body["result_summary"]["ticker"] == "600000.SH"

    r = await client.get(f"/jobs/{job_id}/report", headers=h)
    assert r.status_code == 200
    rep = r.json()
    assert "[1]" in rep["report_markdown"]
    assert rep["sources"][0]["tool"] == "get_bars"


async def test_single_stock_optional_context_and_attachment(client, factory):
    h = await _user(factory)
    r = await client.post(
        "/jobs/single-stock",
        json={
            "query": "分析 600000.SH",
            "context_text": "关注估值是否偏高",
            "attachments": [
                {
                    "filename": "note.txt",
                    "content_type": "text/plain",
                    "text": "持仓成本约 10.5",
                }
            ],
        },
        headers=h,
    )
    assert r.status_code in (200, 202)
    job_id = r.json()["job_id"]
    job = (await client.get(f"/jobs/{job_id}", headers=h)).json()
    assert job["status"] == "succeeded", job
    assert job["input"]["context_text"] == "关注估值是否偏高"
    assert job["input"]["attachments"][0]["filename"] == "note.txt"
    rep = (await client.get(f"/jobs/{job_id}/report", headers=h)).json()
    assert "用户补充上下文" in rep["report_markdown"]
    assert "关注估值是否偏高" in rep["report_markdown"]
    assert "note.txt" in rep["report_markdown"]
    tools = {s["tool"] for s in rep["sources"]}
    assert "user_context" in tools
    assert "user_attachment" in tools


async def test_owner_isolation_and_admin(client, factory):
    owner, other, admin = await _user(factory), await _user(factory), await _user(factory, "admin")
    job_id = (await client.post("/jobs/single-stock", json={"query": "分析浦发银行"}, headers=owner)).json()["job_id"]
    for path in (f"/jobs/{job_id}", f"/jobs/{job_id}/report"):
        assert (await client.get(path, headers=other)).status_code == 403
        assert (await client.get(path, headers=admin)).status_code == 200
        assert (await client.get(path, headers=owner)).status_code == 200
    assert (await client.get(f"/jobs/{uuid.uuid4()}", headers=owner)).status_code == 404


async def test_report_not_ready_when_queued(client, factory):
    async def noop_dep():
        async def _enqueue(job_id: str) -> None:
            return None

        return _enqueue

    app.dependency_overrides[get_enqueue] = noop_dep
    h = await _user(factory)
    job_id = (await client.post("/jobs/single-stock", json={"query": "x"}, headers=h)).json()["job_id"]
    assert (await client.get(f"/jobs/{job_id}", headers=h)).json()["status"] == "queued"
    assert (await client.get(f"/jobs/{job_id}/report", headers=h)).status_code == 409


async def test_enqueue_failure_marks_job_failed(client, factory):
    async def bad_dep():
        async def _enqueue(job_id: str) -> None:
            raise ConnectionError("redis down")

        return _enqueue

    app.dependency_overrides[get_enqueue] = bad_dep
    h = await _user(factory)
    r = await client.post("/jobs/single-stock", json={"query": "x"}, headers=h)
    assert r.status_code == 503


def test_worker_settings():
    assert run_job in WorkerSettings.functions
    assert WorkerSettings.redis_settings.host
