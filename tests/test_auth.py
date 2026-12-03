import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from finance_agent.api.main import app
from finance_agent.auth.passwords import hash_password, verify_password


def test_password_roundtrip():
    h = hash_password("password123")
    assert verify_password("password123", h)
    assert not verify_password("wrong", h)


@pytest.mark.asyncio
async def test_register_and_login():
    email = f"{uuid.uuid4().hex}@example.com"
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post("/auth/register", json={"email": email, "password": "password123"})
        assert r.status_code == 201
        dup = await client.post("/auth/register", json={"email": email, "password": "password123"})
        assert dup.status_code == 409
        bad = await client.post("/auth/login", json={"email": email, "password": "nope-nope"})
        assert bad.status_code == 401
        r2 = await client.post("/auth/login", json={"email": email, "password": "password123"})
        assert r2.status_code == 200
        assert "access_token" in r2.json()


@pytest.mark.asyncio
async def test_health():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get("/health")
        assert r.status_code == 200
