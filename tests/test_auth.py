import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from finance_agent.api.main import app
from finance_agent.auth.passwords import hash_password, verify_password
from finance_agent.auth.tokens import create_access_token
from finance_agent.config import get_settings
from finance_agent.db import session as db_session
from finance_agent.db.models import User
from finance_agent.invites import create_invite


@pytest.fixture
async def factory(monkeypatch):
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(db_session, "async_session_factory", factory)

    async def _session():
        async with factory() as session:
            yield session

    app.dependency_overrides[db_session.get_session] = _session
    yield factory
    app.dependency_overrides.clear()
    await engine.dispose()


@pytest.fixture
async def client(factory):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def _invite_code(factory) -> str:
    async with factory() as session:
        host = User(
            username=f"host-{uuid.uuid4().hex[:10]}",
            password_hash=hash_password("password123"),
            role="member",
        )
        session.add(host)
        await session.flush()
        invite = await create_invite(session, created_by=host.id)
        await session.commit()
        return invite.code


def test_password_roundtrip():
    h = hash_password("password123")
    assert verify_password("password123", h)
    assert not verify_password("wrong", h)


async def test_register_and_login(client, factory):
    username = f"u{uuid.uuid4().hex[:12]}"
    code = await _invite_code(factory)
    r = await client.post(
        "/auth/register",
        json={"username": username, "password": "password123", "invite_code": code},
    )
    assert r.status_code == 201
    assert r.json()["username"] == username
    dup = await client.post(
        "/auth/register",
        json={"username": username, "password": "password123", "invite_code": code},
    )
    assert dup.status_code in (403, 409)
    bad = await client.post("/auth/login", json={"username": username, "password": "nope-nope"})
    assert bad.status_code == 401
    r2 = await client.post("/auth/login", json={"username": username, "password": "password123"})
    assert r2.status_code == 200
    assert "access_token" in r2.json()


async def test_username_only_length_limited(client, factory):
    too_short = await client.post(
        "/auth/register",
        json={"username": "ab", "password": "password123", "invite_code": "ANYTHING1"},
    )
    assert too_short.status_code == 422
    too_long = await client.post(
        "/auth/register",
        json={"username": "x" * 33, "password": "password123", "invite_code": "ANYTHING1"},
    )
    assert too_long.status_code == 422

    name = f"测试 用户{uuid.uuid4().hex[:6]}"
    code = await _invite_code(factory)
    ok = await client.post(
        "/auth/register",
        json={"username": name, "password": "password123", "invite_code": code},
    )
    assert ok.status_code == 201, ok.text


async def test_health(client):
    r = await client.get("/health")
    assert r.status_code == 200


async def test_me_requires_token(client, factory):
    user = None
    async with factory() as session:
        user = User(
            username=f"me-{uuid.uuid4().hex[:10]}",
            password_hash=hash_password("password123"),
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
    token = create_access_token(user.id, user.role)
    me = await client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["username"] == user.username
