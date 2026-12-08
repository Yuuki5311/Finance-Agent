"""User-facing invite code management."""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from finance_agent.api.schemas import InviteCreateRequest, InviteListOut, InviteOut
from finance_agent.auth.deps import get_current_user
from finance_agent.clock import SHANGHAI
from finance_agent.db.models import InviteCode, User
from finance_agent.db.session import get_session
from finance_agent.invites import MONTHLY_QUOTA, InviteError, create_invite, monthly_created_count

router = APIRouter(prefix="/invites", tags=["invites"])


def _status(row: InviteCode) -> str:
    if row.revoked_at is not None:
        return "revoked"
    if row.used_at is not None or row.used_by is not None:
        return "used"
    return "available"


def _out(row: InviteCode) -> InviteOut:
    return InviteOut(
        id=row.id,
        code=row.code,
        created_at=row.created_at,
        used_at=row.used_at,
        used_by=row.used_by,
        revoked_at=row.revoked_at,
        note=row.note,
        status=_status(row),
    )


@router.get("", response_model=InviteListOut)
async def list_my_invites(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    rows = (
        (
            await session.execute(
                select(InviteCode)
                .where(InviteCode.created_by == user.id)
                .order_by(InviteCode.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    used = await monthly_created_count(session, user.id)
    return InviteListOut(
        month_quota=MONTHLY_QUOTA,
        month_used=used,
        month_remaining=max(0, MONTHLY_QUOTA - used),
        items=[_out(r) for r in rows],
    )


@router.post("", response_model=InviteOut, status_code=status.HTTP_201_CREATED)
async def create_my_invite(
    body: InviteCreateRequest | None = None,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Account disabled")
    try:
        row = await create_invite(session, created_by=user.id, note=(body.note if body else None))
        await session.commit()
    except InviteError as exc:
        await session.rollback()
        raise HTTPException(exc.status_code, exc.message) from exc
    await session.refresh(row)
    return _out(row)


@router.post("/{invite_id}/revoke", response_model=InviteOut)
async def revoke_my_invite(
    invite_id: UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    row = await session.get(InviteCode, invite_id)
    if row is None or row.created_by != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invite not found")
    if row.used_at is not None or row.used_by is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "已使用的邀请码不能作废")
    if row.revoked_at is not None:
        return _out(row)
    row.revoked_at = datetime.now(SHANGHAI)
    await session.commit()
    await session.refresh(row)
    return _out(row)
