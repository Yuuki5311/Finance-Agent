"""Admin-only console API: every user, their jobs/strategies/groups and audit log."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from finance_agent.api.job_summaries import fetch_job_rows
from finance_agent.api.routes.stock_groups import _out as stock_group_out
from finance_agent.api.schemas import (
    DEFAULT_STRATEGY_CATEGORY,
    ActivityLogOut,
    ActivityLogPage,
    AdminJobOut,
    AdminJobPage,
    AdminUserOut,
    StockGroupOut,
    StrategyListItemOut,
    StrategyVersionOut,
)
from finance_agent.auth.deps import require_admin
from finance_agent.db.models import (
    ActivityLog,
    Job,
    StockGroup,
    Strategy,
    StrategyVersion,
    User,
)
from finance_agent.db.session import get_session

# Hidden from /docs and /openapi.json (both publicly reachable) on purpose.
router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin)],
    include_in_schema=False,
)

JOB_TYPES = {"single_stock_analysis", "strategy_screen", "strategy_backtest"}


async def _user_or_404(user_id: UUID, session: AsyncSession) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    return user


@router.get("/users", response_model=list[AdminUserOut])
async def list_users(session: AsyncSession = Depends(get_session)):
    users = (await session.execute(select(User).order_by(User.created_at.asc()))).scalars().all()

    async def counts(model, column) -> dict[UUID, int]:
        rows = (await session.execute(select(column, func.count()).group_by(column))).all()
        return {owner: n for owner, n in rows}

    strategies = await counts(Strategy, Strategy.owner_user_id)
    jobs = await counts(Job, Job.owner_user_id)
    groups = await counts(StockGroup, StockGroup.owner_user_id)
    last_active = {
        uid: ts
        for uid, ts in (
            await session.execute(
                select(ActivityLog.user_id, func.max(ActivityLog.created_at))
                .where(ActivityLog.user_id.is_not(None))
                .group_by(ActivityLog.user_id)
            )
        ).all()
    }
    return [
        AdminUserOut(
            id=u.id,
            username=u.username,
            role=u.role,
            is_active=u.is_active,
            created_at=u.created_at,
            strategy_count=strategies.get(u.id, 0),
            job_count=jobs.get(u.id, 0),
            group_count=groups.get(u.id, 0),
            last_active_at=last_active.get(u.id),
        )
        for u in users
    ]


@router.get("/jobs", response_model=AdminJobPage)
async def list_jobs(
    user_id: UUID | None = None,
    job_type: str | None = Query(default=None),
    job_status: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
):
    if job_type is not None and job_type not in JOB_TYPES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown job_type")
    filters = []
    if user_id is not None:
        filters.append(Job.owner_user_id == user_id)
    if job_type is not None:
        filters.append(Job.job_type == job_type)
    if job_status is not None:
        filters.append(Job.status == job_status)

    total = await session.scalar(select(func.count()).select_from(Job).where(*filters))
    rows = await fetch_job_rows(session, *filters, limit=limit, offset=offset)
    items = [
        AdminJobOut(
            id=job.id,
            owner_user_id=job.owner_user_id,
            owner_username=owner_username,
            job_type=job.job_type,
            status=job.status,
            created_at=job.created_at,
            updated_at=job.updated_at,
            error_text=job.error_text,
            summary=summary,
        )
        for job, owner_username, summary in rows
    ]
    return AdminJobPage(total=total or 0, items=items)


@router.get("/activity", response_model=ActivityLogPage)
async def list_activity(
    user_id: UUID | None = None,
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
):
    filters = []
    if user_id is not None:
        filters.append(ActivityLog.user_id == user_id)
    if q:
        like = f"%{q.strip()}%"
        filters.append(ActivityLog.label.ilike(like) | ActivityLog.path.ilike(like))
    total = await session.scalar(select(func.count()).select_from(ActivityLog).where(*filters))
    rows = (
        await session.execute(
            select(ActivityLog)
            .where(*filters)
            .order_by(ActivityLog.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
    ).scalars().all()
    return ActivityLogPage(
        total=total or 0,
        items=[
            ActivityLogOut(
                id=r.id,
                user_id=r.user_id,
                username=r.username,
                method=r.method,
                path=r.path,
                status_code=r.status_code,
                label=r.label,
                detail=r.detail,
                created_at=r.created_at,
            )
            for r in rows
        ],
    )


@router.get("/users/{user_id}/strategies", response_model=list[StrategyListItemOut])
async def user_strategies(user_id: UUID, session: AsyncSession = Depends(get_session)):
    await _user_or_404(user_id, session)
    strategies = (
        await session.execute(
            select(Strategy)
            .where(Strategy.owner_user_id == user_id)
            .order_by(Strategy.created_at.desc())
        )
    ).scalars().all()
    out: list[StrategyListItemOut] = []
    for strat in strategies:
        latest = (
            await session.execute(
                select(StrategyVersion)
                .where(StrategyVersion.strategy_id == strat.id)
                .order_by(StrategyVersion.version.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        out.append(
            StrategyListItemOut(
                id=strat.id,
                name=strat.name,
                description=strat.description,
                category=strat.category or DEFAULT_STRATEGY_CATEGORY,
                visibility=strat.visibility,
                created_at=strat.created_at,
                latest_version=StrategyVersionOut(
                    id=latest.id,
                    strategy_id=latest.strategy_id,
                    version=latest.version,
                    rules_json=latest.rules_json,
                    changelog=latest.changelog,
                    created_at=latest.created_at,
                )
                if latest
                else None,
            )
        )
    return out


@router.get("/users/{user_id}/stock-groups", response_model=list[StockGroupOut])
async def user_stock_groups(user_id: UUID, session: AsyncSession = Depends(get_session)):
    await _user_or_404(user_id, session)
    rows = (
        await session.execute(
            select(StockGroup)
            .where(StockGroup.owner_user_id == user_id)
            .order_by(StockGroup.created_at.asc())
        )
    ).scalars().all()
    return [stock_group_out(row) for row in rows]
