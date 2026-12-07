"""Unit tests for limit-up normalize + ladder (no network).

All dates use 2031 so tests never touch real cached rows in a shared dev database.
2031-03-03 Mon ... 2031-03-07 Fri, 2031-03-10 Mon, 2031-03-11 Tue.
"""

from datetime import date, datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from finance_agent.auth.passwords import hash_password
from finance_agent.config import get_settings
from finance_agent.db.models import LimitUpEntry, User
from finance_agent.limit_up.ingest import (
    EMPTY_MARKER,
    ensure_window,
    normalize_zt_rows,
    upsert_entries,
)
from finance_agent.limit_up.ladder import LIANBAN_GROUP_NAME, build_ladder

MON = date(2031, 3, 3)
TUE = date(2031, 3, 4)
WED = date(2031, 3, 5)
THU = date(2031, 3, 6)
FRI = date(2031, 3, 7)
NEXT_MON = date(2031, 3, 10)
NEXT_TUE = date(2031, 3, 11)
TOUCHED = [MON, TUE, WED, THU, FRI, NEXT_MON, NEXT_TUE]


def test_normalize_maps_eastmoney_named_fields_regardless_of_key_order():
    # Deliberately scrambled key order — positional rename would break this.
    rows = normalize_zt_rows(
        [
            {
                "zttj": {"days": 6, "ct": 3},
                "hy": "IT服务Ⅱ",
                "zbc": 0,
                "lbc": 2,
                "n": "神州信息",
                "c": "000555",
                "zdp": 9.97,
                "p": 11800,
                "hs": 1.8,
            },
            {"代码": "000001", "名称": "平安银行", "连板数": 1, "所属行业": "银行"},
            {"代码": "000001.SZ", "名称": "dup", "连板数": 9},
            {"ticker": "600519.SH", "name": "贵州茅台", "board_count": "3"},
            {"c": "bad", "n": "x", "lbc": 1},
        ]
    )
    assert [r["ticker"] for r in rows] == ["000555", "000001", "600519"]
    assert rows[0]["name"] == "神州信息"
    assert rows[0]["board_count"] == 2
    assert rows[0]["industry"] == "IT服务Ⅱ"
    assert rows[0]["raw_json"]["最新价"] == 11.8
    assert rows[1]["board_count"] == 1
    assert rows[2]["board_count"] == 3


@pytest.fixture
async def factory():
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


def delete_entries_for(d: date):
    return LimitUpEntry.__table__.delete().where(LimitUpEntry.trade_date == d)


async def _purge(session) -> None:
    for d in TOUCHED:
        await session.execute(delete_entries_for(d))
    await session.commit()


async def _new_user(session) -> User:
    user = User(
        username=f"{uuid4().hex}@example.com",
        password_hash=hash_password("password123"),
        role="member",
    )
    session.add(user)
    await session.commit()
    return user


async def test_ensure_window_skips_empty_and_preserves_cache(factory):
    fixture = {
        FRI: [
            {"c": "000555", "n": "神州信息", "lbc": 2, "hy": "IT服务Ⅱ"},
            {"c": "300001", "n": "特锐德", "lbc": 3, "hy": "电力设备"},
        ],
        THU: [{"c": "300001", "n": "特锐德", "lbc": 2, "hy": "电力设备"}],
        WED: [],  # empty weekday — must not become a ladder column
        TUE: [{"c": "600000", "n": "浦发银行", "lbc": 1}],
    }

    def fetch_fn(d: date):
        return normalize_zt_rows(fixture.get(d, []))

    async with factory() as session:
        await _purge(session)
        owner_id = (await _new_user(session)).id

        dates = await ensure_window(
            session, days=3, force_latest=True, fetch_fn=fetch_fn, today=FRI
        )
        assert dates == [FRI, THU, TUE]
        assert WED not in dates

        # Empty API must not wipe existing cache
        dates2 = await ensure_window(
            session, days=3, force_latest=True, fetch_fn=lambda d: [], today=FRI
        )
        assert dates2[0] == FRI
        ladder = await build_ladder(session, owner_id, trade_dates=dates2)
        tickers = {e["ticker"] for e in ladder["days"][0]["entries"]}
        assert tickers == {"000555", "300001"}
        assert set(ladder["synced_tickers"]) >= {"000555", "300001", "600000"}

        await _purge(session)


