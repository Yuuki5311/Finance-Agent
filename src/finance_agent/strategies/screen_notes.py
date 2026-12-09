"""Compile free-form strategy-screen notes into hard filters + extra entry rules.

LLM (when available) maps quantitative language into the existing DSL / a small
hard-filter set. Subjective or unsupported clauses become narrative/unparsed and
never silently affect matching.
"""

from __future__ import annotations

import logging
import re
from typing import Any, get_args
from uuid import UUID

from pydantic import BaseModel, Field

from finance_agent.llm.gateway import LlmRoute, complete_json
from finance_agent.strategies.dsl import RuleClause, RuleWhen

_ALLOWED_WHEN = set(get_args(RuleWhen))

logger = logging.getLogger(__name__)

SCREEN_NOTES_STRATEGY_ID = "__screen_notes__"

_ST_NAME_RE = re.compile(r"^(?:\*ST|ST)", re.IGNORECASE)
_EXCLUDE_ST_RE = re.compile(r"(排除|不要|剔除|忽略).{0,6}(?:\*?ST|ST股?)|非\s*ST|不要\s*ST")
_MIN_CLOSE_RE = re.compile(
    r"(?:收盘价|股价|价格).{0,4}(?:大于|高于|超过|>=|>)\s*(\d+(?:\.\d+)?)"
    r"|(\d+(?:\.\d+)?)\s*元?\s*(?:以上|及以上)"
)
_MAX_CLOSE_RE = re.compile(
    r"(?:收盘价|股价|价格).{0,4}(?:小于|低于|不超过|<=|<)\s*(\d+(?:\.\d+)?)"
    r"|(\d+(?:\.\d+)?)\s*元?\s*(?:以下|及以下)"
)

_COMPILE_SCHEMA = {
    "type": "object",
    "required": ["extra_entry", "hard_filters", "narrative", "unparsed"],
    "properties": {
        "extra_entry": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["id", "when", "params"],
                "properties": {
                    "id": {"type": "string"},
                    "when": {
                        "type": "string",
                        "enum": [
                            "close_above_ma",
                            "close_below_ma",
                            "close_up_pct_from_low",
                            "close_down_pct_from_high",
                            "ma_cross_up",
                            "ma_cross_down",
                            "always",
                        ],
                    },
                    "params": {"type": "object"},
                },
            },
        },
        "hard_filters": {
            "type": "object",
            "properties": {
                "exclude_st": {"type": ["boolean", "null"]},
                "min_close": {"type": ["number", "null"]},
                "max_close": {"type": ["number", "null"]},
            },
        },
        "narrative": {"type": "array", "items": {"type": "string"}},
        "unparsed": {"type": "array", "items": {"type": "string"}},
    },
}

_SYSTEM = (
    "你把用户的「策略选股补充说明」编译成结构化筛选条件。"
    "只能输出 JSON。能量化、且能映射到给定字段的才放进 extra_entry / hard_filters；"
    "主观叙事（如情绪好、逻辑顺、适合短线）放入 narrative；"
    "像量化但当前 DSL 未支持的条款（如市值阈值、行业轮动）放入 unparsed；"
    "日线已含 volume/turnover_rate，但策略条件映射仍需显式 DSL 字段。"
    "不要发明 ticker。不要使用 always 除非用户明确说无额外条件。"
    "pct 类参数用小数（5%=0.05）。hard_filters 仅允许 exclude_st / min_close / max_close。"
)


class ScreenHardFilters(BaseModel):
    exclude_st: bool | None = None
    min_close: float | None = None
    max_close: float | None = None

    def active(self) -> bool:
        return any(
            [
                self.exclude_st is True,
                self.min_close is not None,
                self.max_close is not None,
            ]
        )


class ScreenNotesPlan(BaseModel):
    source_text: str = ""
    extra_entry: list[RuleClause] = Field(default_factory=list)
    hard_filters: ScreenHardFilters = Field(default_factory=ScreenHardFilters)
    narrative: list[str] = Field(default_factory=list)
    unparsed: list[str] = Field(default_factory=list)
    applied_summaries: list[str] = Field(default_factory=list)

    def affects_screening(self) -> bool:
        return bool(self.extra_entry) or self.hard_filters.active()


def _summarize(plan: ScreenNotesPlan) -> list[str]:
    lines: list[str] = []
    if plan.hard_filters.exclude_st:
        lines.append("硬滤：排除 ST / *ST")
    if plan.hard_filters.min_close is not None:
        lines.append(f"硬滤：收盘价 ≥ {plan.hard_filters.min_close}")
    if plan.hard_filters.max_close is not None:
        lines.append(f"硬滤：收盘价 ≤ {plan.hard_filters.max_close}")
    for clause in plan.extra_entry:
        lines.append(f"额外进场：{clause.when} {clause.params}")
    return lines


def _consume_spans(text: str, spans: list[tuple[int, int]]) -> str:
    leftover = text
    for start, end in sorted(spans, reverse=True):
        leftover = leftover[:start] + " " + leftover[end:]
    return leftover


