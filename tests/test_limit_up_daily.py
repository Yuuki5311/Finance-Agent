"""Scheduled 15:30 refresh of the 涨停池 (no network; 2031 dates like the other limit-up tests)."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from finance_agent.db import session as db_session
from finance_agent.db.models import LimitUpEntry
from finance_agent.limit_up.daily import refresh_limit_up_daily
from finance_agent.limit_up.ingest import normalize_zt_rows, upsert_entries
from finance_agent.worker.settings import WorkerSettings
from tests.test_limit_up_ingest import FRI, _purge, factory  # noqa: F401


@pytest.fixture(autouse=True)
def _test_session_factory(monkeypatch, factory):  # noqa: F811
    # refresh_limit_up_daily uses the process-wide factory; point it at the test engine.
    monkeypatch.setattr(db_session, "async_session_factory", factory)


INTRADAY = [{"c": "000555", "n": "甲", "lbc": 1}]
FINAL = INTRADAY + [{"c": "300001", "n": "乙", "lbc": 2}, {"c": "600000", "n": "丙", "lbc": 1}]


async def _real_rows(session, d):
    return (
        await session.execute(
            select(func.count()).select_from(LimitUpEntry).where(
                LimitUpEntry.trade_date == d, LimitUpEntry.ticker != "__empty__"
            )
        )
    ).scalar_one()


async def test_daily_refresh_replaces_intraday_snapshot(factory):  # noqa: F811
    async with factory() as session:
        await _purge(session)
        # 盘中 10:00 拉到的不完整快照
        await upsert_entries(
            session, FRI, normalize_zt_rows(INTRADAY),
            fetched_at=datetime.now(UTC) - timedelta(hours=5),
        )
        await session.commit()

    status = await refresh_limit_up_daily(today=FRI, fetch=lambda d: FINAL)
    assert status == "ok"

    async with factory() as session:
        assert await _real_rows(session, FRI) == 3
        await _purge(session)


async def test_daily_refresh_keeps_cache_on_provider_error(factory):  # noqa: F811
    async with factory() as session:
        await _purge(session)
        await upsert_entries(session, FRI, normalize_zt_rows(INTRADAY))
        await session.commit()

    def boom(d):
        raise RuntimeError("eastmoney down")

    assert await refresh_limit_up_daily(today=FRI, fetch=boom) == "fetch_failed"

    async with factory() as session:
        assert await _real_rows(session, FRI) == 1
        await _purge(session)


async def test_daily_refresh_empty_response_keeps_cached_rows(factory):  # noqa: F811
    async with factory() as session:
        await _purge(session)
        await upsert_entries(session, FRI, normalize_zt_rows(FINAL))
        await session.commit()

    assert await refresh_limit_up_daily(today=FRI, fetch=lambda d: []) == "empty"

    async with factory() as session:
        assert await _real_rows(session, FRI) == 3
        await _purge(session)


def test_cron_runs_weekdays_1530_in_shanghai_time():
    job = next(j for j in WorkerSettings.cron_jobs if getattr(j, "name", None) == "limit_up_daily")
    assert job.hour == 15 and job.minute == 30
    assert job.weekday == {0, 1, 2, 3, 4}
    assert str(WorkerSettings.timezone) == "Asia/Shanghai"
    assert refresh_limit_up_daily in WorkerSettings.functions
