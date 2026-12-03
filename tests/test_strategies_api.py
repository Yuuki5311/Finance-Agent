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

    async def fake_complete_json(route, system, user, schema_name, schema, job_id=None, **kw):
        if schema_name == "strategy_rules":
            raise RuntimeError("force heuristic")
        return {"ticker": "600000.SH", "as_of": "2024-01-03", "focus": "price"}

    monkeypatch.setattr(pi, "complete_json", fake_complete_json)
    monkeypatch.setattr(parse_nl, "complete_json", fake_complete_json)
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


async def _headers(factory, role="member") -> dict:
    async with factory() as s:
        u = User(email=f"{uuid.uuid4().hex}@example.com", password_hash=hash_password("password123"), role=role)
        s.add(u)
        await s.commit()
        return {"Authorization": f"Bearer {create_access_token(u.id, u.role)}", "user_id": str(u.id)}


@pytest.fixture
async def client(factory):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def test_draft_create_list_and_isolation(client, factory):
    h1 = await _headers(factory)
    h2 = await _headers(factory)
    auth1 = {"Authorization": h1["Authorization"]}
    auth2 = {"Authorization": h2["Authorization"]}

    draft = await client.post(
        "/strategies/draft",
        headers=auth1,
        json={"text": "站上20日均线买入，跌破均线卖出，止损8%", "name": "均线策略"},
    )
    assert draft.status_code == 200
    rules = draft.json()["rules_json"]
    assert rules["entry"]

    created = await client.post(
        "/strategies",
        headers=auth1,
        json={"name": "均线策略", "description": "demo", "rules_json": rules},
    )
    assert created.status_code == 201
    body = created.json()
    strategy_id = body["strategy"]["id"]
    version_id = body["latest_version_id"]
    assert version_id

    listed = await client.get("/strategies", headers=auth1)
    assert listed.status_code == 200
    assert any(x["id"] == strategy_id for x in listed.json())

    other_list = await client.get("/strategies", headers=auth2)
    assert other_list.status_code == 200
    assert all(x["id"] != strategy_id for x in other_list.json())

    forbidden = await client.get(f"/strategies/{strategy_id}", headers=auth2)
    assert forbidden.status_code == 403


async def test_job_with_strategy_fit_section(client, factory):
    h = await _headers(factory)
    auth = {"Authorization": h["Authorization"]}
    draft = await client.post(
        "/strategies/draft",
        headers=auth,
        json={"text": "站上20日均线买入，止损8%"},
    )
    rules = draft.json()["rules_json"]
    created = await client.post(
        "/strategies",
        headers=auth,
        json={"name": "fit-demo", "rules_json": rules},
    )
    version_id = created.json()["latest_version_id"]

    r = await client.post(
        "/jobs/single-stock",
        headers=auth,
        json={"query": "分析 600000.SH", "strategy_version_id": version_id},
    )
    assert r.status_code == 202
    job_id = r.json()["job_id"]
    job = await client.get(f"/jobs/{job_id}", headers=auth)
    assert job.status_code == 200
    assert job.json()["status"] == "succeeded"
    report = await client.get(f"/jobs/{job_id}/report", headers=auth)
    assert report.status_code == 200
    md = report.json()["report_markdown"]
    assert "策略契合度" in md
    assert "reserved" not in md.lower() or "不生成买卖指令" in md


async def test_job_with_multiple_strategies_reports_and_fit(client, factory):
    h = await _headers(factory)
    auth = {"Authorization": h["Authorization"]}
    rules = [
        {
            "schema_version": 1,
            "entry": [{"id": "always-entry", "when": "always", "params": {}}],
        },
        {
            "schema_version": 1,
            "entry": [{"id": "ma-entry", "when": "close_below_ma", "params": {"window": 2}}],
        },
    ]
    version_ids = []
    for index, rules_json in enumerate(rules):
        created = await client.post(
            "/strategies",
            headers=auth,
            json={"name": f"multi-fit-{index}", "rules_json": rules_json},
        )
        assert created.status_code == 201
        version_ids.append(created.json()["latest_version_id"])

    response = await client.post(
        "/jobs/single-stock",
        headers=auth,
        json={"query": "分析 600000.SH", "strategy_version_ids": version_ids},
    )
    assert response.status_code == 202
    job_id = response.json()["job_id"]

    job = await client.get(f"/jobs/{job_id}", headers=auth)
    assert job.status_code == 200
    assert job.json()["status"] == "succeeded"
    assert job.json()["input"]["strategy_version_ids"] == version_ids

    report = await client.get(f"/jobs/{job_id}/report", headers=auth)
    assert report.status_code == 200
    markdown = report.json()["report_markdown"]
    assert all(version_id in markdown for version_id in version_ids)
    assert "AND 条件（所有策略入场条款均通过）: **未通过**" in markdown


async def test_cannot_bind_others_strategy(client, factory):
    h1 = await _headers(factory)
    h2 = await _headers(factory)
    auth1 = {"Authorization": h1["Authorization"]}
    auth2 = {"Authorization": h2["Authorization"]}
    draft = await client.post("/strategies/draft", headers=auth1, json={"text": "止损8%"})
    created = await client.post(
        "/strategies",
        headers=auth1,
        json={"name": "private", "rules_json": draft.json()["rules_json"]},
    )
    version_id = created.json()["latest_version_id"]
    r = await client.post(
        "/jobs/single-stock",
        headers=auth2,
        json={"query": "分析 600000.SH", "strategy_version_id": version_id},
    )
    assert r.status_code == 403
