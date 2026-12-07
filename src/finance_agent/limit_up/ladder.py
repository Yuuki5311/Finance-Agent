"""Build ladder DTO and sync the「连板股」stock group."""

from __future__ import annotations

from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from finance_agent.db.models import LimitUpEntry, LimitUpNote, StockGroup
from finance_agent.limit_up.ingest import EMPTY_MARKER
from finance_agent.strategies.universe import MAX_UNIVERSE_TICKERS, normalize_tickers

LIANBAN_GROUP_NAME = "连板股"
LIANBAN_GROUP_DESC = "涨停聚焦自动同步：最近15个交易日的涨停股（手动修改会被覆盖）"
BOARD_DISPLAY_CAP = 12
GROUP_SYNC_DAYS = 15  # 连板股组只取最近 N 个交易日，不随历史累积无限增长
MAX_HISTORY_DAYS = 365  # 表格最多展示的已存交易日数（数据本身永不删除）
# 与股票组/选股任务共用上限（约等于全 A 股），实际上不会再截断 15 日窗口内的连板股
GROUP_CAP = MAX_UNIVERSE_TICKERS


def _priority_tickers(entries: list[LimitUpEntry], dates: list[date]) -> list[str]:
    """Tickers from the newest ``GROUP_SYNC_DAYS`` of ``dates``, highest board first."""
    recent = set(sorted(dates, reverse=True)[:GROUP_SYNC_DAYS])
    ordered = sorted(
        (e for e in entries if e.trade_date in recent),
        key=lambda e: (-e.board_count, -e.trade_date.toordinal(), e.ticker),
    )
    return [e.ticker for e in ordered]


async def sync_lianban_group_from_store(
    session: AsyncSession, owner_id: UUID
) -> StockGroup | None:
    """Refresh the 连板股 group from already-stored data (no network fetch).

    Returns ``None`` (and creates nothing) when no 涨停 history is stored yet.
    """
    date_rows = (
        await session.execute(
            select(LimitUpEntry.trade_date)
            .where(LimitUpEntry.ticker != EMPTY_MARKER, LimitUpEntry.board_count >= 1)
            .group_by(LimitUpEntry.trade_date)
            .order_by(LimitUpEntry.trade_date.desc())
            .limit(GROUP_SYNC_DAYS)
        )
    ).all()
    dates = [r[0] for r in date_rows]
    if not dates:
        return None
    entries = (
        await session.execute(
            select(LimitUpEntry).where(
                LimitUpEntry.trade_date.in_(dates),
                LimitUpEntry.ticker != EMPTY_MARKER,
                LimitUpEntry.board_count >= 1,
            )
        )
    ).scalars().all()
    return await sync_lianban_group(session, owner_id, _priority_tickers(entries, dates))


async def sync_lianban_group(
    session: AsyncSession,
    owner_id: UUID,
    tickers: list[str],
) -> StockGroup:
    """Upsert owner stock group named 连板股 with the given tickers.

    ``tickers`` should already be priority-ordered (highest board / most recent
    first) so that, if the cap is ever hit, it drops the least relevant names.
    """
    codes = normalize_tickers(tickers)[:GROUP_CAP]
    codes = sorted(set(codes))
    row = (
        await session.execute(
            select(StockGroup).where(
                StockGroup.owner_user_id == owner_id,
                StockGroup.name == LIANBAN_GROUP_NAME,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = StockGroup(
            owner_user_id=owner_id,
            name=LIANBAN_GROUP_NAME,
            description=LIANBAN_GROUP_DESC,
            tickers=codes,
        )
        session.add(row)
    else:
        if list(row.tickers or []) == codes and row.description == LIANBAN_GROUP_DESC:
            return row  # unchanged: skip needless write
        row.tickers = codes
        row.description = LIANBAN_GROUP_DESC
    await session.commit()
    await session.refresh(row)
    return row


async def build_ladder(
    session: AsyncSession,
    owner_id: UUID,
    *,
    days: int | None = None,
    trade_dates: list[date] | None = None,
) -> dict:
    """Assemble ladder payload for the API/UI.

    Persistent history: when ``trade_dates`` is omitted, **every stored** trade date
    (newest first, capped at ``MAX_HISTORY_DAYS``) is shown. ``days`` only narrows the
    view; nothing here ever deletes stored rows.
    """
    limit = MAX_HISTORY_DAYS if days is None else max(1, min(int(days), MAX_HISTORY_DAYS))

    if trade_dates is None:
        # Only dates with real stocks (never empty placeholder columns)
        date_rows = (
            await session.execute(
                select(LimitUpEntry.trade_date)
                .where(
                    LimitUpEntry.ticker != EMPTY_MARKER,
                    LimitUpEntry.board_count >= 1,
                )
                .group_by(LimitUpEntry.trade_date)
                .order_by(LimitUpEntry.trade_date.desc())
                .limit(limit)
            )
        ).all()
        trade_dates = [r[0] for r in date_rows]
    else:
        trade_dates = list(trade_dates)[:limit]

    if not trade_dates:
        group = await sync_lianban_group(session, owner_id, [])
        return {
            "as_of": None,
            "days": [],
            "max_board": 1,
            "group_id": group.id,
            "synced_tickers": [],
        }

    entries = (
        await session.execute(
            select(LimitUpEntry).where(
                LimitUpEntry.trade_date.in_(trade_dates),
                LimitUpEntry.ticker != EMPTY_MARKER,
                LimitUpEntry.board_count >= 1,
            )
        )
    ).scalars().all()

    note_keys = (
        await session.execute(
            select(LimitUpNote.trade_date, LimitUpNote.ticker).where(
                LimitUpNote.owner_user_id == owner_id,
                LimitUpNote.trade_date.in_(trade_dates),
            )
        )
    ).all()
    noted = {(d, t) for d, t in note_keys}

    by_date: dict[date, list[LimitUpEntry]] = {d: [] for d in trade_dates}
    max_board = 1
    for entry in entries:
        by_date.setdefault(entry.trade_date, []).append(entry)
        if entry.board_count > max_board:
            max_board = entry.board_count

    # 连板股 group = recent window only, priority-ordered (high board first, newest first)
    group_tickers = _priority_tickers(list(entries), list(trade_dates))

    display_max = min(max(max_board, 1), BOARD_DISPLAY_CAP)

    day_payload = []
    for d in trade_dates:
        cells = []
        for entry in sorted(by_date.get(d, []), key=lambda e: (-e.board_count, e.ticker)):
            board = entry.board_count
            if board > BOARD_DISPLAY_CAP:
                board = BOARD_DISPLAY_CAP  # bucket visually as 12+
            cells.append(
                {
                    "ticker": entry.ticker,
                    "name": entry.name or entry.ticker,
                    "board_count": entry.board_count,
                    "display_board": board,
                    "industry": entry.industry or "",
                    "has_note": (entry.trade_date, entry.ticker) in noted,
                }
            )
        day_payload.append({"date": d.isoformat(), "entries": cells})

    group = await sync_lianban_group(session, owner_id, group_tickers)
    as_of = trade_dates[0].isoformat() if trade_dates else None
    return {
        "as_of": as_of,
        "days": day_payload,
        "max_board": display_max,
        "group_id": group.id,
        "synced_tickers": list(group.tickers or []),
    }
