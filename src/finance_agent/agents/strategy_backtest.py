"""Async job: single-ticker strategy paper backtest + LLM critique."""

from __future__ import annotations

import logging
from datetime import date, timedelta
from uuid import UUID

from sqlalchemy import select

from finance_agent.db import session as db_session
from finance_agent.db.models import Job, RunSnapshot, Strategy, StrategyVersion
from finance_agent.llm.gateway import LlmRoute, complete_json
from finance_agent.strategies.backtest_multi import simulate_strategies
from finance_agent.strategies.draft_patch import generate_draft_patch
from finance_agent.strategies.dsl import StrategyRules
from finance_agent.strategies.evaluate import max_entry_lookback
from finance_agent.strategies.parse_nl import (
    StrategyParseError,
    parse_strategy_nl,
    refresh_rules_from_source,
)
from finance_agent.strategies.universe import normalize_market_ticker
from finance_agent.tools.registry import get_data_service

logger = logging.getLogger(__name__)

_SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "pros": {"type": "array", "items": {"type": "string"}},
        "cons": {"type": "array", "items": {"type": "string"}},
        "improvements": {"type": "array", "items": {"type": "string"}},
        "worth_iterating": {"type": "boolean"},
    },
    "required": ["summary", "pros", "cons", "improvements", "worth_iterating"],
}


def normalize_job_ticker(raw: str) -> str:
    """Normalize user ticker input to ``CODE.EXCHANGE`` (bare 6-digit codes OK)."""
    return normalize_market_ticker(raw)


def _heuristic_summary(metrics: dict, rules: StrategyRules) -> dict:
    direction = metrics["strategy_direction"]
    bh = metrics["buy_hold_direction"]
    trades = metrics["trade_count"]
    pros = []
    cons = []
    improvements = []
    if metrics["strategy_return"] > metrics["buy_hold_return"]:
        pros.append("区间策略收益高于买入持有。")
    else:
        cons.append("区间策略收益未跑赢买入持有。")
    if trades == 0:
        cons.append("区间内无成交，可能进场条件过严或样本不足。")
        improvements.append("放宽进场条件或拉长回测区间，确认信号是否可触发。")
    else:
        pros.append(f"产生 {trades} 笔交易记录，规则可执行。")
    if metrics["max_drawdown"] > 0.2:
        cons.append(f"最大回撤偏高（{metrics['max_drawdown']:.1%}）。")
        improvements.append("收紧止损或降低单票仓位上限。")
    if not rules.exit and rules.risk.stop_loss_pct is None:
        improvements.append("补充明确出场或止损规则，避免长期被动持仓。")
    if rules.unparsed_clauses:
        improvements.append("将未结构化条款补全进 DSL，减少规则缺口。")
    worth = bool(improvements) or metrics["strategy_return"] <= 0
    summary = (
        f"回测区间策略结果为「{direction}」（收益 {metrics['strategy_return']:.2%}），"
        f"同期买入持有为「{bh}」（{metrics['buy_hold_return']:.2%}）。"
        "以下优缺点由规则与统计启发式生成（未配置 LLM 时）。"
    )
    if not pros:
        pros.append("规则可被确定性引擎复现，便于继续迭代。")
    if not cons:
        cons.append("样本期内未见明显统计短板，仍需更多标的与更长区间验证。")
    if not improvements:
        improvements.append("可增加样本外区间或加入成本/滑点假设做稳健性检验。")
    return {
        "summary": summary,
        "pros": pros,
        "cons": cons,
        "improvements": improvements,
        "worth_iterating": worth,
        "source": "heuristic",
    }