def heuristic_compile_screen_notes(text: str) -> ScreenNotesPlan:
    """Deterministic fallback when LLM is unavailable."""
    raw = (text or "").strip()
    if not raw:
        return ScreenNotesPlan(source_text="")
    spans: list[tuple[int, int]] = []
    hard = ScreenHardFilters()
    if m := _EXCLUDE_ST_RE.search(raw):
        hard.exclude_st = True
        spans.append(m.span())
    if m := _MIN_CLOSE_RE.search(raw):
        hard.min_close = float(m.group(1) or m.group(2))
        spans.append(m.span())
    if m := _MAX_CLOSE_RE.search(raw):
        hard.max_close = float(m.group(1) or m.group(2))
        spans.append(m.span())

    leftover = _consume_spans(raw, spans)
    narrative: list[str] = []
    unparsed: list[str] = []
    subjective = re.compile(
        r"情绪|逻辑|题材|故事|看好|感觉|适合短线|适合长线|盘感|热度"
    )
    for part in re.split(r"[。；;\n]+", leftover):
        part = part.strip(" ，,")
        if len(part) < 2:
            continue
        if subjective.search(part):
            narrative.append(part)
        else:
            unparsed.append(part)
    plan = ScreenNotesPlan(
        source_text=raw,
        hard_filters=hard,
        narrative=narrative,
        unparsed=unparsed,
    )
    plan.applied_summaries = _summarize(plan)
    return plan


def _coerce_entry(items: list[Any]) -> list[RuleClause]:
    out: list[RuleClause] = []
    for i, item in enumerate(items or []):
        if not isinstance(item, dict):
            continue
        when = str(item.get("when") or "")
        if when not in _ALLOWED_WHEN or when == "always":
            continue
        try:
            out.append(
                RuleClause(
                    id=str(item.get("id") or f"notes_{i+1}"),
                    when=when,  # type: ignore[arg-type]
                    params=dict(item.get("params") or {}),
                )
            )
        except Exception:
            logger.info("skip invalid screen-notes clause: %s", item)
    return out


async def compile_screen_notes(
    text: str,
    *,
    job_id: UUID | None = None,
    user_id: UUID | None = None,
) -> ScreenNotesPlan:
    raw = (text or "").strip()
    if not raw:
        return ScreenNotesPlan(source_text="")
    base = heuristic_compile_screen_notes(raw)
    try:
        parsed = await complete_json(
            LlmRoute.lite,
            _SYSTEM,
            raw,
            "screen_notes",
            _COMPILE_SCHEMA,
            job_id=job_id,
            user_id=user_id,
            feature="策略选股",
        )
    except Exception as exc:  # noqa: BLE001
        logger.info("screen notes LLM compile unavailable (%s); heuristic only", exc)
        return base

    hard_raw = parsed.get("hard_filters") or {}
    hard = ScreenHardFilters(
        exclude_st=hard_raw.get("exclude_st")
        if hard_raw.get("exclude_st") is not None
        else base.hard_filters.exclude_st,
        min_close=hard_raw.get("min_close")
        if hard_raw.get("min_close") is not None
        else base.hard_filters.min_close,
        max_close=hard_raw.get("max_close")
        if hard_raw.get("max_close") is not None
        else base.hard_filters.max_close,
    )
    # Prefer heuristic ST/price if LLM omitted them but regex found them.
    if base.hard_filters.exclude_st:
        hard.exclude_st = True
    if base.hard_filters.min_close is not None and hard.min_close is None:
        hard.min_close = base.hard_filters.min_close
    if base.hard_filters.max_close is not None and hard.max_close is None:
        hard.max_close = base.hard_filters.max_close

    entry = _coerce_entry(list(parsed.get("extra_entry") or []))
    narrative = [str(x).strip() for x in (parsed.get("narrative") or []) if str(x).strip()]
    unparsed = [str(x).strip() for x in (parsed.get("unparsed") or []) if str(x).strip()]
    # Keep heuristic leftovers if LLM dropped them.
    for item in base.narrative:
        if item not in narrative and item not in unparsed:
            narrative.append(item)
    for item in base.unparsed:
        if item not in unparsed and item not in narrative:
            unparsed.append(item)

    plan = ScreenNotesPlan(
        source_text=raw,
        extra_entry=entry,
        hard_filters=hard,
        narrative=narrative,
        unparsed=unparsed,
    )
    plan.applied_summaries = _summarize(plan)
    return plan


def security_display_name(ticker: str) -> str:
    from finance_agent.data.security_names import get_name_catalog

    code = re.search(r"(\d{6})", ticker or "")
    bare = code.group(1) if code else (ticker or "").strip()
    cat = get_name_catalog()
    if cat and bare in cat.code_to_name:
        return cat.code_to_name[bare]
    return bare


def apply_hard_filters(
    *,
    ticker: str,
    bars: list[dict[str, Any]],
    filters: ScreenHardFilters,
    name: str | None = None,
) -> tuple[bool, str]:
    """Return (ok, reason). Empty/inactive filters always pass."""
    if not filters.active():
        return True, ""
    display = name or security_display_name(ticker)
    if filters.exclude_st and _ST_NAME_RE.match(display.strip()):
        return False, f"硬滤未通过：{display} 为 ST"
    if not bars:
        return False, "硬滤未通过：无行情"
    close = float(bars[-1].get("close") or 0)
    if filters.min_close is not None and close < float(filters.min_close):
        return False, f"硬滤未通过：收盘价 {close} < {filters.min_close}"
    if filters.max_close is not None and close > float(filters.max_close):
        return False, f"硬滤未通过：收盘价 {close} > {filters.max_close}"
    return True, ""
