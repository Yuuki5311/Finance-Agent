import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from finance_agent.api.main import app
from finance_agent.auth.passwords import hash_password, verify_password
from finance_agent.config import get_settings
from finance_agent.db import session as db_session


@pytest.fixture
async def client():
    # Per-test engine (NullPool) so connections never outlive the test's event loop.
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _session():
        async with factory() as session:
            yield session

    app.dependency_overrides[db_session.get_session] = _session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client
    app.dependency_overrides.clear()
    await engine.dispose()


def test_password_roundtrip():
    h = hash_password("password123")
    assert verify_password("password123", h)
    assert not verify_password("wrong", h)


async def test_register_and_login(client):
    username = f"u{uuid.uuid4().hex[:12]}"  # plain alphanumeric: no special chars required
    r = await client.post("/auth/register", json={"username": username, "password": "password123"})
    assert r.status_code == 201
    assert r.json()["username"] == username
    dup = await client.post(
        "/auth/register", json={"username": username, "password": "password123"}
    )
    assert dup.status_code == 409
    bad = await client.post("/auth/login", json={"username": username, "password": "nope-nope"})
    assert bad.status_code == 401
    r2 = await client.post("/auth/login", json={"username": username, "password": "password123"})
    assert r2.status_code == 200
    assert "access_token" in r2.json()


async def test_username_only_length_limited(client):
    too_short = await client.post(
        "/auth/register", json={"username": "ab", "password": "password123"}
    )
    assert too_short.status_code == 422
    too_long = await client.post(
        "/auth/register", json={"username": "x" * 33, "password": "password123"}
    )
    assert too_long.status_code == 422

    # Chinese / inner space / no '@' are all accepted
    name = f"测试 用户{uuid.uuid4().hex[:6]}"
    ok = await client.post("/auth/register", json={"username": name, "password": "password123"})
    assert ok.status_code == 201, ok.text


async def test_health(client):
    r = await client.get("/health")
    assert r.status_code == 200
