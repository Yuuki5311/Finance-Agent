"""Fetch and cache Eastmoney limit-up pool rows (named-field mapping)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from typing import Any

import requests
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from finance_agent.db.models import LimitUpEntry
from finance_agent.strategies.universe import normalize_tickers

logger = logging.getLogger(__name__)

STALE_LATEST_HOURS = 6
MAX_CALENDAR_LOOKBACK = 60
EMPTY_MARKER = "__empty__"
EM_ZT_POOL_URL = "https://push2ex.eastmoney.com/getTopicZTPool"
FetchFn = Callable[[date], list[dict[str, Any]]]


def normalize_zt_rows(raw_rows: list[dict[str, Any]] | Any) -> list[dict[str, Any]]:
    """Normalize pool rows to ticker/name/board_count/industry.

    Accepts:
    - Eastmoney raw pool dicts (keys: c/n/lbc/hy/...)
    - Already-normalized dicts (ticker/name/board_count)
    - Chinese-column records (代码/名称/连板数) from fixtures
    """
    if raw_rows is None:
        return []

    if hasattr(raw_rows, "to_dict"):
        try:
            records = raw_rows.to_dict(orient="records")  # type: ignore[call-arg]
        except TypeError:
            records = list(raw_rows)
    else:
        records = list(raw_rows)

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in records:
        if not isinstance(row, dict):
            continue
        mapped = _map_pool_row(row)
        if mapped is None:
            continue
        ticker = mapped["ticker"]
        if ticker in seen or ticker == EMPTY_MARKER:
            continue
        seen.add(ticker)
        out.append(mapped)
    return out


def _map_pool_row(row: dict[str, Any]) -> dict[str, Any] | None:
    """Map one pool row using explicit field names (never positional)."""
    code_raw = row.get("c", row.get("代码", row.get("ticker", row.get("code", ""))))
    codes = normalize_tickers([str(code_raw)])
    if not codes:
        return None
    ticker = codes[0]

    board_raw = row.get("lbc", row.get("连板数", row.get("board_count", 1)))
    try:
        board_count = int(float(board_raw))
    except (TypeError, ValueError):
        board_count = 1
    if board_count < 1:
        board_count = 1

    name = str(row.get("n") or row.get("名称") or row.get("name") or "").strip()
    industry = str(row.get("hy") or row.get("所属行业") or row.get("industry") or "").strip()

    raw_json: dict[str, Any] = {}
    if "zdp" in row:
        raw_json["涨跌幅"] = row["zdp"]
    elif "涨跌幅" in row:
        raw_json["涨跌幅"] = row["涨跌幅"]
    if "p" in row:
        try:
            raw_json["最新价"] = float(row["p"]) / 1000.0
        except (TypeError, ValueError):
            pass
    elif "最新价" in row:
        raw_json["最新价"] = row["最新价"]
    if "hs" in row:
        raw_json["换手率"] = row["hs"]
    elif "换手率" in row:
        raw_json["换手率"] = row["换手率"]
    if "zbc" in row:
        raw_json["炸板次数"] = row["zbc"]
    elif "炸板次数" in row:
        raw_json["炸板次数"] = row["炸板次数"]
    zttj = row.get("zttj") or row.get("涨停统计")
    if isinstance(zttj, dict) and "days" in zttj and "ct" in zttj:
        raw_json["涨停统计"] = f"{zttj['days']}/{zttj['ct']}"
    elif isinstance(zttj, str):
        raw_json["涨停统计"] = zttj

    return {
        "ticker": ticker,
        "name": name[:64],
        "board_count": board_count,
        "industry": industry[:64],
        "raw_json": raw_json,
    }


def fetch_zt_pool(trade_date: date) -> list[dict[str, Any]]:
    """Fetch Eastmoney 涨停股池 with named-field parsing (avoid AkShare column rename)."""
    date_str = trade_date.strftime("%Y%m%d")
    params = {
        "ut": "7eea3edcaed734bea9cbfc24409ed989",
        "dpt": "wz.ztzt",
        "Pageindex": "0",
        "pagesize": "10000",
        "sort": "fbt:asc",
        "date": date_str,
    }
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "Referer": "https://quote.eastmoney.com/ztb/detail",
    }
    response = requests.get(EM_ZT_POOL_URL, params=params, headers=headers, timeout=30)
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data")
    if not data:
        return []
    pool = data.get("pool") or []
    if not pool:
        return []
    # Note: response `qdate` is the latest quote session, NOT the filtered pool date.
    # Attribution must use the requested `date` parameter.
    return normalize_zt_rows(pool)


async def upsert_entries(
    session: AsyncSession,
    trade_date: date,
    rows: list[dict[str, Any]],
    *,
    fetched_at: datetime | None = None,
) -> int:
    """Replace all real entries for ``trade_date`` with ``rows``."""
    when = fetched_at or datetime.now(timezone.utc)
    await session.execute(delete(LimitUpEntry).where(LimitUpEntry.trade_date == trade_date))
    for row in rows:
        session.add(
            LimitUpEntry(
                trade_date=trade_date,
                ticker=row["ticker"],
                name=row.get("name") or "",
                board_count=int(row["board_count"]),
                industry=row.get("industry") or "",
                raw_json=row.get("raw_json") or {},
                fetched_at=when,
            )
        )
    await session.flush()
    return len(rows)


async def _latest_fetched_at(session: AsyncSession, trade_date: date) -> datetime | None:
    return (
        await session.execute(
            select(func.max(LimitUpEntry.fetched_at)).where(LimitUpEntry.trade_date == trade_date)
        )
    ).scalar_one_or_none()


async def _real_row_count(session: AsyncSession, trade_date: date) -> int:
    return int(
        (
            await session.execute(
                select(func.count())
                .select_from(LimitUpEntry)
                .where(
                    LimitUpEntry.trade_date == trade_date,
                    LimitUpEntry.ticker != EMPTY_MARKER,
                )
            )
        ).scalar_one()
        or 0
    )


async def _mark_empty(session: AsyncSession, trade_date: date, when: datetime) -> None:
    await session.execute(delete(LimitUpEntry).where(LimitUpEntry.trade_date == trade_date))
    session.add(
        LimitUpEntry(
            trade_date=trade_date,
            ticker=EMPTY_MARKER,
            name="",
            board_count=0,
            industry="",
            raw_json={"empty": True},
            fetched_at=when,
        )
    )
    await session.flush()


def _is_stale(fetched_at: datetime | None, *, now: datetime) -> bool:
    if fetched_at is None:
        return True
    if fetched_at.tzinfo is None:
        fetched_at = fetched_at.replace(tzinfo=timezone.utc)
    return (now - fetched_at) > timedelta(hours=STALE_LATEST_HOURS)


async def ensure_window(
    session: AsyncSession,
    *,
    days: int = 15,
    force_latest: bool = False,
    fetch_fn: FetchFn | None = None,
    today: date | None = None,
) -> list[date]:
    """Ensure up to ``days`` trading dates with real zt-pool rows (newest first).

    Empty API responses do **not** wipe existing non-empty cache (treat as fetch miss).
    Weekend calendar days are skipped; weekdays with a confirmed empty pool are skipped
    in the returned window so the ladder only shows dates that have stocks.
    """
    days = max(1, min(int(days), 30))
    fetch = fetch_fn or fetch_zt_pool
    now = datetime.now(timezone.utc)
    cursor = today or date.today()
    collected: list[date] = []
    looked = 0

    while len(collected) < days and looked < MAX_CALENDAR_LOOKBACK:
        looked += 1
        if cursor.weekday() >= 5:  # Sat/Sun
            cursor -= timedelta(days=1)
            continue

        existing_at = await _latest_fetched_at(session, cursor)
        real_count = await _real_row_count(session, cursor)
        is_newest_needed = len(collected) == 0

        need_fetch = False
        if force_latest and is_newest_needed:
            need_fetch = True
        elif real_count == 0 and (existing_at is None or _is_stale(existing_at, now=now)):
            need_fetch = True
        elif is_newest_needed and _is_stale(existing_at, now=now):
            need_fetch = True

        if need_fetch:
            try:
                rows = fetch(cursor)
            except Exception:
                logger.exception("limit-up fetch failed for %s", cursor)
                rows = None  # hard failure

            if rows is None:
                # Network/parse error: keep cache; if nothing cached, skip day
                if real_count > 0:
                    collected.append(cursor)
                cursor -= timedelta(days=1)
                continue

            if rows:
                await upsert_entries(session, cursor, rows, fetched_at=now)
                real_count = len(rows)
            else:
                # Empty pool: only mark empty when we had no real cache to preserve
                if real_count == 0:
                    await _mark_empty(session, cursor, now)
                else:
                    logger.warning(
                        "limit-up empty response for %s; keeping %s cached rows",
                        cursor,
                        real_count,
                    )

        if real_count > 0:
            collected.append(cursor)

        cursor -= timedelta(days=1)

    await session.commit()
    return collected
