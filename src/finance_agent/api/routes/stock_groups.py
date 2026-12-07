"""CRUD for user-defined stock groups used in custom screening universes."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from finance_agent.api.schemas import (
    StockGroupCreateRequest,
    StockGroupOut,
    StockGroupPatchRequest,
    StockGroupTickersRequest,
)
from finance_agent.auth.deps import get_current_user
from finance_agent.db.models import StockGroup, User
from finance_agent.db.session import get_session
from finance_agent.limit_up.ladder import sync_lianban_group_from_store
from finance_agent.strategies.universe import MAX_UNIVERSE_TICKERS, normalize_tickers

router = APIRouter(prefix="/stock-groups", tags=["stock-groups"])


def _out(group: StockGroup) -> StockGroupOut:
    tickers = list(group.tickers or [])
    return StockGroupOut(
        id=group.id,
        name=group.name,
        description=group.description or "",
        tickers=tickers,
        ticker_count=len(tickers),
        created_at=group.created_at,
        updated_at=group.updated_at,
    )


def _normalize_group_tickers(raw: list[str] | None) -> list[str]:
    return normalize_tickers(list(raw or []))[:MAX_UNIVERSE_TICKERS]


async def _owned_group(
    group_id: UUID, user: User, session: AsyncSession
) -> StockGroup:
    group = await session.get(StockGroup, group_id)
    if group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Stock group not found")
    if group.owner_user_id != user.id and user.role != "admin":
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Not allowed to access this stock group"
        )
    return group


@router.get("", response_model=list[StockGroupOut])
async def list_stock_groups(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    # Keep the auto-managed 连板股 group fresh from stored 涨停聚焦 data so it is
    # selectable in 策略选股 without opening the 涨停聚焦 page first.
    await sync_lianban_group_from_store(session, user.id)
    rows = (
        await session.execute(
            select(StockGroup)
            .where(StockGroup.owner_user_id == user.id)
            .order_by(StockGroup.created_at.asc())
        )
    ).scalars().all()
    return [_out(row) for row in rows]


@router.post("", response_model=StockGroupOut, status_code=status.HTTP_201_CREATED)
async def create_stock_group(
    body: StockGroupCreateRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    name = body.name.strip()
    if not name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Name is required")
    group = StockGroup(
        owner_user_id=user.id,
        name=name,
        description=(body.description or "").strip(),
        tickers=_normalize_group_tickers(body.tickers),
    )
    session.add(group)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Stock group name already exists"
        ) from exc
    await session.refresh(group)
    return _out(group)


@router.get("/{group_id}", response_model=StockGroupOut)
async def get_stock_group(
    group_id: UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    return _out(await _owned_group(group_id, user, session))


@router.patch("/{group_id}", response_model=StockGroupOut)
async def patch_stock_group(
    group_id: UUID,
    body: StockGroupPatchRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    group = await _owned_group(group_id, user, session)
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Name is required")
        group.name = name
    if body.description is not None:
        group.description = body.description.strip()
    if body.tickers is not None:
        group.tickers = _normalize_group_tickers(body.tickers)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Stock group name already exists"
        ) from exc
    await session.refresh(group)
    return _out(group)


@router.post("/{group_id}/tickers", response_model=StockGroupOut)
async def add_stock_group_tickers(
    group_id: UUID,
    body: StockGroupTickersRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    group = await _owned_group(group_id, user, session)
    existing = list(group.tickers or [])
    seen = set(existing)
    for code in _normalize_group_tickers(body.tickers):
        if code not in seen:
            seen.add(code)
            existing.append(code)
    group.tickers = existing[:MAX_UNIVERSE_TICKERS]
    await session.commit()
    await session.refresh(group)
    return _out(group)


@router.post("/{group_id}/tickers/remove", response_model=StockGroupOut)
async def remove_stock_group_tickers(
    group_id: UUID,
    body: StockGroupTickersRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    group = await _owned_group(group_id, user, session)
    remove = set(_normalize_group_tickers(body.tickers))
    group.tickers = [t for t in (group.tickers or []) if t not in remove]
    await session.commit()
    await session.refresh(group)
    return _out(group)


@router.delete("/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_stock_group(
    group_id: UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    group = await _owned_group(group_id, user, session)
    await session.delete(group)
    await session.commit()
