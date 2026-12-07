"""A user's own recent operations (最近操作记录).

Backed by the persistent audit table, so history survives logout/page reloads and
each job-producing operation links to its stored result (job + report).
"""

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from finance_agent.api.activity import USER_HIDDEN_LABELS
from finance_agent.api.job_summaries import fetch_job_rows, summary_text
from finance_agent.api.schemas import RecentActivityJobOut, RecentActivityOut
from finance_agent.auth.deps import get_current_user
from finance_agent.db.models import ActivityLog, Job, User
from finance_agent.db.session import get_session

router = APIRouter(prefix="/activity", tags=["activity"])


@router.get("/recent", response_model=list[RecentActivityOut])
async def recent_activity(
    limit: int = Query(default=20, ge=1, le=50),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    logs = (
        await session.execute(
            select(ActivityLog)
            .where(
                ActivityLog.user_id == user.id,  # strictly the caller's own records
                ActivityLog.status_code < 400,
                ActivityLog.label.not_in(USER_HIDDEN_LABELS),
            )
            .order_by(ActivityLog.created_at.desc(), ActivityLog.id)
            .limit(limit)
        )
    ).scalars().all()

    job_ids: list[UUID] = []
    for log in logs:
        raw = (log.detail or {}).get("job_id")
        try:
            job_ids.append(UUID(str(raw))) if raw else None
        except ValueError:
            continue
    jobs: dict[UUID, tuple[Job, dict]] = {}
    if job_ids:
        for job, _owner, summary in await fetch_job_rows(
            session, Job.id.in_(job_ids), Job.owner_user_id == user.id
        ):
            jobs[job.id] = (job, summary)

    items: list[RecentActivityOut] = []
    for log in logs:
        detail = log.detail or {}
        job_out = None
        summary = str(detail.get("summary") or "")
        raw = detail.get("job_id")
        if raw:
            try:
                found = jobs.get(UUID(str(raw)))
            except ValueError:
                found = None
            if found is not None:
                job, job_summary = found
                job_out = RecentActivityJobOut(
                    id=job.id,
                    job_type=job.job_type,
                    status=job.status,
                    error_text=job.error_text,
                )
                summary = summary_text(job.job_type, job.status, job_summary) or summary
        items.append(
            RecentActivityOut(
                id=log.id,
                label=log.label,
                summary=summary,
                created_at=log.created_at,
                job=job_out,
            )
        )
    return items
