import logging
from collections.abc import Awaitable, Callable
from uuid import UUID

from arq import create_pool
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from finance_agent.api.schemas import (
    JobCreatedOut,
    JobOut,
    ReportOut,
    SingleStockJobRequest,
    StrategyBacktestJobRequest,
    StrategyScreenJobRequest,
)
from finance_agent.auth.deps import get_current_user
from finance_agent.db.models import (
    Job,
    RunSnapshot,
    StockGroup,
    Strategy,
    StrategyVersion,
    User,
)
from finance_agent.db.session import get_session
from finance_agent.jobs.attachments import normalize_attachment_payloads
from finance_agent.strategies.universe import MAX_UNIVERSE_TICKERS, normalize_tickers
from finance_agent.worker.settings import redis_settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/jobs", tags=["jobs"])

Enqueue = Callable[[str], Awaitable[None]]


def normalize_strategy_version_ids(
    ids: list[UUID] | None, single: UUID | None
) -> list[UUID]:
    if ids is not None:
        return list(ids)
    return [single] if single is not None else []


async def get_enqueue() -> Enqueue:
    """Dependency returning a coroutine that enqueues `run_job` in ARQ.

    Tests override this to run the task inline.
    """

    async def _enqueue(job_id: str) -> None:
        pool = await create_pool(redis_settings())
        try:
            await pool.enqueue_job("run_job", job_id)
        finally:
            await pool.aclose()

    return _enqueue


