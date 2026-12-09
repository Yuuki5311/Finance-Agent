import asyncio
import logging
from datetime import date, timedelta
from uuid import UUID

from sqlalchemy import select

from finance_agent.agents.research.graph import run_research_for_ticker
from finance_agent.db import session as db_session
from finance_agent.db.models import Job, RunSnapshot, StrategyVersion
from finance_agent.strategies.dsl import StrategyRules
from finance_agent.strategies.evaluate import (
    max_entry_lookback,
    scan_strategies_in_range,
)
from finance_agent.strategies.screen_notes import (
    SCREEN_NOTES_STRATEGY_ID,
    apply_hard_filters,
    compile_screen_notes,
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


def _match_quality(match: dict) -> tuple:
    """Higher is better: more hit dates, then latest hit date."""
    hits = list(match.get("hit_dates") or [])
    latest = max(hits) if hits else ""
    return (len(hits), latest)


def _report_markdown(result: dict) -> str:
    lines: list[str] = []
    if result.get("universe_note"):
        lines.extend([result["universe_note"], ""])
    notes_plan = result.get("notes_plan") or {}
    if notes_plan.get("source_text"):
        lines.extend(["## 补充说明采纳情况", ""])
        applied = notes_plan.get("applied_summaries") or []
        if applied:
            lines.append("### 已纳入筛选")
            for item in applied:
                lines.append(f"- {item}")
            lines.append("")
        narrative = notes_plan.get("narrative") or []
        if narrative:
            lines.append("### 主观说明（未参与筛选）")
            for item in narrative:
                lines.append(f"- {item}")
            lines.append("")
        unparsed = notes_plan.get("unparsed") or []
        if unparsed:
            lines.append("### 未能结构化（未参与筛选）")
            for item in unparsed:
                lines.append(f"- {item}")
            lines.append("")
    lines.extend(
        [
            "# 多策略选股结果",
            "",
            f"- 股票池：`{result['universe']}`",
            f"- 扫描数量：{result['scanned']}",
            f"- 命中数量：{len(result['matches'])}",
            f"- 错误数量：{len(result['errors'])}",
            (
                f"- 研究辩论：已对 Top-{result.get('debate_top_n')} 入选票运行"
                if result.get("research_ran")
                else "- 研究辩论：未启用"
            ),
            "",
            "## 命中",
        ]
    )
    if not result["matches"]:
        lines.append("- （无）")
    for match in result["matches"]:
        dates = "、".join(match["hit_dates"])
        lines.append(f"- `{match['ticker']}`：{dates}")
        research = match.get("research") or {}
        if research.get("error"):
            lines.append(f"  - 研究失败：{research['error']}")
        elif research.get("signal") is not None or research.get("risk_gate") is not None:
            sig = research.get("signal") or {}
            gate = research.get("risk_gate") or {}
            lines.append(
                f"  - Signal={sig.get('value')}；门禁="
                f"{'放行' if gate.get('allowed', True) else '阻断'}"
                f"（{', '.join(gate.get('blocked_reasons') or []) or '无阻断原因'}）"
            )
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

        notes_text = str(input_json.get("notes") or "").strip()
        notes_plan = await compile_screen_notes(
            notes_text,
            job_id=job_id,
            user_id=job.owner_user_id,
        )
        scan_rules = dict(rules_by_id)
        if notes_plan.extra_entry:
            scan_rules[SCREEN_NOTES_STRATEGY_ID] = StrategyRules(
                entry=notes_plan.extra_entry,
                source_text=notes_text,
            )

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
            ) or bool(notes_plan.hard_filters.exclude_st)
            tickers = await service.list_a_share_universe(exclude_st=exclude_st)
        else:
            raise ValueError(f"Unsupported universe: {universe}")

        start = str(input_json["start"])
        end = str(input_json["end"])
        lookback = max_entry_lookback(list(scan_rules.values()))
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
            "notes": notes_text or None,
            "notes_plan": notes_plan.model_dump(mode="json"),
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
                ok_hard, hard_reason = apply_hard_filters(
                    ticker=ticker,
                    bars=bars,
                    filters=notes_plan.hard_filters,
                )
                if not ok_hard:
                    result["scanned"] = index
                    result["progress"] = {"done": index, "total": len(tickers)}
                    if index % _PROGRESS_COMMIT_INTERVAL == 0:
                        await _save_progress(job_id, result)
                    continue
                scan = scan_strategies_in_range(scan_rules, bars, start, end)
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
                            "hard_filter_note": hard_reason or None,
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

        enable_research = bool(input_json.get("enable_research_debate"))
        debate_top_n = int(input_json.get("debate_top_n") or 5)
        debate_top_n = max(1, min(10, debate_top_n))
        result["enable_research_debate"] = enable_research
        result["debate_top_n"] = debate_top_n
        result["research_ran"] = False
        if enable_research and result["matches"]:
            ranked = sorted(result["matches"], key=_match_quality, reverse=True)
            targets = ranked[:debate_top_n]
            target_tickers = {m["ticker"] for m in targets}
            result["research_ran"] = True
            result["progress"] = {
                "done": result.get("scanned") or 0,
                "total": result.get("progress", {}).get("total") or len(tickers),
                "research_done": 0,
                "research_total": len(targets),
            }
            await _save_progress(job_id, result)
            for r_index, match in enumerate(targets, start=1):
                as_of = str((match.get("hit_dates") or [end])[-1] or end)
                research = await run_research_for_ticker(
                    job_id=job_id,
                    user_id=job.owner_user_id,
                    ticker=match["ticker"],
                    as_of=as_of,
                )
                # Attach compact research onto the match object in result["matches"]
                for item in result["matches"]:
                    if item["ticker"] != match["ticker"]:
                        continue
                    item["research"] = {
                        "signal": research.get("signal"),
                        "risk_gate": research.get("risk_gate"),
                        "investment_plan": research.get("investment_plan"),
                        "error": research.get("error"),
                    }
                    break
                result["progress"] = {
                    **(result.get("progress") or {}),
                    "research_done": r_index,
                    "research_total": len(targets),
                }
                await _save_progress(job_id, result)
            # Mark non-target matches explicitly skipped
            for item in result["matches"]:
                if item["ticker"] in target_tickers:
                    continue
                item.setdefault(
                    "research",
                    {"skipped": True, "reason": "outside_debate_top_n"},
                )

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
