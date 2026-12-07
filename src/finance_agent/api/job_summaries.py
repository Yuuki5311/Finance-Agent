"""Shared, display-oriented summaries of jobs (admin console + users' own history)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from finance_agent.db.models import Job, StockGroup, Strategy, StrategyVersion, User


def _uuids(raw_values) -> list[UUID]:
    out: list[UUID] = []
    for raw in raw_values or []:
        try:
            out.append(UUID(str(raw)))
        except ValueError:
            continue
    return out


async def fetch_job_rows(
    session: AsyncSession,
    *filters,
    limit: int | None = None,
    offset: int = 0,
) -> list[tuple[Job, str, dict]]:
    """Return ``(job, owner_username, summary)`` newest first.

    ``result_json`` can be large (screen matches), so it is deferred and only the
    two scalars shown in lists (match count, scanned) are pulled from it.
    """
    query = (
        select(
            Job,
            User.username,
            func.jsonb_array_length(Job.result_json["matches"]).label("match_count"),
            Job.result_json["scanned"].astext.label("scanned"),
        )
        .options(defer(Job.result_json))
        .join(User, User.id == Job.owner_user_id)
        .where(*filters)
        .order_by(Job.created_at.desc())
        .offset(offset)
    )
    if limit is not None:
        query = query.limit(limit)
    rows = (await session.execute(query)).all()

    version_ids: set[UUID] = set()
    group_ids: set[UUID] = set()
    for job, *_ in rows:
        data = job.input_json or {}
        version_ids.update(_uuids(data.get("strategy_version_ids")))
        group_ids.update(_uuids(data.get("stock_group_ids")))
    strategy_names: dict[UUID, str] = {}
    if version_ids:
        strategy_names = {
            vid: name
            for vid, name in (
                await session.execute(
                    select(StrategyVersion.id, Strategy.name)
                    .join(Strategy, Strategy.id == StrategyVersion.strategy_id)
                    .where(StrategyVersion.id.in_(version_ids))
                )
            ).all()
        }
    group_names: dict[UUID, str] = {}
    if group_ids:
        group_names = {
            gid: name
            for gid, name in (
                await session.execute(
                    select(StockGroup.id, StockGroup.name).where(StockGroup.id.in_(group_ids))
                )
            ).all()
        }

    out: list[tuple[Job, str, dict]] = []
    for job, owner_username, match_count, scanned in rows:
        data = job.input_json or {}
        names = [
            strategy_names.get(vid, "（已删除策略）")
            for vid in _uuids(data.get("strategy_version_ids"))
        ]
        summary: dict = {}
        if job.job_type == "single_stock_analysis":
            summary = {"query": data.get("query")}
        elif job.job_type == "strategy_screen":
            summary = {
                "strategies": names,
                "start": data.get("start"),
                "end": data.get("end"),
                "universe": data.get("universe"),
                "stock_groups": [
                    group_names.get(gid, "（已删除股票组）")
                    for gid in _uuids(data.get("stock_group_ids"))
                ],
                "ticker_count": len(data.get("tickers") or []),
                "match_count": match_count,
                "scanned": int(scanned) if scanned and scanned.isdigit() else None,
            }
        elif job.job_type == "strategy_backtest":
            summary = {
                "strategies": names,
                "ticker": data.get("ticker"),
                "start": data.get("start"),
                "end": data.get("end"),
            }
        out.append((job, owner_username, summary))
    return out


def summary_text(job_type: str, status: str, s: dict) -> str:
    """One human-readable line (Chinese) for a job summary dict."""
    if job_type == "single_stock_analysis":
        query = (s.get("query") or "").strip()
        return query[:80] + ("…" if len(query) > 80 else "")
    strategies = "、".join(s.get("strategies") or []) or "—"
    period = f"{s.get('start') or ''} ~ {s.get('end') or ''}"
    if job_type == "strategy_backtest":
        return f"{strategies} · {s.get('ticker') or ''} · {period}"
    universe = s.get("universe")
    if universe == "custom":
        groups = s.get("stock_groups") or []
        scope = "自定义股票池"
        if groups:
            scope += f"（组：{'、'.join(groups)}）"
        if s.get("ticker_count"):
            scope += f" {s['ticker_count']} 只"
    elif universe == "all_a":
        scope = "全 A 股"
    else:
        scope = "沪深股通随机样本"
    text = f"{strategies} · {period} · {scope}"
    if status == "succeeded" and s.get("match_count") is not None:
        text += f" · 扫描 {s.get('scanned') if s.get('scanned') is not None else '?'} 只，命中 {s['match_count']} 只"
    return text