async def _llm_summary(job_id: UUID, metrics: dict, rules: StrategyRules) -> dict:
    user = (
        f"策略原文: {rules.source_text or '(无)'}\n"
        f"entry={ [c.model_dump() for c in rules.entry] }\n"
        f"exit={ [c.model_dump() for c in rules.exit] }\n"
        f"risk={ rules.risk.model_dump() }\n"
        f"未结构化: {rules.unparsed_clauses}\n"
        f"回测指标: strategy_return={metrics['strategy_return']:.4f}, "
        f"buy_hold_return={metrics['buy_hold_return']:.4f}, "
        f"max_drawdown={metrics['max_drawdown']:.4f}, "
        f"trade_count={metrics['trade_count']}, "
        f"round_trip_count={metrics.get('round_trip_count')}, "
        f"win_rate={metrics.get('win_rate')}, "
        f"payoff_ratio={metrics.get('payoff_ratio')}, "
        f"avg_holding_days={metrics.get('avg_holding_days')}, "
        f"avg_win_pct={metrics.get('avg_win_pct')}, "
        f"avg_loss_pct={metrics.get('avg_loss_pct')}, "
        f"strategy_direction={metrics['strategy_direction']}\n"
        "请用中文总结策略优缺点，并判断是否值得改进；improvements 给出可执行建议。"
        "已给出的 win_rate/payoff_ratio/avg_holding_days 请直接使用，不要再说「未提供」。"
        "若某项为 null，说明没有完整开平回合，再说明样本不足即可。"
    )
    try:
        raw = await complete_json(
            LlmRoute.lite,
            "你是量化策略评审。只根据给定回测数字与规则评论，不要编造未提供的成交明细数字。",
            user,
            "strategy_backtest_review",
            _SUMMARY_SCHEMA,
            job_id=job_id,
            feature="策略回溯",
        )
        return {
            "summary": str(raw.get("summary") or ""),
            "pros": [str(x) for x in (raw.get("pros") or [])],
            "cons": [str(x) for x in (raw.get("cons") or [])],
            "improvements": [str(x) for x in (raw.get("improvements") or [])],
            "worth_iterating": bool(raw.get("worth_iterating")),
            "source": "llm",
        }
    except Exception as exc:  # noqa: BLE001
        logger.info("LLM backtest summary unavailable (%s); using heuristic", exc)
        return _heuristic_summary(metrics, rules)


def _rules_summary_markdown(rules: StrategyRules, *, note: str | None = None) -> str:
    lines = [
        f"- 原文：{rules.source_text or '（无）'}",
    ]
    if note:
        lines.append(f"- 说明：{note}")
    lines.extend(
        [
            "- 入场："
            + (
                ", ".join(f"`{c.when}` {c.params}" for c in rules.entry)
                if rules.entry
                else "（无）"
            ),
            "- 出场："
            + (
                ", ".join(f"`{c.when}` {c.params}" for c in rules.exit)
                if rules.exit
                else "（无）"
            ),
            (
                "- 风控："
                f"止损={rules.risk.stop_loss_pct} 止盈清仓={rules.risk.take_profit_pct} "
                f"初始仓位={rules.risk.max_position_pct}"
            ),
            (
                "- 区间极值清仓："
                + (
                    f"高低价倍数>={rules.risk.range_extreme_ratio}；"
                    f"禁再开={rules.risk.range_extreme_block_reentry}"
                    if rules.risk.range_extreme_ratio is not None
                    else "（无）"
                )
            ),
            (
                "- 网格："
                + (
                    f"步进={rules.grid.step_pct} 加仓={rules.grid.buy_pct} "
                    f"减仓={rules.grid.sell_pct}"
                    if rules.grid.enabled
                    else "（无）"
                )
            ),
        ]
    )
    if rules.unparsed_clauses:
        lines.append("- 未结构化：" + "；".join(rules.unparsed_clauses))
    return "\n".join(lines)