async def _load_authorized_job(job_id: UUID, user: User, session: AsyncSession) -> Job:
    job = await session.get(Job, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    if job.owner_user_id != user.id and user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not allowed to access this job")
    return job


async def _authorized_strategy_version(
    version_id: UUID, user: User, session: AsyncSession
) -> StrategyVersion:
    ver = await session.get(StrategyVersion, version_id)
    if ver is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Strategy version not found")
    strat = await session.get(Strategy, ver.strategy_id)
    if strat is None or (strat.owner_user_id != user.id and user.role != "admin"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not allowed to use this strategy")
    return ver


@router.post("/single-stock", response_model=JobCreatedOut, status_code=status.HTTP_202_ACCEPTED)
async def create_single_stock_job(
    body: SingleStockJobRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    enqueue: Enqueue = Depends(get_enqueue),
):
    strategy_version_ids = normalize_strategy_version_ids(
        body.strategy_version_ids, body.strategy_version_id
    )
    for version_id in strategy_version_ids:
        await _authorized_strategy_version(version_id, user, session)
    try:
        attachments = normalize_attachment_payloads(
            [item.model_dump() for item in (body.attachments or [])]
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    context_text = (body.context_text or "").strip() or None
    job = Job(
        owner_user_id=user.id,
        job_type="single_stock_analysis",
        status="queued",
        input_json={
            "query": body.query,
            "context_text": context_text,
            "attachments": attachments,
            "strategy_version_ids": [str(version_id) for version_id in strategy_version_ids],
        },
        strategy_version_id=strategy_version_ids[0] if strategy_version_ids else None,
    )
    session.add(job)
    await session.commit()
    try:
        await enqueue(str(job.id))
    except Exception as exc:
        logger.exception("Failed to enqueue job %s", job.id)
        job.status = "failed"
        job.error_text = f"enqueue failed: {type(exc).__name__}: {exc}"
        await session.commit()
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Could not enqueue job")
    return JobCreatedOut(job_id=job.id)


@router.post(
    "/strategy-backtest",
    response_model=JobCreatedOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_strategy_backtest_job(
    body: StrategyBacktestJobRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    enqueue: Enqueue = Depends(get_enqueue),
):
    version_ids = list(body.strategy_version_ids or [])
    for version_id in version_ids:
        await _authorized_strategy_version(version_id, user, session)
    job = Job(
        owner_user_id=user.id,
        job_type="strategy_backtest",
        status="queued",
        input_json={
            "strategy_version_id": str(version_ids[0]),
            "strategy_version_ids": [str(v) for v in version_ids],
            "ticker": body.ticker.strip(),
            "start": body.start,
            "end": body.end,
            "notes": (body.notes or "").strip() or None,
            "orchestration_text": (body.notes or "").strip() or None,
        },
        strategy_version_id=version_ids[0],
    )
    session.add(job)
    await session.commit()
    try:
        await enqueue(str(job.id))
    except Exception as exc:
        logger.exception("Failed to enqueue job %s", job.id)
        job.status = "failed"
        job.error_text = f"enqueue failed: {type(exc).__name__}: {exc}"
        await session.commit()
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Could not enqueue job"
        )
    return JobCreatedOut(job_id=job.id)


@router.post(
    "/strategy-screen",
    response_model=JobCreatedOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_strategy_screen_job(
    body: StrategyScreenJobRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    enqueue: Enqueue = Depends(get_enqueue),
):
    for version_id in body.strategy_version_ids:
        await _authorized_strategy_version(version_id, user, session)
    universe = body.universe or "connect_sample"
    tickers = body.tickers
    stock_group_ids = list(body.stock_group_ids or [])
    if universe == "custom":
        merged: list[str] = []
        seen: set[str] = set()
        if stock_group_ids:
            rows = (
                await session.execute(
                    select(StockGroup).where(
                        StockGroup.owner_user_id == user.id,
                        StockGroup.id.in_(stock_group_ids),
                    )
                )
            ).scalars().all()
            found = {row.id for row in rows}
            missing = [gid for gid in stock_group_ids if gid not in found]
            if missing:
                raise HTTPException(
                    status.HTTP_404_NOT_FOUND,
                    "One or more stock groups were not found",
                )
            for row in rows:
                for code in normalize_tickers(list(row.tickers or [])):
                    if code not in seen:
                        seen.add(code)
                        merged.append(code)
        for code in normalize_tickers(tickers or []):
            if code not in seen:
                seen.add(code)
                merged.append(code)
        tickers = merged[:MAX_UNIVERSE_TICKERS]
        if not tickers:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Custom universe must contain at least one valid ticker "
                "(from stock groups and/or pasted codes)",
            )
    job = Job(
        owner_user_id=user.id,
        job_type="strategy_screen",
        status="queued",
        input_json={
            "strategy_version_ids": [
                str(version_id) for version_id in body.strategy_version_ids
            ],
            "start": body.start,
            "end": body.end,
            "universe": universe,
            "tickers": tickers,
            "stock_group_ids": [str(gid) for gid in stock_group_ids] or None,
            "sample_size": body.sample_size,
            "notes": (body.notes or "").strip() or None,
        },
        strategy_version_id=body.strategy_version_ids[0],
    )
    session.add(job)
    await session.commit()
    try:
        await enqueue(str(job.id))
    except Exception as exc:
        logger.exception("Failed to enqueue job %s", job.id)
        job.status = "failed"
        job.error_text = f"enqueue failed: {type(exc).__name__}: {exc}"
        await session.commit()
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Could not enqueue job"
        )
    return JobCreatedOut(job_id=job.id)


@router.get("/{job_id}", response_model=JobOut)
async def get_job(
    job_id: UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    job = await _load_authorized_job(job_id, user, session)
    result = job.result_json or {}
    if job.job_type == "strategy_screen":
        matches = [
            {
                "ticker": match.get("ticker"),
                "hit_dates": match.get("hit_dates") or [],
                "per_strategy": match.get("per_strategy") or [],
            }
            for match in result.get("matches") or []
        ]
        summary = {
            "universe": result.get("universe"),
            "universe_note": result.get("universe_note"),
            "sampled_tickers": result.get("sampled_tickers"),
            "matches": matches,
            "match_count": len(matches),
            "scanned": result.get("scanned"),
            "progress": result.get("progress"),
            "notes_plan": result.get("notes_plan"),
        }
    elif job.job_type == "strategy_backtest":
        metrics = result.get("metrics") or {}
        summary = {
            "ticker": result.get("ticker"),
            "strategy_direction": metrics.get("strategy_direction"),
            "strategy_return": metrics.get("strategy_return"),
            "buy_hold_direction": metrics.get("buy_hold_direction"),
            "buy_hold_return": metrics.get("buy_hold_return"),
            "trade_count": metrics.get("trade_count"),
            "critique_summary": (result.get("critique") or {}).get("summary"),
        }
    else:
        summary = (
            {
                "ticker": result.get("ticker"),
                "as_of": result.get("as_of"),
                "source_count": len(result.get("sources") or []),
            }
            if result
            else None
        )
    return JobOut(
        id=job.id,
        job_type=job.job_type,
        status=job.status,
        input=job.input_json,
        result_summary=summary,
        error_text=job.error_text,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


@router.get("/{job_id}/report", response_model=ReportOut)
async def get_job_report(
    job_id: UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    job = await _load_authorized_job(job_id, user, session)
    snap = (await session.execute(select(RunSnapshot).where(RunSnapshot.job_id == job_id))).scalar_one_or_none()
    if snap is None:
        if job.status == "failed":
            raise HTTPException(status.HTTP_409_CONFLICT, job.error_text or "Job failed")
        raise HTTPException(status.HTTP_409_CONFLICT, f"Report not ready (status: {job.status})")
    return ReportOut(job_id=job_id, report_markdown=snap.report_markdown, sources=snap.sources_json)
