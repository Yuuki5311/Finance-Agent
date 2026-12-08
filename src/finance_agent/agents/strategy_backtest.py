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
from finance_agent.strategies.dsl import StrategyRules
from finance_agent.strategies.evaluate import max_entry_lookback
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
        f"trade_count={metrics['trade_count']}, win_rate={metrics['win_rate']}, "
        f"strategy_direction={metrics['strategy_direction']}\n"
        "请用中文总结策略优缺点，并判断是否值得改进；improvements 给出可执行建议。"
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


def _rules_summary_markdown(rules: StrategyRules) -> str:
    lines = [
        f"- 原文：{rules.source_text or '（无）'}",
        "- 入场："
        + (
            ", ".join(
                f"`{c.when}` {c.params}" for c in rules.entry
            )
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
            "- 网格："
            + (
                f"步进={rules.grid.step_pct} 加仓={rules.grid.buy_pct} 减仓={rules.grid.sell_pct}"
                if rules.grid.enabled
                else "（无）"
            )
        ),
    ]
    if rules.unparsed_clauses:
        lines.append("- 未结构化：" + "；".join(rules.unparsed_clauses))
    return "\n".join(lines)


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
        f"- 完整回合胜率："
        + (
            f"{metrics['win_rate']:.0%}"
            if metrics.get("win_rate") is not None
            else "（无完整回合）"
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

        packed: list[tuple[str, str, StrategyRules]] = []
        async with db_session.async_session_factory() as session:
            for version_id in version_ids:
                ver = await session.get(StrategyVersion, version_id)
                if ver is None:
                    raise ValueError(f"strategy version not found: {version_id}")
                strat = await session.get(Strategy, ver.strategy_id)
                rules = StrategyRules.model_validate(ver.rules_json)
                strategy_name = strat.name if strat else str(ver.strategy_id)
                packed.append((str(version_id), strategy_name, rules))

        lookback = max_entry_lookback([rules for _, _, rules in packed])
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
            }
            for bar in bars_result.bars
        ]

        metrics = simulate_strategies(
            packed,
            bars,
            start,
            end,
            orchestration_text=notes,
        )
        critique = await _llm_summary(job_id, metrics, packed[0][2])
        rules_summaries = []
        for sid, name, rules in packed:
            rules_summaries.append(f"### {name} (`{sid}`)\n{_rules_summary_markdown(rules)}")
        result = {
            "ticker": ticker,
            "start": start,
            "end": end,
            "strategy_version_id": packed[0][0],
            "strategy_version_ids": [sid for sid, _, _ in packed],
            "strategy_name": packed[0][1],
            "strategy_names": [name for _, name, _ in packed],
            "notes": notes or None,
            "rules_summary": "\n\n".join(rules_summaries),
            "orchestration": metrics.get("orchestration"),
            "metrics": {
                "strategy_return": metrics["strategy_return"],
                "strategy_direction": metrics["strategy_direction"],
                "buy_hold_return": metrics["buy_hold_return"],
                "buy_hold_direction": metrics["buy_hold_direction"],
                "max_drawdown": metrics["max_drawdown"],
                "trade_count": metrics["trade_count"],
                "win_rate": metrics["win_rate"],
                "final_equity": metrics["final_equity"],
                "open_position": metrics["open_position"],
            },
            "signal_days": metrics["signal_days"],
            "round_trips": metrics["round_trips"],
            "trades": metrics["trades"],
            "critique": critique,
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
