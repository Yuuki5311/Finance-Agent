"""Admin LLM cost + balance APIs."""

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from finance_agent.api.main import app
from finance_agent.auth.passwords import hash_password
from finance_agent.auth.tokens import create_access_token
from finance_agent.config import get_settings
from finance_agent.db import session as db_session
from finance_agent.db.models import LlmBalanceSnapshot, LlmCallLog, User


@pytest.fixture
async def factory(monkeypatch):
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(db_session, "async_session_factory", factory)

    async def _session():
        async with factory() as session:
            yield session

    app.dependency_overrides[db_session.get_session] = _session
    created: list[uuid.UUID] = []
    yield factory, created
    async with factory() as session:
        if created:
            await session.execute(delete(LlmCallLog).where(LlmCallLog.user_id.in_(created)))
            await session.commit()
    app.dependency_overrides.clear()
    await engine.dispose()


@pytest.fixture
async def client(factory):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def _make_user(factory, created, role="member") -> tuple[User, dict]:
    async with factory() as session:
        user = User(
            username=f"{role}-{uuid.uuid4().hex[:10]}",
            password_hash=hash_password("password123"),
            role=role,
        )
        session.add(user)
        await session.commit()
    created.append(user.id)
    return user, {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


async def test_llm_cost_and_balance_require_admin(client, factory):
    fac, created = factory
    _, member = await _make_user(fac, created)
    missing = await client.get("/definitely-not-a-route")
    for path in ("/admin/stats/llm-cost", "/admin/stats/llm-balance"):
        res = await client.get(path, headers=member)
        assert res.status_code == 404
        assert res.json() == missing.json()


async def test_llm_cost_aggregates_and_excludes_admin(client, factory):
    fac, created = factory
    member, _ = await _make_user(fac, created)
    admin, ah = await _make_user(fac, created, role="admin")
    now = datetime.now(timezone.utc)

    async with fac() as session:
        # Isolate from leftover rows in the shared local DB.
        await session.execute(delete(LlmCallLog))
        await session.commit()
        session.add_all(
            [
                LlmCallLog(
                    user_id=member.id,
                    feature="单标分析",
                    route="lite",
                    provider="api.deepseek.com",
                    model="deepseek-flash",
                    prompt_tokens=100,
                    completion_tokens=50,
                    prompt_cache_hit_tokens=20,
                    prompt_cache_miss_tokens=80,
                    cost_usd=Decimal("0.010000"),
                    request_hash="a" * 64,
                    response_preview="x",
                    created_at=now,
                ),
                LlmCallLog(
                    user_id=member.id,
                    feature="策略选股",
                    route="coder",
                    provider="api.deepseek.com",
                    model="deepseek-flash",
                    prompt_tokens=200,
                    completion_tokens=10,
                    prompt_cache_hit_tokens=0,
                    prompt_cache_miss_tokens=200,
                    cost_usd=Decimal("0.020000"),
                    request_hash="b" * 64,
                    response_preview="y",
                    created_at=now - timedelta(days=1),
                ),
                LlmCallLog(
                    user_id=admin.id,
                    feature="单标分析",
                    route="lite",
                    provider="api.deepseek.com",
                    model="deepseek-flash",
                    prompt_tokens=999,
                    completion_tokens=999,
                    cost_usd=Decimal("9.000000"),
                    request_hash="c" * 64,
                    response_preview="admin",
                    created_at=now,
                ),
            ]
        )
        await session.commit()

    res = await client.get("/admin/stats/llm-cost?days=7", headers=ah)
    assert res.status_code == 200
    data = res.json()
    assert data["currency"] == "USD"
    assert data["period_cost_usd"] == pytest.approx(0.03)
    assert data["today_cost_usd"] == pytest.approx(0.01)
    assert data["period_calls"] == 2
    models = {m["name"]: m for m in data["by_model"]}
    assert models["deepseek-flash"]["cost_usd"] == pytest.approx(0.03)
    features = {f["name"]: f for f in data["by_feature"]}
    assert set(features) == {"单标分析", "策略选股"}
    users = {u["username"]: u for u in data["by_user"]}
    assert member.username in users
    assert admin.username not in users
    assert "pricing_note" in data and data["pricing_note"]

    overview = await client.get("/admin/stats/overview?days=7", headers=ah)
    assert overview.status_code == 200
    summary = overview.json()["llm_summary"]
    assert summary["today_cost_usd"] == pytest.approx(0.01)
    assert summary["period_cost_usd"] == pytest.approx(0.03)


async def test_llm_balance_latest_and_low_flag(client, factory):
    fac, created = factory
    _, ah = await _make_user(fac, created, role="admin")
    async with fac() as session:
        session.add(
            LlmBalanceSnapshot(
                provider="api.deepseek.com",
                currency="USD",
                total_balance=Decimal("3.0000"),
                granted_balance=Decimal("0"),
                topped_up_balance=Decimal("3.0000"),
                is_available=True,
                raw_json={},
            )
        )
        await session.commit()

    res = await client.get("/admin/stats/llm-balance?days=7", headers=ah)
    assert res.status_code == 200
    data = res.json()
    assert data["latest"]["total_balance"] == pytest.approx(3.0)
    assert data["latest"]["currency"] == "USD"
    assert data["low_balance"] is True
    assert data["alert_threshold_usd"] == pytest.approx(5.0)
    assert len(data["history"]) >= 1
