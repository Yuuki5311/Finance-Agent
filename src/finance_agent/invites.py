"""Invite-code helpers: generate, quota, redeem."""

from __future__ import annotations

import secrets
import string
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from finance_agent.clock import SHANGHAI
from finance_agent.db.models import InviteCode

MONTHLY_QUOTA = 5
CODE_ALPHABET = string.ascii_uppercase + string.digits
CODE_LENGTH = 10


class InviteError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _month_bounds(now: datetime | None = None) -> tuple[datetime, datetime]:
    now = now or datetime.now(SHANGHAI)
    if now.tzinfo is None:
        now = now.replace(tzinfo=SHANGHAI)
    else:
        now = now.astimezone(SHANGHAI)
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if start.month == 12:
        end = start.replace(year=start.year + 1, month=1)
    else:
        end = start.replace(month=start.month + 1)
    return start, end


def generate_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


async def monthly_created_count(session: AsyncSession, user_id: UUID, now: datetime | None = None) -> int:
    start, end = _month_bounds(now)
    n = await session.scalar(
        select(func.count())
        .select_from(InviteCode)
        .where(
            InviteCode.created_by == user_id,
            InviteCode.created_at >= start,
            InviteCode.created_at < end,
        )
    )
    return int(n or 0)


async def create_invite(
    session: AsyncSession,
    *,
    created_by: UUID,
    note: str | None = None,
    now: datetime | None = None,
) -> InviteCode:
    used = await monthly_created_count(session, created_by, now=now)
    if used >= MONTHLY_QUOTA:
        raise InviteError(f"本月邀请码已达上限（{MONTHLY_QUOTA} 个）", status_code=429)
    cleaned = (note or "").strip()[:128] or None
    for _ in range(8):
        code = generate_code()
        exists = await session.scalar(select(InviteCode.id).where(InviteCode.code == code))
        if exists is None:
            row = InviteCode(code=code, created_by=created_by, note=cleaned)
            session.add(row)
            await session.flush()
            return row
    raise InviteError("无法生成唯一邀请码，请重试", status_code=500)


async def redeem_invite(
    session: AsyncSession,
    *,
    raw_code: str,
    user_id: UUID,
    now: datetime | None = None,
) -> InviteCode:
    code = (raw_code or "").strip().upper()
    if not code:
        raise InviteError("需要邀请码才能注册", status_code=403)
    row = await session.scalar(select(InviteCode).where(InviteCode.code == code))
    if row is None or row.revoked_at is not None:
        raise InviteError("邀请码无效或已作废", status_code=403)
    if row.used_at is not None or row.used_by is not None:
        raise InviteError("邀请码已被使用", status_code=403)
    stamp = now or datetime.now(SHANGHAI)
    row.used_by = user_id
    row.used_at = stamp
    await session.flush()
    return row
