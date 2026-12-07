"""Stock group CRUD + custom screen merge."""

import uuid

import pytest
from httpx import ASGITransport, AsyncClient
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
from finance_agent.db.models import Strategy, StrategyVersion, User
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

    registry.set_data_service(DataService(FakeMarketDataProvider(), None, None, "fake"))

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


async def _user_headers(factory) -> dict:
    async with factory() as session:
        user = User(
            username=f"{uuid.uuid4().hex}@example.com",
            password_hash=hash_password("password123"),
            role="member",
        )
        session.add(user)
        await session.commit()
        return {
            "Authorization": f"Bearer {create_access_token(user.id, user.role)}"
        }


async def test_stock_group_crud_and_ticker_edit(client, factory):
    headers = await _user_headers(factory)
    created = await client.post(
        "/stock-groups",
        headers=headers,
        json={"name": "消费观察", "tickers": ["600519", "000858.SZ", "bad"]},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["name"] == "消费观察"
    assert body["tickers"] == ["600519", "000858"]
    group_id = body["id"]

    listed = await client.get("/stock-groups", headers=headers)
    assert listed.status_code == 200
    assert any(item["id"] == group_id for item in listed.json())

    patched = await client.patch(
        f"/stock-groups/{group_id}",
        headers=headers,
        json={"name": "消费核心", "description": "白酒"},
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "消费核心"
    assert patched.json()["description"] == "白酒"

    added = await client.post(
        f"/stock-groups/{group_id}/tickers",
        headers=headers,
        json={"tickers": ["000568", "600519"]},
    )
    assert added.status_code == 200
    assert added.json()["tickers"] == ["600519", "000858", "000568"]

    removed = await client.post(
        f"/stock-groups/{group_id}/tickers/remove",
        headers=headers,
        json={"tickers": ["000858"]},
    )
    assert removed.status_code == 200
    assert removed.json()["tickers"] == ["600519", "000568"]

    deleted = await client.delete(f"/stock-groups/{group_id}", headers=headers)
    assert deleted.status_code == 204


async def test_stock_group_holds_more_than_500_tickers(client, factory):
    async with factory() as session:
        user = User(
            username=f"{uuid.uuid4().hex}@example.com",
            password_hash=hash_password("password123"),
            role="member",
        )
        session.add(user)
        await session.commit()
        headers = {
            "Authorization": f"Bearer {create_access_token(user.id, user.role)}"
        }
    codes = [f"{600000 + i:06d}" for i in range(800)]
    created = await client.post(
        "/stock-groups", headers=headers, json={"name": "大池子", "tickers": codes}
    )
    assert created.status_code == 201, created.text
    assert created.json()["ticker_count"] == 800


async def test_screen_custom_merges_stock_group(client, factory):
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
        version_id = str(version.id)

    group = await client.post(
        "/stock-groups",
        headers=headers,
        json={"name": "银行组", "tickers": ["600000", "000001"]},
    )
    assert group.status_code == 201, group.text
    group_id = group.json()["id"]

    response = await client.post(
        "/jobs/strategy-screen",
        headers=headers,
        json={
            "strategy_version_ids": [version_id],
            "start": "2024-01-02",
            "end": "2024-01-03",
            "universe": "custom",
            "stock_group_ids": [group_id],
            "tickers": ["600519"],
        },
    )
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    detail = await client.get(f"/jobs/{job_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["status"] == "succeeded"
    note = detail.json()["result_summary"]["universe_note"]
    assert "股票组" in note
    sampled = detail.json()["result_summary"]["sampled_tickers"]
    assert set(sampled) >= {"600000", "000001", "600519"}
