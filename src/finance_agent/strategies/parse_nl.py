"""Natural language → StrategyRules (LLM first, heuristic fallback)."""

from __future__ import annotations

import logging
import re
from uuid import UUID

from finance_agent.llm.gateway import LlmRoute, complete_json
from finance_agent.strategies.dsl import RuleClause, RiskRules, StrategyRules

logger = logging.getLogger(__name__)

_STRATEGY_SCHEMA = {
    "type": "object",
    "properties": {
        "horizon_days": {"type": "integer"},
        "entry": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "when": {
                        "type": "string",
                        "enum": [
                            "close_above_ma",
                            "close_below_ma",
                            "close_up_pct_from_low",
                            "close_down_pct_from_high",
                            "always",
                        ],
                    },
                    "params": {"type": "object"},
                },
                "required": ["id", "when"],
            },
        },
        "exit": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "when": {
                        "type": "string",
                        "enum": [
                            "close_above_ma",
                            "close_below_ma",
                            "close_up_pct_from_low",
                            "close_down_pct_from_high",
                            "always",
                        ],
                    },
                    "params": {"type": "object"},
                },
                "required": ["id", "when"],
            },
        },
        "risk": {
            "type": "object",
            "properties": {
                "stop_loss_pct": {"type": ["number", "null"]},
                "take_profit_pct": {"type": ["number", "null"]},
                "max_position_pct": {"type": ["number", "null"]},
            },
        },
        "unparsed_clauses": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["entry", "exit", "risk"],
}

_SYSTEM = (
    "Convert a Chinese or English A-share trading strategy description into a JSON DSL. "
    "Only use when values: close_above_ma, close_below_ma, close_up_pct_from_low, "
    "close_down_pct_from_high, always. "
    "Percentages in risk.* must be fractions in (0,1], e.g. 8% stop -> 0.08. "
    "Put clauses you cannot map into unparsed_clauses. Do not invent tickers or prices."
)

_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_MA_RE = re.compile(r"(?:均线|MA|ma)\s*(\d{1,3})", re.IGNORECASE)
_WINDOW_RE = re.compile(r"(\d{1,3})\s*日")


def _pct_to_frac(text: str) -> float | None:
    m = _PCT_RE.search(text)
    if not m:
        return None
    return float(m.group(1)) / 100.0


def heuristic_parse(text: str) -> StrategyRules:
    """Deterministic keyword parser used when LLM is unavailable."""
    entry: list[RuleClause] = []
    exit_rules: list[RuleClause] = []
    unparsed: list[str] = []
    risk = RiskRules()

    lower = text
    # Entry: breakout / above MA
    if any(k in lower for k in ("突破", "站上", "上穿", "金叉", "买入", "做多", "开仓")):
        window = 20
        m = _MA_RE.search(lower) or _WINDOW_RE.search(lower)
        if m:
            window = int(m.group(1))
        entry.append(RuleClause(id="e1", when="close_above_ma", params={"window": window}))
    # Exit: breakdown / below MA
    if any(k in lower for k in ("跌破", "下穿", "死叉", "卖出", "平仓", "离场")):
        window = 20
        m = _MA_RE.search(lower) or _WINDOW_RE.search(lower)
        if m:
            window = int(m.group(1))
        exit_rules.append(RuleClause(id="x1", when="close_below_ma", params={"window": window}))

    pcts = [float(x) / 100.0 for x in _PCT_RE.findall(lower)]
    pct_iter = iter(pcts)

    def _next_pct(default: float | None = None) -> float | None:
        return next(pct_iter, default)

    if "止损" in lower:
        risk.stop_loss_pct = _next_pct(0.08)
    if "止盈" in lower:
        risk.take_profit_pct = _next_pct(_pct_to_frac(lower))
    if any(k in lower for k in ("仓位", "单票", "持仓上限")) or (
        "不超过" in lower and "仓" in lower
    ):
        # Prefer remaining percentage after stop/take-profit consumption.
        risk.max_position_pct = _next_pct(_pct_to_frac(lower))

    # If nothing structured, keep whole text as unparsed so DSL still validates
    if not entry and not exit_rules and not any(
        [risk.stop_loss_pct, risk.take_profit_pct, risk.max_position_pct]
    ):
        unparsed.append(text.strip())
        # minimal always rule so empty structured strategies with only unparsed still need
        # at least one clause OR unparsed — StrategyRules allows unparsed-only
    else:
        # leftover sentences that mention complex ideas we don't map
        for key in ("量能", "成交量", "板块", "情绪", "MACD", "RSI", "布林"):
            if key in lower:
                unparsed.append(f"未结构化提及: {key}")

    return StrategyRules(
        source_text=text,
        entry=entry,
        exit=exit_rules,
        risk=risk,
        unparsed_clauses=unparsed,
    )


async def parse_strategy_nl(
    text: str,
    *,
    job_id: UUID | None = None,
) -> StrategyRules:
    text = text.strip()
    if not text:
        raise ValueError("strategy text is empty")

    try:
        raw = await complete_json(
            LlmRoute.coder,
            _SYSTEM,
            text,
            "strategy_rules",
            _STRATEGY_SCHEMA,
            job_id=job_id,
        )
        raw["source_text"] = text
        if "unparsed_clauses" not in raw:
            raw["unparsed_clauses"] = []
        return StrategyRules.model_validate(raw)
    except Exception as exc:  # noqa: BLE001
        logger.info("LLM strategy parse unavailable (%s); using heuristic", exc)
        return heuristic_parse(text)