async def _rules_for_backtest(
    stored: StrategyRules,
    *,
    job_id: UUID,
) -> tuple[StrategyRules, str | None]:
    """Prefer re-parse from source_text so old wrong saves cannot drive fills."""
    source = (stored.source_text or "").strip()
    if not source:
        return stored, None
    refreshed, ok = refresh_rules_from_source(stored)
    if ok:
        note = "已按原文重新解析后执行（覆盖库中旧版结构化规则）"
        return refreshed, note
    try:
        refreshed = await parse_strategy_nl(
            source, job_id=job_id, require_coverage=True
        )
        return refreshed, "已按原文（含 LLM）重新解析后执行"
    except StrategyParseError as exc:
        raise ValueError(
            "策略原文无法完整映射为可执行规则，请先在策略页重新解析并升版："
            + str(exc)
        ) from exc


def _report_markdown(result: dict) -> str:
    metrics = result["metrics"]
    critique = result["critique"]
    rules_block = result.get("rules_summary") or "（无）"
    orch = result.get("orchestration") or {}
    version_ids = result.get("strategy_version_ids") or [result.get("strategy_version_id")]
    lines = [
        "# 策略回溯验证",
        "",
        f"- 标的：`{result['ticker']}`",
        f"- 区间：{result['start']} → {result['end']}",
        f"- 策略版本：{', '.join(f'`{v}`' for v in version_ids if v)}",
        f"- 策略区间结果：**{metrics['strategy_direction']}**"
        f"（收益 {metrics['strategy_return']:.2%}）",
        f"- 买入持有对照：**{metrics['buy_hold_direction']}**"
        f"（收益 {metrics['buy_hold_return']:.2%}）",
        f"- 最大回撤：{metrics['max_drawdown']:.2%}",
        f"- 成交笔数：{metrics['trade_count']}",
        f"- 完整回合数：{metrics.get('round_trip_count') if metrics.get('round_trip_count') is not None else '（无）'}",
        f"- 完整回合胜率："
        + (
            f"{metrics['win_rate']:.0%}"
            if metrics.get("win_rate") is not None
            else "（无完整回合）"
        ),
        f"- 盈亏比（均盈/|均亏|）："
        + (
            f"{metrics['payoff_ratio']:.2f}"
            if metrics.get("payoff_ratio") is not None
            else "（无）"
        ),
        f"- 平均持仓天数："
        + (
            f"{metrics['avg_holding_days']:.1f}"
            if metrics.get("avg_holding_days") is not None
            else "（无）"
        ),
        "",
        "## 用户说明与编排",
        "",
    ]
    user_notes = (result.get("notes") or "").strip()
    if user_notes:
        lines.append(f"- 原文：{user_notes}")
    else:
        lines.append("- 原文：（无）")
    lines.extend(
        [
            f"- 冲突策略：`{orch.get('conflict_policy') or 'selection_order'}`（勾选/传入顺序优先）",
            f"- 优先级：{' → '.join(str(x) for x in (orch.get('priority') or version_ids))}",
        ]
    )
    if orch.get("unparsed_clauses"):
        lines.append(
            "- 补充说明（未结构化进编排）：" + "；".join(orch["unparsed_clauses"])
        )
    lines.extend(
        [
            "",
            "## 实际执行规则",
            "",
            rules_block,
            "",
            "## 涨跌与信号时点",
            "",
            "按策略执行顺序列出每一次买入、卖出、冲突压制与期末清仓：",
        ]
    )
    signals = result.get("signal_days") or []
    if not signals:
        lines.append("- （区间内无买卖信号）")
    else:
        for item in signals:
            price = item.get("price")
            shares = item.get("shares")
            price_txt = f"{float(price):.4f}" if price is not None else "-"
            shares_txt = f"{float(shares):.4f}" if shares is not None else "-"
            lines.append(
                f"- {item['date']} · **{item.get('note') or item.get('kind')}**"
                f" · 价格 {price_txt} · 数量 {shares_txt}"
            )
    lines.extend(["", "## 模型总结", critique.get("summary") or "（无）", "", "### 优点"])
    for item in critique.get("pros") or []:
        lines.append(f"- {item}")
    lines.extend(["", "### 缺点"])
    for item in critique.get("cons") or []:
        lines.append(f"- {item}")
    lines.extend(["", "### 改进空间"])
    for item in critique.get("improvements") or []:
        lines.append(f"- {item}")
    lines.append(
        f"- 是否建议继续迭代：{'是' if critique.get('worth_iterating') else '可先观察'}"
        f"（来源：{critique.get('source')}）"
    )
    attribution = result.get("attribution") or {}
    if attribution:
        lines.extend(["", "## 结构化归因", ""])
        for note in attribution.get("period_notes") or []:
            lines.append(f"- {note}")
        rel = attribution.get("relative_to_buy_hold") or {}
        if rel:
            lines.append(
                f"- 相对买入持有差距：{rel.get('gap')} "
                f"（策略 {rel.get('strategy_return')} / 持有 {rel.get('buy_hold_return')}）"
            )
        for issue in attribution.get("rule_issues") or []:
            lines.append(f"- 规则问题：{issue}")
        for driver in attribution.get("drivers") or []:
            lines.append(f"- 驱动[{driver.get('code')}]：{driver.get('detail')}")
        lines.append(f"- 数据标注：pit_approx={attribution.get('pit_approx')}")
    patch = result.get("draft_patch") or {}
    if patch:
        lines.extend(
            [
                "",
                "## 升版补丁草案",
                f"- 状态：{patch.get('status')}",
                f"- 说明：{patch.get('rationale') or '（无）'}",
                "",
            ]
        )
        for item in patch.get("diff_summary") or []:
            lines.append(f"- {item}")
    return "\n".join(lines)


