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
    PromotionAcceptOut,
    PromotionDraftPatchRequest,
    PromotionOut,
    ReportOut,
    SingleStockJobRequest,
    StrategyBacktestJobRequest,
    StrategyScreenJobRequest,
)
from finance_agent.strategies.draft_patch import diff_summary
from finance_agent.strategies.dsl import StrategyRules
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
            "enable_research_debate": bool(body.enable_research_debate),
            "debate_top_n": int(body.debate_top_n),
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
        matches = []
        for match in result.get("matches") or []:
            item = {
                "ticker": match.get("ticker"),
                "hit_dates": match.get("hit_dates") or [],
                "per_strategy": match.get("per_strategy") or [],
            }
            if match.get("research") is not None:
                item["research"] = match.get("research")
            matches.append(item)
        summary = {
            "universe": result.get("universe"),
            "universe_note": result.get("universe_note"),
            "sampled_tickers": result.get("sampled_tickers"),
            "matches": matches,
            "match_count": len(matches),
            "scanned": result.get("scanned"),
            "progress": result.get("progress"),
            "notes_plan": result.get("notes_plan"),
            "enable_research_debate": result.get("enable_research_debate"),
            "debate_top_n": result.get("debate_top_n"),
            "research_ran": result.get("research_ran"),
        }
    elif job.job_type == "strategy_backtest":
        metrics = result.get("metrics") or {}
        patch = result.get("draft_patch") or {}
        summary = {
            "ticker": result.get("ticker"),
            "strategy_direction": metrics.get("strategy_direction"),
            "strategy_return": metrics.get("strategy_return"),
            "buy_hold_direction": metrics.get("buy_hold_direction"),
            "buy_hold_return": metrics.get("buy_hold_return"),
            "trade_count": metrics.get("trade_count"),
            "critique_summary": (result.get("critique") or {}).get("summary"),
            "draft_patch_status": patch.get("status"),
            "eval_set_id": result.get("eval_set_id"),
            "accepted_version_id": result.get("accepted_version_id"),
            "eval_job_id": result.get("eval_job_id"),
        }
    elif job.job_type == "strategy_eval_compare":
        compare = (result.get("compare") or {}).get("summary") or {}
        summary = {
            "eval_set_id": (result.get("compare") or {}).get("eval_set_id"),
            "cases_ok": compare.get("cases_ok"),
            "cases_total": compare.get("cases_total"),
            "old_avg_return": compare.get("old_avg_return"),
            "new_avg_return": compare.get("new_avg_return"),
            "avg_delta_return": compare.get("avg_delta_return"),
            "pit_approx": (result.get("compare") or {}).get("pit_approx"),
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


def _require_backtest_promotion(job: Job) -> dict:
    if job.job_type != "strategy_backtest":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Promotion only applies to strategy_backtest jobs")
    if job.status != "succeeded":
        raise HTTPException(status.HTTP_409_CONFLICT, f"Backtest not ready (status: {job.status})")
    result = dict(job.result_json or {})
    if not result.get("draft_patch"):
        raise HTTPException(status.HTTP_409_CONFLICT, "No draft_patch on this job")
    return result


@router.get("/{job_id}/promotion", response_model=PromotionOut)
async def get_promotion(
    job_id: UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    job = await _load_authorized_job(job_id, user, session)
    result = _require_backtest_promotion(job)
    return PromotionOut(
        job_id=job_id,
        attribution=result.get("attribution"),
        draft_patch=result.get("draft_patch"),
        eval_set_id=result.get("eval_set_id"),
        accepted_version_id=result.get("accepted_version_id"),
        eval_job_id=result.get("eval_job_id"),
    )


@router.patch("/{job_id}/promotion/draft", response_model=PromotionOut)
async def patch_promotion_draft(
    job_id: UUID,
    body: PromotionDraftPatchRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    job = await _load_authorized_job(job_id, user, session)
    if job.owner_user_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only owner can edit promotion draft")
    result = _require_backtest_promotion(job)
    patch = dict(result.get("draft_patch") or {})
    status_now = patch.get("status")
    if status_now in ("accepted", "rejected"):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Cannot edit draft in status={status_now}")
    try:
        validated = StrategyRules.model_validate(body.proposed_rules_json).model_dump(mode="json")
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Invalid rules_json: {exc}") from exc
    base = patch.get("base_rules_json") or {}
    patch["proposed_rules_json"] = validated
    patch["diff_summary"] = diff_summary(base, validated)
    patch["status"] = "edited"
    if body.changelog is not None:
        patch["changelog"] = body.changelog
    if body.rationale is not None:
        patch["rationale"] = body.rationale
    result["draft_patch"] = patch
    job.result_json = result
    await session.commit()
    return PromotionOut(
        job_id=job_id,
        attribution=result.get("attribution"),
        draft_patch=patch,
        eval_set_id=result.get("eval_set_id"),
        accepted_version_id=result.get("accepted_version_id"),
        eval_job_id=result.get("eval_job_id"),
    )


@router.post("/{job_id}/promotion/reject", response_model=PromotionOut)
async def reject_promotion(
    job_id: UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    job = await _load_authorized_job(job_id, user, session)
    if job.owner_user_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only owner can reject promotion")
    result = _require_backtest_promotion(job)
    patch = dict(result.get("draft_patch") or {})
    if patch.get("status") == "accepted":
        raise HTTPException(status.HTTP_409_CONFLICT, "Already accepted")
    patch["status"] = "rejected"
    result["draft_patch"] = patch
    job.result_json = result
    await session.commit()
    return PromotionOut(
        job_id=job_id,
        attribution=result.get("attribution"),
        draft_patch=patch,
        eval_set_id=result.get("eval_set_id"),
        accepted_version_id=result.get("accepted_version_id"),
        eval_job_id=result.get("eval_job_id"),
    )


@router.post("/{job_id}/promotion/accept", response_model=PromotionAcceptOut)
async def accept_promotion(
    job_id: UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    enqueue: Enqueue = Depends(get_enqueue),
):
    job = await _load_authorized_job(job_id, user, session)
    if job.owner_user_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only owner can accept promotion")
    result = _require_backtest_promotion(job)
    patch = dict(result.get("draft_patch") or {})
    status_now = patch.get("status")
    if status_now == "accepted":
        raise HTTPException(status.HTTP_409_CONFLICT, "Already accepted")
    if status_now == "rejected":
        raise HTTPException(status.HTTP_409_CONFLICT, "Draft was rejected")
    if status_now == "patch_failed":
        raise HTTPException(status.HTTP_409_CONFLICT, "Draft patch failed; edit rules before accept")
    if status_now not in ("pending", "edited"):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Cannot accept status={status_now}")

    strategy_id = UUID(str(patch["strategy_id"]))
    strat = await session.get(Strategy, strategy_id)
    if strat is None or strat.owner_user_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Strategy not owned by user")
    try:
        rules = StrategyRules.model_validate(patch.get("proposed_rules_json") or {})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Invalid proposed rules: {exc}") from exc

    latest = (
        await session.execute(
            select(StrategyVersion)
            .where(StrategyVersion.strategy_id == strategy_id)
            .order_by(StrategyVersion.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    next_version = (latest.version + 1) if latest else 1
    changelog = str(patch.get("changelog") or f"归因升版 from job {job_id}")
    ver = StrategyVersion(
        strategy_id=strategy_id,
        version=next_version,
        rules_json=rules.model_dump(mode="json"),
        changelog=changelog,
        created_by=user.id,
    )
    session.add(ver)
    await session.flush()

    eval_job = Job(
        owner_user_id=user.id,
        job_type="strategy_eval_compare",
        status="queued",
        input_json={
            "old_strategy_version_id": patch.get("base_strategy_version_id"),
            "new_strategy_version_id": str(ver.id),
            "eval_set_id": result.get("eval_set_id") or "default_v1",
            "source_backtest_job_id": str(job_id),
        },
        strategy_version_id=ver.id,
    )
    session.add(eval_job)
    await session.flush()

    patch["status"] = "accepted"
    result["draft_patch"] = patch
    result["accepted_version_id"] = str(ver.id)
    result["accepted_version_number"] = next_version
    result["eval_job_id"] = str(eval_job.id)
    job.result_json = result
    await session.commit()

    try:
        await enqueue(str(eval_job.id))
    except Exception as exc:
        logger.exception("Failed to enqueue eval compare %s", eval_job.id)
        eval_job.status = "failed"
        eval_job.error_text = f"enqueue failed: {type(exc).__name__}: {exc}"
        await session.commit()
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Version created but eval enqueue failed"
        ) from exc

    return PromotionAcceptOut(
        new_version_id=ver.id,
        version=next_version,
        eval_job_id=eval_job.id,
        strategy_id=strategy_id,
    )
