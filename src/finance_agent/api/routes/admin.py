"""Admin-only console API: every user, their jobs/strategies/groups and audit log."""

from datetime import date, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from finance_agent.api.activity import FEATURE_BY_LABEL, FEATURE_ORDER, build_summary
from finance_agent.api.job_summaries import fetch_job_rows
from finance_agent.api.routes.stock_groups import _out as stock_group_out
from finance_agent.api.schemas import (
    DEFAULT_STRATEGY_CATEGORY,
    ActivityLogOut,
    ActivityLogPage,
    AdminCountItem,
    AdminDailyPoint,
    AdminJobOut,
    AdminJobPage,
    AdminInviteOut,
    AdminInvitePage,
    AdminLlmBalanceOut,
    AdminLlmBalanceSnapshotOut,
    AdminLlmBucket,
    AdminLlmCostOut,
    AdminLlmDailyPoint,
    AdminLlmSummary,
    AdminLlmUserCost,
    AdminOverviewOut,
    AdminTopUser,
    AdminUserOut,
    AdminUserStatsOut,
    AdminUserStatsPage,
    AdminUserStrategiesOut,
    StockGroupOut,
    StrategyListItemOut,
    StrategyVersionOut,
)
from finance_agent.auth.deps import require_admin
from finance_agent.clock import SHANGHAI
from finance_agent.config import get_settings
from finance_agent.db.models import (
    ActivityLog,
    InviteCode,
    Job,
    LlmBalanceSnapshot,
    LlmCallLog,
    StockGroup,
    Strategy,
    StrategyVersion,
    User,
)
from finance_agent.db.session import get_session
from finance_agent.limit_up.ladder import LIANBAN_GROUP_NAME
from finance_agent.llm.balance import BalanceConfigError, fetch_and_store_balance

# Hidden from /docs and /openapi.json (both publicly reachable) on purpose.
router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin)],
    include_in_schema=False,
)


# 「连板股」由涨停聚焦自动维护，是系统组而不是用户自定义股票组，管理员视图里不呈现。
def _custom_groups():
    return StockGroup.name != LIANBAN_GROUP_NAME


JOB_TYPES = {
    "single_stock_analysis",
    "strategy_screen",
    "strategy_backtest",
    "strategy_eval_compare",
}


async def _user_or_404(user_id: UUID, session: AsyncSession) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    return user


