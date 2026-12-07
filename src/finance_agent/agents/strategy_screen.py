import asyncio
import logging
from datetime import date, timedelta
from uuid import UUID

from sqlalchemy import select

from finance_agent.db import session as db_session
from finance_agent.db.models import Job, RunSnapshot, StrategyVersion
from finance_agent.strategies.dsl import StrategyRules
from finance_agent.strategies.evaluate import (
    max_entry_lookback,
    scan_strategies_in_range,
)
from finance_agent.strategies.universe import (
    CONNECT_SAMPLE_NOTE,
    MAX_UNIVERSE_TICKERS,
    normalize_tickers,
    sample_connect_universe,
    to_market_ticker,
)
from finance_agent.tools.registry import get_data_service

logger = logging.getLogger(__name__)
_PROGRESS_COMMIT_INTERVAL = 25


async def _load_job(job_id: UUID) -> Job | None:
    async with db_session.async_session_factory() as session:
        job = await session.get(Job, job_id)
        if job is not None:
            job.status = "running"
            job.error_text = None
            await session.commit()
        return job


async def _save_progress(job_id: UUID, result: dict) -> None:
    async with db_session.async_session_factory() as session:
        job = await session.get(Job, job_id)
        if job is not None:
            job.result_json = result
            await session.commit()


async def _fail_job(job_id: UUID, exc: BaseException) -> None:
    async with db_session.async_session_factory() as session:
        job = await session.get(Job, job_id)
        if job is not None:
            job.status = "failed"
            job.error_text = f"{type(exc).__name__}: {exc}"
            await session.commit()


def _report_markdown(result: dict) -> str:
    lines: list[str] = []
    if result.get("universe_note"):
        lines.extend([result["universe_note"], ""])
    lines.extend(
        [
            "# 多策略选股结果",
            "",
            f"- 股票池：`{result['universe']}`",
            f"- 扫描数量：{result['scanned']}",
            f"- 命中数量：{len(result['matches'])}",
            f"- 错误数量：{len(result['errors'])}",
            "",
            "## 命中",
        ]
    )
    if not result["matches"]:
        lines.append("- （无）")
    for match in result["matches"]:
        dates = "、".join(match["hit_dates"])
        lines.append(f"- `{match['ticker']}`：{dates}")
    if result["errors"]:
        lines.extend(["", "## 扫描错误"])
        for error in result["errors"]:
            lines.append(f"- `{error['ticker']}`：{error['error']}")
    return "\n".join(lines)


async def run_strategy_screen_job(job_id: UUID) -> None:
    job = await _load_job(job_id)
    if job is None:
        raise LookupError(f"Job {job_id} not found")

    try:
        input_json = job.input_json or {}
        version_ids = [UUID(value) for value in input_json["strategy_version_ids"]]
        async with db_session.async_session_factory() as session:
            versions = (
                await session.execute(
                    select(StrategyVersion).where(StrategyVersion.id.in_(version_ids))
                )
            ).scalars().all()
        versions_by_id = {version.id: version for version in versions}
        missing = [version_id for version_id in version_ids if version_id not in versions_by_id]
        if missing:
            raise LookupError(f"Strategy versions not found: {missing}")
        rules_by_id = {
            str(version_id): StrategyRules.model_validate(
                versions_by_id[version_id].rules_json
            )
            for version_id in version_ids
        }

        service = get_data_service()
        universe = input_json.get("universe") or "connect_sample"
        universe_note = None
        if universe == "connect_sample":
            pool = await service.list_connect_universe()
            tickers = sample_connect_universe(pool, int(input_json.get("sample_size", 100)))
            universe_note = CONNECT_SAMPLE_NOTE.format(n=len(tickers))
        elif universe == "custom":
            tickers = normalize_tickers(input_json.get("tickers") or [])[
                :MAX_UNIVERSE_TICKERS
            ]
            group_n = len(input_json.get("stock_group_ids") or [])
            if group_n:
                universe_note = (
                    f"自定义股票池：已合并 {group_n} 个股票组与补充代码，"
                    f"共 {len(tickers)} 只标的。"
                )
            else:
                universe_note = f"自定义股票池：共 {len(tickers)} 只标的。"
        elif universe == "all_a":
            exclude_st = any(
                rules.universe_hints.exclude_st for rules in rules_by_id.values()
            )
            tickers = await service.list_a_share_universe(exclude_st=exclude_st)
        else:
            raise ValueError(f"Unsupported universe: {universe}")

        start = str(input_json["start"])
        end = str(input_json["end"])
        lookback = max_entry_lookback(list(rules_by_id.values()))
        fetch_start = (
            date.fromisoformat(start) - timedelta(days=lookback * 3)
        ).isoformat()
        result = {
            "universe": universe,
            "universe_note": universe_note,
            "sampled_tickers": tickers,
            "matches": [],
            "errors": [],
            "scanned": 0,
            "progress": {"done": 0, "total": len(tickers)},
        }

        for index, ticker in enumerate(tickers, start=1):
            try:
                bars_result = await service.get_bars(
                    to_market_ticker(ticker), fetch_start, end
                )
                bars = [
                    bar.model_dump() if hasattr(bar, "model_dump") else dict(bar)
                    for bar in bars_result.bars
                ]
                scan = scan_strategies_in_range(rules_by_id, bars, start, end)
                if scan["hit_dates"]:
                    per_strategy = [
                        {
                            "strategy_version_id": strategy_id,
                            "notes": [
                                {
                                    key: value
                                    for key, value in note.items()
                                    if key != "strategy_id"
                                }
                                for note in scan["first_hit_notes"]
                                if note["strategy_id"] == strategy_id
                            ],
                        }
                        for strategy_id in rules_by_id
                    ]
                    result["matches"].append(
                        {
                            "ticker": ticker,
                            "hit_dates": scan["hit_dates"],
                            "per_strategy": per_strategy,
                        }
                    )
            except Exception as exc:
                logger.exception("Strategy screen failed for ticker %s", ticker)
                result["errors"].append(
                    {"ticker": ticker, "error": f"{type(exc).__name__}: {exc}"}
                )
            result["scanned"] = index
            result["progress"] = {"done": index, "total": len(tickers)}
            if index % _PROGRESS_COMMIT_INTERVAL == 0:
                await _save_progress(job_id, result)

        async with db_session.async_session_factory() as session:
            persisted = await session.get(Job, job_id)
            if persisted is None:
                raise LookupError(f"Job {job_id} disappeared")
            persisted.result_json = result
            persisted.status = "succeeded"
            session.add(
                RunSnapshot(
                    job_id=job_id,
                    state_json=result,
                    report_markdown=_report_markdown(result),
                    sources_json=[],
                )
            )
            await session.commit()
    except BaseException as exc:
        logger.exception("Strategy-screen job %s failed", job_id)
        await asyncio.shield(_fail_job(job_id, exc))
        if not isinstance(exc, Exception):
            raise
