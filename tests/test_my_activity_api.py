"""A user's own recent-operations history (最近 20 项, persistent, per-user)."""

import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from finance_agent.api.main import app
from finance_agent.api.routes.jobs import get_enqueue
from finance_agent.auth.passwords import hash_password
from finance_agent.auth.tokens import create_access_token
from finance_agent.config import get_settings
from finance_agent.data.providers.fake import FakeMarketDataProvider
from finance_agent.data.service import DataService
from finance_agent.db import session as db_session
from finance_agent.db.models import ActivityLog, User
from finance_agent.tools import registry
from finance_agent.worker.tasks import run_job

ALWAYS_RULES = {
    "schema_version": 1,
    "entry": [{"id": "always", "when": "always", "params": {}}],
}


@pytest.fixture
async def factory(monkeypatch):
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(db_session, "async_session_factory", factory)

    async def _session():
        async with factory() as session:
            yield session

    registry.set_data_service(DataService(FakeMarketDataProvider(), None, None, "fake"))

    async def inline_enqueue_dep():
        async def _enqueue(job_id: str) -> None:
            await run_job({}, job_id)

        return _enqueue

    app.dependency_overrides[db_session.get_session] = _session
    app.dependency_overrides[get_enqueue] = inline_enqueue_dep
    created: list[uuid.UUID] = []
    yield factory, created
    async with factory() as session:
        if created:
            await session.execute(delete(ActivityLog).where(ActivityLog.user_id.in_(created)))
            await session.commit()
    app.dependency_overrides.clear()
    registry.set_data_service(None)
    await engine.dispose()


@pytest.fixture
async def client(factory):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def _make_user(factory, created) -> tuple[User, dict]:
    async with factory() as session:
        user = User(
            username=f"hist-{uuid.uuid4().hex[:10]}",
            password_hash=hash_password("password123"),
            role="member",
        )
        session.add(user)
        await session.commit()
    created.append(user.id)
    return user, {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


async def test_recent_activity_is_private_complete_and_links_results(client, factory):
    fac, created = factory
    alice, ah = await _make_user(fac, created)
    bob, bh = await _make_user(fac, created)

    assert (await client.get("/activity/recent")).status_code == 401

    strategy = await client.post(
        "/strategies",
        headers=ah,
        json={"name": "总是命中", "category": "测试", "rules_json": ALWAYS_RULES},
    )
    version_id = strategy.json()["latest_version_id"]
    group = await client.post(
        "/stock-groups", headers=ah, json={"name": "银行组", "tickers": ["600000"]}
    )
    group_id = group.json()["id"]
    # failed operation (duplicate name -> 409) and auth noise must not show up
    assert (
        await client.post("/stock-groups", headers=ah, json={"name": "银行组"})
    ).status_code == 409
    await client.post("/auth/login", json={"username": alice.username, "password": "nope-nope"})
    await client.put(
        "/limit-up/notes",
        headers=ah,
        json={"trade_date": "2031-03-06", "ticker": "300001", "board_count": 2, "note_text": "看量能"},
    )
    screen = await client.post(
        "/jobs/strategy-screen",
        headers=ah,
        json={
            "strategy_version_ids": [version_id],
            "start": "2024-01-02",
            "end": "2024-01-03",
            "universe": "custom",
            "stock_group_ids": [group_id],
        },
    )
    job_id = screen.json()["job_id"]

    recent = (await client.get("/activity/recent", headers=ah)).json()
    labels = [r["label"] for r in recent]
    assert labels == ["提交策略选股", "保存涨停备注", "新建股票组", "创建策略"]  # newest first

    submit = recent[0]
    assert submit["job"]["id"] == job_id and submit["job"]["status"] == "succeeded"
    assert submit["job"]["job_type"] == "strategy_screen"
    assert "总是命中" in submit["summary"] and "银行组" in submit["summary"]
    assert "命中 1 只" in submit["summary"]
    assert recent[1]["summary"] == "300001 2031-03-06：看量能"
    assert recent[2]["summary"] == "银行组（1 只）" and recent[2]["job"] is None
    assert recent[3]["summary"] == "总是命中（测试）"

    # the stored result stays reachable later (new session / token = "after logout")
    again = {"Authorization": f"Bearer {create_access_token(alice.id, alice.role)}"}
    assert (await client.get(f"/jobs/{job_id}/report", headers=again)).status_code == 200
    assert (await client.get("/activity/recent", headers=again)).json() == recent

    # another user never sees Alice's history
    assert (await client.get("/activity/recent", headers=bh)).json() == []


async def test_recent_activity_shows_latest_twenty_but_keeps_everything(client, factory):
    fac, created = factory
    user, headers = await _make_user(fac, created)
    for i in range(25):
        res = await client.post("/stock-groups", headers=headers, json={"name": f"组{i:02d}"})
        assert res.status_code == 201

    recent = (await client.get("/activity/recent", headers=headers)).json()
    assert len(recent) == 20
    assert recent[0]["summary"].startswith("组24") and recent[-1]["summary"].startswith("组05")
    assert len((await client.get("/activity/recent?limit=5", headers=headers)).json()) == 5

    async with fac() as session:  # older entries are retained, just not listed
        stored = await session.scalar(
            select(func.count()).select_from(ActivityLog).where(ActivityLog.user_id == user.id)
        )
    assert stored == 25
