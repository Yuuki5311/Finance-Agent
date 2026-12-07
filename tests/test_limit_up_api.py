"""API tests for 涨停聚焦 ladder + notes.

Uses 2031 dates so the shared dev DB's real cached rows are never touched.
"""

import uuid
from datetime import date

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from finance_agent.api.main import app
from finance_agent.auth.passwords import hash_password
from finance_agent.auth.tokens import create_access_token
from finance_agent.config import get_settings
from finance_agent.db import session as db_session
from finance_agent.db.models import LimitUpEntry, User
from finance_agent.limit_up.ingest import normalize_zt_rows

THU = date(2031, 3, 6)
FRI = date(2031, 3, 7)
WED = date(2031, 3, 5)
TOUCHED = (WED, THU, FRI)


@pytest.fixture
async def factory(monkeypatch):
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(db_session, "async_session_factory", factory)

    async def _session():
        async with factory() as session:
            yield session

    fixture = {
        FRI: [
            {"c": "000555", "n": "神州信息", "lbc": 1},
            {"c": "300001", "n": "特锐德", "lbc": 2},
        ],
        THU: [{"c": "300001", "n": "特锐德", "lbc": 1}],
    }

    def fake_fetch(d: date):
        return normalize_zt_rows(fixture.get(d, []))

    from finance_agent.limit_up import ingest as ingest_mod

    real_ensure = ingest_mod.ensure_window

    async def ensure_wrapped(session, **kwargs):
        kwargs.setdefault("today", FRI)
        kwargs.setdefault("fetch_fn", fake_fetch)
        return await real_ensure(session, **kwargs)

    import finance_agent.api.routes.limit_up as route_mod

    monkeypatch.setattr(route_mod, "ensure_window", ensure_wrapped)

    async def purge():
        async with factory() as session:
            for d in TOUCHED:
                await session.execute(
                    LimitUpEntry.__table__.delete().where(LimitUpEntry.trade_date == d)
                )
            await session.commit()

    await purge()
    app.dependency_overrides[db_session.get_session] = _session
    yield factory
    await purge()
    app.dependency_overrides.clear()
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


async def test_ladder_refresh_note_and_lianban_group(client, factory):
    headers = await _user_headers(factory)

    refreshed = await client.post("/limit-up/refresh", headers=headers, json={"days": 3})
    assert refreshed.status_code == 200, refreshed.text
    body = refreshed.json()
    assert body["as_of"] == FRI.isoformat()
    assert body["max_board"] >= 2
    assert "000555" in body["synced_tickers"]
    assert "300001" in body["synced_tickers"]
    day0 = next(d for d in body["days"] if d["date"] == FRI.isoformat())
    assert {e["name"] for e in day0["entries"]} == {"神州信息", "特锐德"}
    group_id = body["group_id"]
    assert group_id

    groups = await client.get("/stock-groups", headers=headers)
    assert groups.status_code == 200
    lianban = next(g for g in groups.json() if g["name"] == "连板股")
    assert lianban["id"] == group_id
    assert set(lianban["tickers"]) == set(body["synced_tickers"])

    # A different user who never opened 涨停聚焦 still gets the group (from stored
    # data) in the stock-group list, so it is selectable in 策略选股.
    other = await _user_headers(factory)
    other_groups = await client.get("/stock-groups", headers=other)
    assert other_groups.status_code == 200
    other_lianban = next(g for g in other_groups.json() if g["name"] == "连板股")
    assert {"000555", "300001"} <= set(other_lianban["tickers"])

    note = await client.put(
        "/limit-up/notes",
        headers=headers,
        json={
            "trade_date": FRI.isoformat(),
            "ticker": "300001",
            "board_count": 2,
            "note_text": " 关注量能 ",
        },
    )
    assert note.status_code == 200, note.text
    assert note.json()["note_text"] == "关注量能"

    # Default GET shows all stored history (not just a rolling window)
    ladder = await client.get("/limit-up/ladder", headers=headers)
    assert ladder.status_code == 200
    shown = {d["date"] for d in ladder.json()["days"]}
    assert {FRI.isoformat(), THU.isoformat()} <= shown
    fri = next(d for d in ladder.json()["days"] if d["date"] == FRI.isoformat())
    noted = [e for e in fri["entries"] if e["ticker"] == "300001"]
    assert noted and noted[0]["has_note"] is True

    cleared = await client.put(
        "/limit-up/notes",
        headers=headers,
        json={
            "trade_date": FRI.isoformat(),
            "ticker": "300001",
            "board_count": 2,
            "note_text": "   ",
        },
    )
    assert cleared.status_code == 200
    assert cleared.json() is None