async def run_strategy_backtest_job(job_id: UUID) -> None:
    async with db_session.async_session_factory() as session:
        job = await session.get(Job, job_id)
        if job is None:
            raise LookupError(f"Job {job_id} not found")
        job.status = "running"
        job.error_text = None
        await session.commit()
        input_json = dict(job.input_json or {})

    try:
        raw_ids = input_json.get("strategy_version_ids") or [
            input_json["strategy_version_id"]
        ]
        version_ids = [UUID(str(v)) for v in raw_ids]
        start = str(input_json["start"])
        end = str(input_json["end"])
        ticker = normalize_job_ticker(str(input_json["ticker"]))
        notes = str(input_json.get("notes") or input_json.get("orchestration_text") or "")

        # (version_id, strategy_id, strategy_name, rules, refresh_note)
        packed: list[tuple[str, str, str, StrategyRules, str | None]] = []
        async with db_session.async_session_factory() as session:
            for version_id in version_ids:
                ver = await session.get(StrategyVersion, version_id)
                if ver is None:
                    raise ValueError(f"strategy version not found: {version_id}")
                strat = await session.get(Strategy, ver.strategy_id)
                stored = StrategyRules.model_validate(ver.rules_json)
                rules, refresh_note = await _rules_for_backtest(stored, job_id=job_id)
                strategy_name = strat.name if strat else str(ver.strategy_id)
                packed.append(
                    (
                        str(version_id),
                        str(ver.strategy_id),
                        strategy_name,
                        rules,
                        refresh_note,
                    )
                )

        lookback = max_entry_lookback([rules for _, _, _, rules, _ in packed])
        fetch_start = (
            date.fromisoformat(start) - timedelta(days=max(lookback * 3, 40))
        ).isoformat()
        service = get_data_service()
        bars_result = await service.get_bars(ticker, fetch_start, end, "qfq")
        bars = [
            {
                "trade_date": bar.trade_date,
                "open": float(bar.open),
                "high": float(bar.high),
                "low": float(bar.low),
                "close": float(bar.close),
                "volume": float(bar.volume),
                "amount": float(bar.amount) if bar.amount is not None else None,
                "turnover_rate": (
                    float(bar.turnover_rate) if bar.turnover_rate is not None else None
                ),
            }
            for bar in bars_result.bars
        ]

        sim_packed = [(vid, name, rules) for vid, _, name, rules, _ in packed]
        metrics = simulate_strategies(
            sim_packed,
            bars,
            start,
            end,
            orchestration_text=notes,
        )
        critique = await _llm_summary(job_id, metrics, packed[0][3])
        rules_summaries = []
        for sid, _, name, rules, refresh_note in packed:
            rules_summaries.append(
                f"### {name} (`{sid}`)\n"
                f"{_rules_summary_markdown(rules, note=refresh_note)}"
            )
        metrics_out = {
            "strategy_return": metrics["strategy_return"],
            "strategy_direction": metrics["strategy_direction"],
            "buy_hold_return": metrics["buy_hold_return"],
            "buy_hold_direction": metrics["buy_hold_direction"],
            "max_drawdown": metrics["max_drawdown"],
            "trade_count": metrics["trade_count"],
            "round_trip_count": metrics.get("round_trip_count"),
            "win_rate": metrics.get("win_rate"),
            "payoff_ratio": metrics.get("payoff_ratio"),
            "avg_holding_days": metrics.get("avg_holding_days"),
            "avg_win_pct": metrics.get("avg_win_pct"),
            "avg_loss_pct": metrics.get("avg_loss_pct"),
            "final_equity": metrics["final_equity"],
            "open_position": metrics["open_position"],
        }
        primary_vid, primary_sid, primary_name, primary_rules, _ = packed[0]
        promo = await generate_draft_patch(
            job_id=job_id,
            strategy_id=UUID(primary_sid),
            base_version_id=UUID(primary_vid),
            rules=primary_rules,
            metrics=metrics_out,
            critique=critique,
            ticker=ticker,
            start=start,
            end=end,
            signal_days=metrics.get("signal_days"),
            round_trips=metrics.get("round_trips"),
        )
        result = {
            "ticker": ticker,
            "start": start,
            "end": end,
            "strategy_version_id": primary_vid,
            "strategy_version_ids": [vid for vid, _, _, _, _ in packed],
            "strategy_id": primary_sid,
            "strategy_name": primary_name,
            "strategy_names": [name for _, _, name, _, _ in packed],
            "notes": notes or None,
            "rules_summary": "\n\n".join(rules_summaries),
            "orchestration": metrics.get("orchestration"),
            "metrics": metrics_out,
            "signal_days": metrics["signal_days"],
            "round_trips": metrics["round_trips"],
            "trades": metrics["trades"],
            "critique": critique,
            "attribution": promo["attribution"],
            "draft_patch": promo["draft_patch"],
            "eval_set_id": promo["eval_set_id"],
            "sources": [
                {
                    "index": 1,
                    "tool": "get_bars",
                    "source": getattr(getattr(bars_result, "meta", None), "source", "market"),
                    "as_of": end,
                }
            ],
        }
        report = _report_markdown(result)

        async with db_session.async_session_factory() as session:
            job = await session.get(Job, job_id)
            if job is None:
                raise LookupError(f"Job {job_id} missing at persist")
            job.status = "succeeded"
            job.result_json = result
            existing = (
                await session.execute(select(RunSnapshot).where(RunSnapshot.job_id == job_id))
            ).scalar_one_or_none()
            if existing is None:
                session.add(
                    RunSnapshot(
                        job_id=job_id,
                        state_json={"job_type": "strategy_backtest", **result["metrics"]},
                        report_markdown=report,
                        sources_json=result["sources"],
                    )
                )
            else:
                existing.state_json = {"job_type": "strategy_backtest", **result["metrics"]}
                existing.report_markdown = report
                existing.sources_json = result["sources"]
            await session.commit()
    except Exception as exc:
        logger.exception("strategy_backtest job %s failed", job_id)
        async with db_session.async_session_factory() as session:
            job = await session.get(Job, job_id)
            if job is not None:
                job.status = "failed"
                job.error_text = f"{type(exc).__name__}: {exc}"
                await session.commit()
        raise
