"""Natural-language orchestration for multi-strategy backtests."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field


class OrchestrationCondition(BaseModel):
    strategy_key: str  # version id or matched label key
    when: Literal["flat", "in_position"]


class OrchestrationPlan(BaseModel):
    priority: list[str] = Field(default_factory=list)
    conditions: list[OrchestrationCondition] = Field(default_factory=list)
    unparsed_clauses: list[str] = Field(default_factory=list)
    conflict_policy: Literal["selection_order"] = "selection_order"


_PRIORITY_RE = re.compile(
    r"(?:优先(?:执行|使用)?|先(?:执行|用)?)\s*[「『]?([^，。；;\n]+)[」』]?"
    r".{0,12}(?:再(?:执行|用)?|然后|其次)\s*[「『]?([^，。；;\n]+)[」』]?"
)
_FLAT_RE = re.compile(r"(?:空仓|未持仓|没有持仓)时.{0,20}([^\s，。；;]+)")
_POS_RE = re.compile(r"(?:持仓|有仓)时.{0,20}([^\s，。；;]+)")


def _match_label(token: str, strategy_labels: dict[str, str]) -> str | None:
    """Map a free-text token to a strategy_version_id using name/id labels."""
    cleaned = token.strip().strip("「」『』《》\"'")
    if not cleaned:
        return None
    if cleaned in strategy_labels:
        return cleaned
    lower = cleaned.lower()
    for sid, name in strategy_labels.items():
        if cleaned == name or lower == name.lower() or cleaned in name or name in cleaned:
            return sid
        if cleaned == sid or cleaned.startswith(sid[:8]):
            return sid
    return None


def parse_orchestration(
    text: str,
    *,
    strategy_labels: dict[str, str],
    default_order: list[str],
) -> OrchestrationPlan:
    """Parse optional NL orchestration; fall back to selection order."""
    raw = (text or "").strip()
    priority = list(default_order)
    conditions: list[OrchestrationCondition] = []
    unparsed: list[str] = []

    if not raw:
        return OrchestrationPlan(priority=priority, conditions=[], unparsed_clauses=[])

    consumed: list[tuple[int, int]] = []

    m = _PRIORITY_RE.search(raw)
    if m:
        a = _match_label(m.group(1), strategy_labels)
        b = _match_label(m.group(2), strategy_labels)
        if a and b and a != b:
            rest = [x for x in default_order if x not in {a, b}]
            priority = [a, b, *rest]
            consumed.append(m.span())
        else:
            unparsed.append(m.group(0).strip())
            consumed.append(m.span())

    for rx, when in ((_FLAT_RE, "flat"), (_POS_RE, "in_position")):
        for cm in rx.finditer(raw):
            key = _match_label(cm.group(1), strategy_labels)
            if key:
                conditions.append(OrchestrationCondition(strategy_key=key, when=when))  # type: ignore[arg-type]
                consumed.append(cm.span())
            else:
                unparsed.append(cm.group(0).strip())
                consumed.append(cm.span())

    # Leftover non-whitespace clauses not consumed
    leftover = raw
    for start, end in sorted(consumed, reverse=True):
        leftover = leftover[:start] + " " + leftover[end:]
    for part in re.split(r"[。；;\n]+", leftover):
        part = part.strip(" ，,")
        if len(part) >= 4 and part not in unparsed:
            # Ignore pure priority filler if already handled
            if re.fullmatch(r"按勾选顺序.*", part):
                continue
            unparsed.append(part)

    return OrchestrationPlan(
        priority=priority,
        conditions=conditions,
        unparsed_clauses=unparsed,
        conflict_policy="selection_order",
    )


def strategy_allowed(
    plan: OrchestrationPlan,
    strategy_id: str,
    *,
    in_position: bool,
) -> bool:
    """Return False when a condition binds this strategy and is not met."""
    relevant = [c for c in plan.conditions if c.strategy_key == strategy_id]
    if not relevant:
        return True
    for cond in relevant:
        if cond.when == "flat" and in_position:
            return False
        if cond.when == "in_position" and not in_position:
            return False
    return True
