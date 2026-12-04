"""Apply bound strategy version: deterministic fit evaluation + report section."""

from __future__ import annotations

import logging
from datetime import date, timedelta
from uuid import UUID

from finance_agent.agents.state import SingleStockState
from finance_agent.db import session as db_session
from finance_agent.db.models import Job, StrategyVersion
from finance_agent.strategies.dsl import StrategyRules
from finance_agent.strategies.evaluate import (
    entries_passed,
    evaluate_strategy_fit,
    format_multi_fit_markdown,
)
from finance_agent.tools.market_tools import get_bars_tool

logger = logging.getLogger(__name__)

# Extra lookback so MA windows up to ~120 can evaluate with margin.
STRATEGY_LOOKBACK_DAYS = 400


def _bars_from_payloads(payloads: list[dict]) -> list[dict]:
    for p in payloads:
        if p.get("tool") == "get_bars" and isinstance(p.get("data"), list):
            return list(p["data"])
    return []


def _bars_cite_index(sources: list[dict]) -> int | None:
    for s in sources:
        if s.get("tool") == "get_bars":
            return int(s["index"])
    return None


def _insert_fit_before_disclaimer(report: str, fit_markdown: str) -> str:
    markers = (
        "_All figures are taken directly",
        "_所有定量数字均来自上方引用的工具结果",
    )
    marker = next((m for m in markers if m in report), None)
    if marker is None:
        return report.rstrip() + "\n\n" + fit_markdown + "\n"
    head, tail = report.split(marker, 1)
    return head.rstrip() + "\n\n" + fit_markdown + "\n\n" + marker + tail


async def apply_user_strategy(state: SingleStockState) -> dict:
    job_id = UUID(state["job_id"])
    report = state.get("report_markdown") or ""
    sources = list(state.get("sources") or [])
    payloads = list(state.get("tool_payloads") or [])

    async with db_session.async_session_factory() as session:
        job = await session.get(Job, job_id)
        if job is None:
            return {"strategy_fit": None}
        input_json = job.input_json or {}
        if "strategy_version_ids" in input_json:
            strategy_version_ids = [
                str(version_id) for version_id in (input_json["strategy_version_ids"] or [])
            ]
        else:
            strategy_version_ids = (
                [str(job.strategy_version_id)] if job.strategy_version_id else []
            )
        if not strategy_version_ids:
            return {"strategy_fit": None}

        strategies: list[tuple[str, int, StrategyRules]] = []
        for version_id in strategy_version_ids:
            ver = await session.get(StrategyVersion, UUID(version_id))
            if ver is None:
                logger.warning("strategy_version %s missing for job %s", version_id, job_id)
                return {"strategy_fit": None}
            strategies.append(
                (str(ver.id), ver.version, StrategyRules.model_validate(ver.rules_json))
            )

    bars = _bars_from_payloads(payloads)
    need = max(
        [20]
        + [
            int(clause.params.get("window", 20))
            for _, _, rules in strategies
            for clause in rules.entry + rules.exit
        ],
        default=20,
    )
    if len(bars) < need + 5:
        as_of = state["as_of"]
        start = (date.fromisoformat(as_of) - timedelta(days=STRATEGY_LOOKBACK_DAYS)).isoformat()
        bars_payload = await get_bars_tool(job_id, state["ticker"], start, as_of, "qfq")
        bars = list(bars_payload.get("data") or [])
        # Do not re-cite into sources for strategy-only fetch to keep citation indices stable;
        # fit markdown will still point at existing bars source when present.
        payloads = payloads + [{"tool": "get_bars", "args": {"start": start, "end": as_of}, **bars_payload}]

    fits = []
    for strategy_version_id, version_num, rules in strategies:
        entry_and_ok, _ = entries_passed(rules, bars)
        fits.append(
            {
                "strategy_version_id": strategy_version_id,
                "strategy_version": version_num,
                "entry_and_ok": entry_and_ok,
                "fit": evaluate_strategy_fit(rules, bars),
            }
        )
    strategy_fit = {
        "strategies": fits,
        "and_ok": all(item["entry_and_ok"] for item in fits),
    }

    cite_idx = _bars_cite_index(sources)
    bars_cite = f"[{cite_idx}]" if cite_idx is not None else ""
    # If we have no bars citation yet but have bars from strategy fetch, add a source entry.
    if cite_idx is None and bars and payloads:
        last_bars = next((p for p in reversed(payloads) if p.get("tool") == "get_bars"), None)
        if last_bars and last_bars.get("tool_call_id"):
            cite_idx = len(sources) + 1
            sources.append(
                {
                    "index": cite_idx,
                    "tool": "get_bars",
                    "args_preview": str(last_bars.get("args") or "")[:200],
                    "source": str((last_bars.get("meta") or {}).get("source", "")),
                    "as_of": str((last_bars.get("meta") or {}).get("as_of", "")),
                    "tool_call_id": last_bars["tool_call_id"],
                }
            )
            bars_cite = f"[{cite_idx}]"

    fit_md = format_multi_fit_markdown(strategy_fit, bars_cite=bars_cite or "")
    report = _insert_fit_before_disclaimer(report, fit_md)

    return {
        "strategy_fit": strategy_fit,
        "report_markdown": report,
        "sources": sources,
        "tool_payloads": payloads,
    }
