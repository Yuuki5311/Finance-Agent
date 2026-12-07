"""涨停聚焦 — limit-up ladder + cell notes + 连板股 sync."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from finance_agent.api.schemas import (
    LimitUpLadderOut,
    LimitUpNoteOut,
    LimitUpNoteUpsertRequest,
    LimitUpRefreshRequest,
)
from finance_agent.auth.deps import get_current_user
from finance_agent.db.models import LimitUpNote, User
from finance_agent.db.session import get_session
from finance_agent.limit_up.ingest import ensure_window
from finance_agent.limit_up.ladder import build_ladder
from finance_agent.strategies.universe import normalize_tickers

router = APIRouter(prefix="/limit-up", tags=["limit-up"])


DEFAULT_FETCH_DAYS = 15


async def _ladder_response(
    session: AsyncSession,
    user: User,
    *,
    fetch_days: int,
    show_days: int | None,
    refresh: bool,
) -> LimitUpLadderOut:
    # Fetch only tops up the recent window (never deletes). Display shows ALL stored
    # history unless the caller narrows it with ``show_days``.
    await ensure_window(session, days=fetch_days, force_latest=refresh)
    payload = await build_ladder(session, user.id, days=show_days)
    return LimitUpLadderOut.model_validate(payload)


@router.get("/ladder", response_model=LimitUpLadderOut)
async def get_ladder(
    days: int | None = Query(default=None, ge=1, le=365),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    fetch_days = min(days, 30) if days else DEFAULT_FETCH_DAYS
    return await _ladder_response(
        session, user, fetch_days=fetch_days, show_days=days, refresh=False
    )


@router.post("/refresh", response_model=LimitUpLadderOut)
async def refresh_ladder(
    body: LimitUpRefreshRequest | None = None,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    fetch_days = body.days if body else DEFAULT_FETCH_DAYS
    return await _ladder_response(
        session, user, fetch_days=fetch_days, show_days=None, refresh=True
    )


@router.get("/notes", response_model=LimitUpNoteOut | None)
async def get_note(
    trade_date: date = Query(...),
    ticker: str = Query(..., min_length=1, max_length=32),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    codes = normalize_tickers([ticker])
    if not codes:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid ticker")
    row = (
        await session.execute(
            select(LimitUpNote).where(
                LimitUpNote.owner_user_id == user.id,
                LimitUpNote.trade_date == trade_date,
                LimitUpNote.ticker == codes[0],
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    return LimitUpNoteOut(
        trade_date=row.trade_date,
        ticker=row.ticker,
        board_count=row.board_count,
        note_text=row.note_text,
        updated_at=row.updated_at,
    )


@router.put("/notes", response_model=LimitUpNoteOut | None)
async def upsert_note(
    body: LimitUpNoteUpsertRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    codes = normalize_tickers([body.ticker])
    if not codes:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid ticker")
    ticker = codes[0]
    text = (body.note_text or "").strip()

    row = (
        await session.execute(
            select(LimitUpNote).where(
                LimitUpNote.owner_user_id == user.id,
                LimitUpNote.trade_date == body.trade_date,
                LimitUpNote.ticker == ticker,
            )
        )
    ).scalar_one_or_none()

    if not text:
        if row is not None:
            await session.delete(row)
            await session.commit()
        return None

    if row is None:
        row = LimitUpNote(
            owner_user_id=user.id,
            trade_date=body.trade_date,
            ticker=ticker,
            board_count=body.board_count,
            note_text=text,
        )
        session.add(row)
    else:
        row.note_text = text
        row.board_count = body.board_count

    await session.commit()
    await session.refresh(row)
    return LimitUpNoteOut(
        trade_date=row.trade_date,
        ticker=row.ticker,
        board_count=row.board_count,
        note_text=row.note_text,
        updated_at=row.updated_at,
    )
