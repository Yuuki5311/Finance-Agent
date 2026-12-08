"""Invite-only registration and invite management."""

import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from finance_agent.api.main import app
from finance_agent.auth.passwords import hash_password
from finance_agent.auth.tokens import create_access_token
from finance_agent.config import get_settings
from finance_agent.db import session as db_session
from finance_agent.db.models import User
from finance_agent.invites import MONTHLY_QUOTA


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


async def _seed_user(factory, role="member") -> tuple[User, dict]:
    async with factory() as session:
        user = User(
            username=f"{role}-{uuid.uuid4().hex[:10]}",
            password_hash=hash_password("password123"),
            role=role,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
    headers = {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}
    return user, headers


async def test_register_requires_invite_code(client):
    username = f"u{uuid.uuid4().hex[:12]}"
    missing = await client.post(
        "/auth/register", json={"username": username, "password": "password123"}
    )
    assert missing.status_code == 422
    bad = await client.post(
        "/auth/register",
        json={"username": username, "password": "password123", "invite_code": "NOPE123456"},
    )
    assert bad.status_code == 403


async def test_invite_create_register_and_consume(client, factory):
    host, hh = await _seed_user(factory)
    created = await client.post("/invites", json={"note": "friend"}, headers=hh)
    assert created.status_code == 201
    code = created.json()["code"]
    assert len(code) == 10
    assert created.json()["status"] == "available"

    username = f"newbie{uuid.uuid4().hex[:8]}"
    reg = await client.post(
        "/auth/register",
        json={"username": username, "password": "password123", "invite_code": code.lower()},
    )
    assert reg.status_code == 201, reg.text
    assert reg.json()["username"] == username

    reuse = await client.post(
        "/auth/register",
        json={
            "username": f"other{uuid.uuid4().hex[:8]}",
            "password": "password123",
            "invite_code": code,
        },
    )
    assert reuse.status_code == 403

    listed = await client.get("/invites", headers=hh)
    assert listed.status_code == 200
    body = listed.json()
    assert body["month_used"] >= 1
    assert body["month_quota"] == MONTHLY_QUOTA
    mine = next(i for i in body["items"] if i["code"] == code.upper())
    assert mine["status"] == "used"


async def test_monthly_quota(client, factory, monkeypatch):
    _, hh = await _seed_user(factory)
    for i in range(MONTHLY_QUOTA):
        r = await client.post("/invites", json={"note": f"n{i}"}, headers=hh)
        assert r.status_code == 201, r.text
    over = await client.post("/invites", headers=hh)
    assert over.status_code == 429


async def test_revoke_unused_invite(client, factory):
    _, hh = await _seed_user(factory)
    created = await client.post("/invites", headers=hh)
    invite_id = created.json()["id"]
    revoked = await client.post(f"/invites/{invite_id}/revoke", headers=hh)
    assert revoked.status_code == 200
    assert revoked.json()["status"] == "revoked"

    username = f"u{uuid.uuid4().hex[:12]}"
    reg = await client.post(
        "/auth/register",
        json={
            "username": username,
            "password": "password123",
            "invite_code": created.json()["code"],
        },
    )
    assert reg.status_code == 403


async def test_admin_lists_invites(client, factory):
    member, mh = await _seed_user(factory)
    admin, ah = await _seed_user(factory, role="admin")
    created = await client.post("/invites", headers=mh)
    assert created.status_code == 201
    page = await client.get("/admin/invites", headers=ah)
    assert page.status_code == 200
    codes = {i["code"] for i in page.json()["items"]}
    assert created.json()["code"] in codes
    denied = await client.get("/admin/invites", headers=mh)
    assert denied.status_code == 404
    del member