@router.get("/users", response_model=list[AdminUserOut])
async def list_users(session: AsyncSession = Depends(get_session)):
    users = (
        (await session.execute(select(User).order_by(User.created_at.asc())))
        .scalars()
        .all()
    )

    async def counts(model, column) -> dict[UUID, int]:
        rows = (
            await session.execute(select(column, func.count()).group_by(column))
        ).all()
        return {owner: n for owner, n in rows}

    strategies = await counts(Strategy, Strategy.owner_user_id)
    jobs = await counts(Job, Job.owner_user_id)
    group_rows = (
        await session.execute(
            select(StockGroup.owner_user_id, func.count())
            .where(_custom_groups())
            .group_by(StockGroup.owner_user_id)
        )
    ).all()
    groups = {owner: n for owner, n in group_rows}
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
    total = await session.scalar(
        select(func.count()).select_from(ActivityLog).where(*filters)
    )
    rows = (
        (
            await session.execute(
                select(ActivityLog)
                .where(*filters)
                .order_by(ActivityLog.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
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
                summary=build_summary(
                    r.label,
                    (r.detail or {}).get("request")
                    if isinstance(r.detail, dict)
                    else None,
                ),
                feature=FEATURE_BY_LABEL.get(r.label),
                created_at=r.created_at,
            )
            for r in rows
        ],
    )


@router.get("/users/{user_id}/strategies", response_model=list[StrategyListItemOut])
async def user_strategies(user_id: UUID, session: AsyncSession = Depends(get_session)):
    await _user_or_404(user_id, session)
    strategies = (
        (
            await session.execute(
                select(Strategy)
                .where(Strategy.owner_user_id == user_id)
                .order_by(Strategy.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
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
async def user_stock_groups(
    user_id: UUID, session: AsyncSession = Depends(get_session)
):
    await _user_or_404(user_id, session)
    rows = (
        (
            await session.execute(
                select(StockGroup)
                .where(StockGroup.owner_user_id == user_id, _custom_groups())
                .order_by(StockGroup.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    return [stock_group_out(row) for row in rows]


# ---------------------------------------------------------------- statistics

TZ = SHANGHAI


def _local_day():
    """SQL expression: the Asia/Shanghai calendar day of an activity row."""
    return func.date(func.timezone("Asia/Shanghai", ActivityLog.created_at))


def _date_range(days: int) -> list[date]:
    today = datetime.now(TZ).date()
    return [today - timedelta(days=i) for i in range(days - 1, -1, -1)]


def _range_start(dates: list[date]) -> datetime:
    return datetime.combine(dates[0], datetime.min.time(), tzinfo=TZ)


def _member_ids_subq():
    return select(User.id).where(User.role != "admin")


def _is_feature_op():
    """Successful operations that map to a product feature (login/register excluded)."""
    return (ActivityLog.status_code < 400) & ActivityLog.label.in_(
        list(FEATURE_BY_LABEL)
    )


def _feature_counts(rows) -> list[AdminCountItem]:
    totals: dict[str, int] = {}
    for label, n in rows:
        feature = FEATURE_BY_LABEL.get(label)
        if feature:
            totals[feature] = totals.get(feature, 0) + n
    order = {name: i for i, name in enumerate(FEATURE_ORDER)}
    return [
        AdminCountItem(name=k, count=v)
        for k, v in sorted(
            totals.items(), key=lambda kv: (-kv[1], order.get(kv[0], 99))
        )
    ]


@router.get("/stats/overview", response_model=AdminOverviewOut)
async def stats_overview(
    days: int = Query(default=14, ge=7, le=90),
    session: AsyncSession = Depends(get_session),
):
    """Platform-wide activity of ordinary users (admin accounts are excluded)."""
    dates = _date_range(days)
    start = _range_start(dates)
    members = _member_ids_subq()
    in_members = ActivityLog.user_id.in_(members)
    day = _local_day()

    user_count = await session.scalar(
        select(func.count()).select_from(User).where(User.role != "admin")
    )
    strategy_count = await session.scalar(
        select(func.count())
        .select_from(Strategy)
        .where(Strategy.owner_user_id.in_(members))
    )
    group_count = await session.scalar(
        select(func.count())
        .select_from(StockGroup)
        .where(StockGroup.owner_user_id.in_(members), _custom_groups())
    )
    job_count = await session.scalar(
        select(func.count()).select_from(Job).where(Job.owner_user_id.in_(members))
    )
    op_count = await session.scalar(
        select(func.count())
        .select_from(ActivityLog)
        .where(in_members, _is_feature_op())
    )

    per_day = {
        d: (ops, users)
        for d, ops, users in (
            await session.execute(
                select(
                    day,
                    func.count().filter(_is_feature_op()),
                    func.count(func.distinct(ActivityLog.user_id)),
                )
                .where(in_members, ActivityLog.created_at >= start)
                .group_by(day)
            )
        ).all()
    }
    daily = [
        AdminDailyPoint(
            date=d.isoformat(),
            ops=per_day.get(d, (0, 0))[0],
            active_users=per_day.get(d, (0, 0))[1],
        )
        for d in dates
    ]
    today_key = dates[-1]
    active_today = per_day.get(today_key, (0, 0))[1]
    week_start = _range_start(dates[-7:])
    active_7d = await session.scalar(
        select(func.count(func.distinct(ActivityLog.user_id))).where(
            in_members, ActivityLog.created_at >= week_start
        )
    )

    feature_rows = (
        await session.execute(
            select(ActivityLog.label, func.count())
            .where(in_members, _is_feature_op(), ActivityLog.created_at >= start)
            .group_by(ActivityLog.label)
        )
    ).all()

    job_types = (
        await session.execute(
            select(Job.job_type, func.count())
            .where(Job.owner_user_id.in_(members))
            .group_by(Job.job_type)
        )
    ).all()
    job_status = (
        await session.execute(
            select(Job.status, func.count())
            .where(Job.owner_user_id.in_(members))
            .group_by(Job.status)
        )
    ).all()

    top = (
        await session.execute(
            select(User.id, User.username, func.count().label("n"))
            .join(ActivityLog, ActivityLog.user_id == User.id)
            .where(
                User.role != "admin", _is_feature_op(), ActivityLog.created_at >= start
            )
            .group_by(User.id, User.username)
            .order_by(func.count().desc())
            .limit(5)
        )
    ).all()

    llm_summary = await _llm_summary(session, days)

    return AdminOverviewOut(
        days=days,
        user_count=user_count or 0,
        active_today=active_today,
        active_7d=active_7d or 0,
        strategy_count=strategy_count or 0,
        group_count=group_count or 0,
        job_count=job_count or 0,
        op_count=op_count or 0,
        daily=daily,
        features=_feature_counts(feature_rows),
        job_types=[AdminCountItem(name=n, count=c) for n, c in job_types],
        job_status=[AdminCountItem(name=n, count=c) for n, c in job_status],
        top_users=[AdminTopUser(user_id=i, username=u, ops=n) for i, u, n in top],
        llm_summary=llm_summary,
    )


@router.get("/stats/users", response_model=AdminUserStatsPage)
async def stats_users(
    days: int = Query(default=14, ge=7, le=90),
    session: AsyncSession = Depends(get_session),
):
    """Per-user activity: trend, features used, logins. One entry per ordinary user."""
    dates = _date_range(days)
    start = _range_start(dates)
    day = _local_day()
    users = (
        (
            await session.execute(
                select(User).where(User.role != "admin").order_by(User.created_at.asc())
            )
        )
        .scalars()
        .all()
    )

    async def counts(column) -> dict[UUID, int]:
        rows = (
            await session.execute(select(column, func.count()).group_by(column))
        ).all()
        return {owner: n for owner, n in rows}

    strategies = await counts(Strategy.owner_user_id)
    group_rows = (
        await session.execute(
            select(StockGroup.owner_user_id, func.count())
            .where(_custom_groups())
            .group_by(StockGroup.owner_user_id)
        )
    ).all()
    groups = {owner: n for owner, n in group_rows}
    jobs = await counts(Job.owner_user_id)

    ops_total = {
        uid: n
        for uid, n in (
            await session.execute(
                select(ActivityLog.user_id, func.count())
                .where(ActivityLog.user_id.is_not(None), _is_feature_op())
                .group_by(ActivityLog.user_id)
            )
        ).all()
    }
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
    login_count = {
        uid: n
        for uid, n in (
            await session.execute(
                select(ActivityLog.user_id, func.count())
                .where(
                    ActivityLog.user_id.is_not(None),
                    ActivityLog.label == "登录",
                    ActivityLog.status_code < 400,
                    ActivityLog.created_at >= start,
                )
                .group_by(ActivityLog.user_id)
            )
        ).all()
    }
    # per user per day: all audited rows count as "active", feature ops as operations
    daily_rows = (
        await session.execute(
            select(
                ActivityLog.user_id,
                day,
                func.count(),
                func.count().filter(_is_feature_op()),
            )
            .where(ActivityLog.user_id.is_not(None), ActivityLog.created_at >= start)
            .group_by(ActivityLog.user_id, day)
        )
    ).all()
    active_day_set: dict[UUID, set[date]] = {}
    daily_ops: dict[UUID, dict[date, int]] = {}
    for uid, d, _all, ops in daily_rows:
        active_day_set.setdefault(uid, set()).add(d)
        daily_ops.setdefault(uid, {})[d] = ops
    feature_rows: dict[UUID, list] = {}
    for uid, label, n in (
        await session.execute(
            select(ActivityLog.user_id, ActivityLog.label, func.count())
            .where(
                ActivityLog.user_id.is_not(None),
                _is_feature_op(),
                ActivityLog.created_at >= start,
            )
            .group_by(ActivityLog.user_id, ActivityLog.label)
        )
    ).all():
        feature_rows.setdefault(uid, []).append((label, n))

    items = []
    for u in users:
        series = [daily_ops.get(u.id, {}).get(d, 0) for d in dates]
        items.append(
            AdminUserStatsOut(
                user_id=u.id,
                username=u.username,
                is_active=u.is_active,
                created_at=u.created_at,
                last_active_at=last_active.get(u.id),
                strategy_count=strategies.get(u.id, 0),
                group_count=groups.get(u.id, 0),
                job_count=jobs.get(u.id, 0),
                ops_total=ops_total.get(u.id, 0),
                ops_range=sum(series),
                login_count=login_count.get(u.id, 0),
                active_days=len(active_day_set.get(u.id, ())),
                daily=series,
                features=_feature_counts(feature_rows.get(u.id, [])),
            )
        )
    items.sort(
        key=lambda i: (
            -i.ops_range,
            -(i.last_active_at.timestamp() if i.last_active_at else 0),
        )
    )
    return AdminUserStatsPage(
        days=days, dates=[d.isoformat() for d in dates], items=items
    )


@router.get("/strategies", response_model=list[AdminUserStrategiesOut])
async def strategies_by_user(session: AsyncSession = Depends(get_session)):
    """Every ordinary user with the strategies under their name (策略选股 module)."""
    users = (
        (
            await session.execute(
                select(User).where(User.role != "admin").order_by(User.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    strategies = (
        (await session.execute(select(Strategy).order_by(Strategy.created_at.desc())))
        .scalars()
        .all()
    )
    versions = (
        (
            await session.execute(
                select(StrategyVersion).order_by(StrategyVersion.version.desc())
            )
        )
        .scalars()
        .all()
    )
    latest: dict[UUID, StrategyVersion] = {}
    for v in versions:  # version desc: the first seen per strategy is the latest
        latest.setdefault(v.strategy_id, v)
    by_owner: dict[UUID, list[StrategyListItemOut]] = {}
    for strat in strategies:
        lv = latest.get(strat.id)
        by_owner.setdefault(strat.owner_user_id, []).append(
            StrategyListItemOut(
                id=strat.id,
                name=strat.name,
                description=strat.description,
                category=strat.category or DEFAULT_STRATEGY_CATEGORY,
                visibility=strat.visibility,
                created_at=strat.created_at,
                latest_version=StrategyVersionOut(
                    id=lv.id,
                    strategy_id=lv.strategy_id,
                    version=lv.version,
                    rules_json=lv.rules_json,
                    changelog=lv.changelog,
                    created_at=lv.created_at,
                )
                if lv
                else None,
            )
        )
    screen = {
        uid: (n, last)
        for uid, n, last in (
            await session.execute(
                select(Job.owner_user_id, func.count(), func.max(Job.created_at))
                .where(Job.job_type == "strategy_screen")
                .group_by(Job.owner_user_id)
            )
        ).all()
    }
    return [
        AdminUserStrategiesOut(
            user_id=u.id,
            username=u.username,
            created_at=u.created_at,
            is_active=u.is_active,
            screen_job_count=screen.get(u.id, (0, None))[0],
            last_screen_at=screen.get(u.id, (0, None))[1],
            strategies=by_owner.get(u.id, []),
        )
        for u in users
    ]


# ---------------------------------------------------------------- LLM cost / balance

PRICING_NOTE = (
    "费用为按 DeepSeek 官方美元单价、缓存命中/未命中与高峰/非高峰规则的估算值，"
    "精确费用自本功能上线后起计；非官方账单。"
)


def _llm_local_day():
    return func.date(func.timezone("Asia/Shanghai", LlmCallLog.created_at))


def _non_admin_llm_filter():
    return or_(User.id.is_(None), User.role != "admin")


def _money(value) -> float:
    return float(value or 0)


def _balance_out(row: LlmBalanceSnapshot) -> AdminLlmBalanceSnapshotOut:
    return AdminLlmBalanceSnapshotOut(
        id=row.id,
        provider=row.provider,
        currency=row.currency,
        total_balance=_money(row.total_balance),
        granted_balance=_money(row.granted_balance),
        topped_up_balance=_money(row.topped_up_balance),
        is_available=bool(row.is_available),
        created_at=row.created_at,
    )


def _is_low_balance(snap: LlmBalanceSnapshot | None, threshold: float) -> bool:
    if snap is None:
        return False
    if not snap.is_available:
        return True
    if (snap.currency or "").upper() == "USD":
        return _money(snap.total_balance) < threshold
    return False


async def _latest_balance(session: AsyncSession) -> LlmBalanceSnapshot | None:
    return (
        await session.execute(
            select(LlmBalanceSnapshot).order_by(LlmBalanceSnapshot.created_at.desc()).limit(1)
        )
    ).scalar_one_or_none()


async def _llm_cost_payload(session: AsyncSession, days: int) -> AdminLlmCostOut:
    dates = _date_range(days)
    start = _range_start(dates)
    today = dates[-1]
    day = _llm_local_day()

    daily_rows = (
        await session.execute(
            select(
                day,
                func.coalesce(func.sum(LlmCallLog.cost_usd), 0),
                func.count(),
                func.coalesce(func.sum(LlmCallLog.prompt_tokens), 0),
                func.coalesce(func.sum(LlmCallLog.completion_tokens), 0),
            )
            .select_from(LlmCallLog)
            .outerjoin(User, User.id == LlmCallLog.user_id)
            .where(LlmCallLog.created_at >= start, _non_admin_llm_filter())
            .group_by(day)
        )
    ).all()
    per_day = {
        d: (float(cost or 0), int(calls or 0), int(pt or 0), int(ct or 0))
        for d, cost, calls, pt, ct in daily_rows
    }
    daily = [
        AdminLlmDailyPoint(
            date=d.isoformat(),
            cost_usd=per_day.get(d, (0, 0, 0, 0))[0],
            calls=per_day.get(d, (0, 0, 0, 0))[1],
            prompt_tokens=per_day.get(d, (0, 0, 0, 0))[2],
            completion_tokens=per_day.get(d, (0, 0, 0, 0))[3],
        )
        for d in dates
    ]
    today_stats = per_day.get(today, (0.0, 0, 0, 0))
    period_cost = sum(p[0] for p in per_day.values())
    period_calls = sum(p[1] for p in per_day.values())
    period_pt = sum(p[2] for p in per_day.values())
    period_ct = sum(p[3] for p in per_day.values())

    async def buckets(column) -> list[AdminLlmBucket]:
        rows = (
            await session.execute(
                select(
                    column,
                    func.coalesce(func.sum(LlmCallLog.cost_usd), 0),
                    func.count(),
                    func.coalesce(func.sum(LlmCallLog.prompt_tokens), 0),
                    func.coalesce(func.sum(LlmCallLog.completion_tokens), 0),
                )
                .select_from(LlmCallLog)
                .outerjoin(User, User.id == LlmCallLog.user_id)
                .where(LlmCallLog.created_at >= start, _non_admin_llm_filter())
                .group_by(column)
            )
        ).all()
        items = [
            AdminLlmBucket(
                name=str(name or "未标注"),
                cost_usd=float(cost or 0),
                calls=int(calls or 0),
                prompt_tokens=int(pt or 0),
                completion_tokens=int(ct or 0),
            )
            for name, cost, calls, pt, ct in rows
        ]
        return sorted(items, key=lambda x: (-x.cost_usd, x.name))

    by_model = await buckets(LlmCallLog.model)
    by_feature = await buckets(LlmCallLog.feature)

    user_rows = (
        await session.execute(
            select(
                User.id,
                User.username,
                func.coalesce(func.sum(LlmCallLog.cost_usd), 0),
                func.count(),
            )
            .join(LlmCallLog, LlmCallLog.user_id == User.id)
            .where(User.role != "admin", LlmCallLog.created_at >= start)
            .group_by(User.id, User.username)
            .order_by(func.sum(LlmCallLog.cost_usd).desc())
            .limit(20)
        )
    ).all()
    by_user = [
        AdminLlmUserCost(
            user_id=uid,
            username=uname,
            cost_usd=float(cost or 0),
            calls=int(calls or 0),
        )
        for uid, uname, cost, calls in user_rows
    ]

    return AdminLlmCostOut(
        days=days,
        currency="USD",
        today_cost_usd=today_stats[0],
        period_cost_usd=period_cost,
        today_prompt_tokens=today_stats[2],
        today_completion_tokens=today_stats[3],
        period_prompt_tokens=period_pt,
        period_completion_tokens=period_ct,
        period_calls=period_calls,
        daily=daily,
        by_model=by_model,
        by_feature=by_feature,
        by_user=by_user,
        pricing_note=PRICING_NOTE,
    )


async def _llm_summary(session: AsyncSession, days: int) -> AdminLlmSummary:
    cost = await _llm_cost_payload(session, days)
    snap = await _latest_balance(session)
    threshold = get_settings().llm_balance_alert_usd
    return AdminLlmSummary(
        today_cost_usd=cost.today_cost_usd,
        period_cost_usd=cost.period_cost_usd,
        balance_total=_money(snap.total_balance) if snap else None,
        balance_currency=snap.currency if snap else None,
        low_balance=_is_low_balance(snap, threshold),
    )


@router.get("/stats/llm-cost", response_model=AdminLlmCostOut)
async def stats_llm_cost(
    days: int = Query(default=14, ge=7, le=90),
    session: AsyncSession = Depends(get_session),
):
    return await _llm_cost_payload(session, days)


@router.get("/stats/llm-balance", response_model=AdminLlmBalanceOut)
async def stats_llm_balance(
    days: int = Query(default=7, ge=1, le=90),
    session: AsyncSession = Depends(get_session),
):
    threshold = get_settings().llm_balance_alert_usd
    start = _range_start(_date_range(days))
    latest = await _latest_balance(session)
    history = (
        (
            await session.execute(
                select(LlmBalanceSnapshot)
                .where(LlmBalanceSnapshot.created_at >= start)
                .order_by(LlmBalanceSnapshot.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    return AdminLlmBalanceOut(
        latest=_balance_out(latest) if latest else None,
        low_balance=_is_low_balance(latest, threshold),
        alert_threshold_usd=threshold,
        history=[_balance_out(r) for r in history],
    )


@router.post("/stats/llm-balance/refresh", response_model=AdminLlmBalanceSnapshotOut)
async def refresh_llm_balance_admin(session: AsyncSession = Depends(get_session)):
    del session  # fetch_and_store_balance opens its own session
    try:
        snap = await fetch_and_store_balance()
    except BalanceConfigError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, f"DeepSeek balance fetch failed: {exc}"
        ) from exc
    return _balance_out(snap)


def _invite_status(row: InviteCode) -> str:
    if row.revoked_at is not None:
        return "revoked"
    if row.used_at is not None or row.used_by is not None:
        return "used"
    return "available"


@router.get("/invites", response_model=AdminInvitePage)
async def admin_list_invites(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
):
    total = await session.scalar(select(func.count()).select_from(InviteCode)) or 0
    rows = (
        (
            await session.execute(
                select(InviteCode).order_by(InviteCode.created_at.desc()).offset(offset).limit(limit)
            )
        )
        .scalars()
        .all()
    )
    user_ids = {r.created_by for r in rows} | {r.used_by for r in rows if r.used_by}
    names: dict[UUID, str] = {}
    if user_ids:
        for u in (
            await session.execute(select(User).where(User.id.in_(user_ids)))
        ).scalars():
            names[u.id] = u.username
    items = [
        AdminInviteOut(
            id=r.id,
            code=r.code,
            created_by=r.created_by,
            created_by_username=names.get(r.created_by, "—"),
            created_at=r.created_at,
            used_by=r.used_by,
            used_by_username=names.get(r.used_by) if r.used_by else None,
            used_at=r.used_at,
            revoked_at=r.revoked_at,
            note=r.note,
            status=_invite_status(r),
        )
        for r in rows
    ]
    return AdminInvitePage(total=int(total), items=items)