async def test_history_persists_after_window_slides(factory):
    """Rows for a date must remain visible after the fetch window moves past it."""
    fixture = {
        TUE: [{"c": "600000", "n": "浦发银行", "lbc": 1}],
        THU: [{"c": "300001", "n": "特锐德", "lbc": 2}],
        FRI: [{"c": "000555", "n": "神州信息", "lbc": 1}],
        NEXT_MON: [{"c": "002226", "n": "江南化工", "lbc": 3}],
    }

    def fetch_fn(d: date):
        return normalize_zt_rows(fixture.get(d, []))

    async with factory() as session:
        await _purge(session)
        owner_id = (await _new_user(session)).id

        # "Today" = Friday: window covers FRI, THU, WED(empty skipped), TUE
        await ensure_window(session, days=3, force_latest=True, fetch_fn=fetch_fn, today=FRI)
        # "Next Monday": 3-day window is now NEXT_MON, FRI, THU — TUE slides out
        window = await ensure_window(
            session, days=3, force_latest=True, fetch_fn=fetch_fn, today=NEXT_MON
        )
        assert TUE not in window

        # Default view (no trade_dates) = all stored history, so TUE is still there
        ladder = await build_ladder(session, owner_id)
        shown = {d["date"] for d in ladder["days"]}
        assert {
            NEXT_MON.isoformat(),
            FRI.isoformat(),
            THU.isoformat(),
            TUE.isoformat(),
        } <= shown
        tue = next(d for d in ladder["days"] if d["date"] == TUE.isoformat())
        assert [e["ticker"] for e in tue["entries"]] == ["600000"]

        # Narrowing the view is display-only; the row is still stored
        narrow = await build_ladder(session, owner_id, days=1)
        assert len(narrow["days"]) == 1
        stored = (
            await session.execute(select(LimitUpEntry).where(LimitUpEntry.trade_date == TUE))
        ).scalars().all()
        assert len(stored) == 1

        await _purge(session)


async def test_lianban_group_not_truncated_at_500(factory):
    """The group must hold >500 names (old cap) so the whole window is selectable."""
    total = 650
    rows = [
        {
            "ticker": f"{100000 + i:06d}",
            "name": f"票{i}",
            "board_count": 1 + i % 3,
            "industry": "",
            "raw_json": {},
        }
        for i in range(total)
    ]
    async with factory() as session:
        await _purge(session)
        owner_id = (await _new_user(session)).id
        await upsert_entries(session, NEXT_TUE, rows)
        await session.commit()

        ladder = await build_ladder(session, owner_id, trade_dates=[NEXT_TUE])
        assert len(ladder["synced_tickers"]) == total

        await _purge(session)


async def test_lianban_group_cap_keeps_highest_boards(factory, monkeypatch):
    """Past the cap, the highest-board names must win (not arbitrary order)."""
    import finance_agent.limit_up.ladder as ladder_mod

    monkeypatch.setattr(ladder_mod, "GROUP_CAP", 50)
    group_cap = ladder_mod.GROUP_CAP
    rows = [
        {
            "ticker": f"{100000 + i:06d}",
            "name": f"低位{i}",
            "board_count": 1,
            "industry": "",
            "raw_json": {},
        }
        for i in range(group_cap + 20)
    ]
    rows.append(
        {"ticker": "688888", "name": "高位", "board_count": 9, "industry": "", "raw_json": {}}
    )

    async with factory() as session:
        await _purge(session)
        owner_id = (await _new_user(session)).id
        await upsert_entries(session, NEXT_TUE, rows)
        await session.commit()

        ladder = await build_ladder(session, owner_id, trade_dates=[NEXT_TUE])
        assert len(ladder["synced_tickers"]) == group_cap
        assert "688888" in ladder["synced_tickers"]

        await _purge(session)


async def test_upsert_entries_replaces_day(factory):
    d = date(2031, 3, 12)
    async with factory() as session:
        await session.execute(delete_entries_for(d))
        await session.commit()
        await upsert_entries(
            session,
            d,
            [{"ticker": "000001", "name": "A", "board_count": 1, "industry": "", "raw_json": {}}],
            fetched_at=datetime(2031, 3, 12, 16, 0, tzinfo=timezone.utc),
        )
        await session.commit()
        await upsert_entries(
            session,
            d,
            [{"ticker": "000002", "name": "B", "board_count": 2, "industry": "", "raw_json": {}}],
            fetched_at=datetime(2031, 3, 12, 17, 0, tzinfo=timezone.utc),
        )
        await session.commit()

        rows = (
            await session.execute(select(LimitUpEntry).where(LimitUpEntry.trade_date == d))
        ).scalars().all()
        assert len(rows) == 1
        assert rows[0].ticker == "000002"
        await session.execute(delete_entries_for(d))
        await session.commit()


def test_lianban_group_name_constant():
    assert LIANBAN_GROUP_NAME == "连板股"
    assert EMPTY_MARKER == "__empty__"
