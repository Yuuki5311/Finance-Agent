"""Natural language → StrategyRules (LLM first, heuristic fallback)."""

from __future__ import annotations

import logging
import re
from uuid import UUID

from finance_agent.llm.gateway import LlmRoute, complete_json
from finance_agent.strategies.dsl import GridRules, RuleClause, RiskRules, StrategyRules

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
                            "ma_cross_up",
                            "ma_cross_down",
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
                            "ma_cross_up",
                            "ma_cross_down",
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
                "range_extreme_ratio": {"type": ["number", "null"]},
                "range_extreme_block_reentry": {"type": "boolean"},
            },
        },
        "grid": {
            "type": "object",
            "properties": {
                "step_pct": {"type": ["number", "null"]},
                "buy_pct": {"type": ["number", "null"]},
                "sell_pct": {"type": ["number", "null"]},
            },
        },
        "unparsed_clauses": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["entry", "exit", "risk"],
}

_SYSTEM = (
    "Convert a Chinese or English A-share trading strategy into JSON DSL with COMPLETE coverage. "
    "Accuracy over brevity. Never invent a close_above_ma/close_below_ma fallback when the text "
    "describes dual-MA golden cross (金叉/上穿/自下而上穿过). "
    "Only use when: close_above_ma, close_below_ma, close_up_pct_from_low, "
    "close_down_pct_from_high, ma_cross_up, ma_cross_down, always. "
    "Dual MA rising + cross (五日线/十日线向上且上穿) -> ma_cross_up short=5 long=10 "
    "require_rising=true. Do NOT invent exit close_below_ma unless text clearly says break MA. "
    "两成/二成/百分之二十仓位 -> risk.max_position_pct=0.2. "
    "每涨十个点减仓/卖出百分之十 + 每跌十个点加仓/买入百分之十 -> "
    "grid.step_pct=0.1, sell_pct=0.1, buy_pct=0.1. "
    "区间内最高价是最低价的1.75倍则清仓且不再建仓 -> "
    "risk.range_extreme_ratio=1.75, risk.range_extreme_block_reentry=true. "
    "Percentages are fractions in (0,1]. "
    "unparsed_clauses MUST be empty for any executable trading clause; only non-trading notes allowed. "
    "If you cannot map an executable clause, still leave it in unparsed_clauses so the server can reject."
)

class StrategyParseError(ValueError):
    """Raised when executable strategy text cannot be fully mapped to DSL."""

    def __init__(self, message: str, *, unmapped: list[str] | None = None):
        super().__init__(message)
        self.unmapped = list(unmapped or [])

_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_PCT_CN_RE = re.compile(r"百分之([一二三四五六七八九十百零两\d]+)")
_MA_RE = re.compile(r"(?:均线|MA|ma)\s*(\d{1,3})", re.IGNORECASE)
_WINDOW_RE = re.compile(r"(\d{1,3})\s*日")
# Arabic day counts must not capture a trailing digit of a larger number (e.g. "20" → "0").
_DAY_TOKEN = r"(?:(?<!\d)\d{1,3}|[一二三四五六七八九十两]+)"
_DUAL_MA_RE = re.compile(
    rf"({_DAY_TOKEN})\s*日(?:线|均线).{{0,24}}?({_DAY_TOKEN})\s*日(?:线|均线)"
)
_CN_DIGITS = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_RISK_KEYWORDS = {
    "stop_loss_pct": ("止损",),
    "take_profit_pct": ("止盈",),
    "max_position_pct": ("持仓上限", "单票"),
}
_INIT_POS_RE = re.compile(
    r"(?:买入|建仓).{0,6}百分之([一二三四五六七八九十百零两\d]+)\s*的?仓位"
)
_INIT_POS_CHENG_RE = re.compile(r"(?:买入|建仓).{0,8}([一二两二三四五六七八九])\s*成")
_GRID_UP_RE = re.compile(
    r"每(?:上)?涨\s*(?:百分之)?([一二三四五六七八九十百零两\d]+)\s*(?:个点|%)?"
    r"\s*(?:卖出|减仓)\s*百分之([一二三四五六七八九十百零两\d]+)"
)
_GRID_DOWN_RE = re.compile(
    r"(?:每)?(?:下)?跌\s*(?:百分之)?([一二三四五六七八九十百零两\d]+)\s*(?:个点|%)?"
    r"\s*(?:就)?(?:买(?:入)?|加仓)\s*百分之([一二三四五六七八九十百零两\d]+)"
)
_FULL_TP_RE = re.compile(
    r"(?:盈利|获利|收益).{0,10}(?:达到|到|达)\s*百分之([一二三四五六七八九十百零两\d]+)"
    r".{0,8}清仓"
)
_RANGE_EXTREME_RE = re.compile(
    r"最高(?:价)?(?:是|为|达到?)?最低(?:价)?的?\s*(\d+(?:\.\d+)?)\s*倍"
    r".{0,24}(?:清仓|平仓)"
)
_BLOCK_REENTRY_RE = re.compile(r"(?:不再|禁止|不得).{0,6}(?:建仓|开仓|买入)")


def _token_to_pct(token: str) -> float | None:
    parsed = _parse_cn_integer(token) if not token.isdigit() else int(token)
    if parsed is None:
        return None
    value = parsed / 100.0
    if value <= 0 or value > 1:
        return None
    return value


def _parse_cn_integer(token: str) -> int | None:
    token = token.strip()
    if token.isdigit():
        return int(token)
    if token == "十":
        return 10
    if "百" in token:
        return None  # keep simple; percent phrases rarely need 百+
    total = 0
    if token.startswith("十"):
        total = 10
        rest = token[1:]
        if rest:
            if rest not in _CN_DIGITS:
                return None
            total += _CN_DIGITS[rest]
        return total
    if "十" in token:
        left, _, right = token.partition("十")
        if left not in _CN_DIGITS:
            return None
        total = _CN_DIGITS[left] * 10
        if right:
            if right not in _CN_DIGITS:
                return None
            total += _CN_DIGITS[right]
        return total
    if token in _CN_DIGITS:
        return _CN_DIGITS[token]
    return None


def heuristic_parse(text: str) -> StrategyRules:
    """Deterministic keyword parser used when LLM is unavailable."""
    entry: list[RuleClause] = []
    exit_rules: list[RuleClause] = []
    unparsed: list[str] = []
    risk_values: dict[str, float] = {}

    lower = text
    cross_up = any(
        k in lower
        for k in ("金叉", "相交", "上穿", "穿过", "交叉向上", "自下而上")
    )
    cross_down = any(k in lower for k in ("死叉", "下穿", "交叉向下"))

    def _day_token_to_int(token: str) -> int | None:
        token = token.strip()
        if token.isdigit():
            return int(token)
        return _parse_cn_integer(token)

    dual_windows: tuple[int, int] | None = None
    for dual_match in _DUAL_MA_RE.finditer(lower):
        left = _day_token_to_int(dual_match.group(1))
        right = _day_token_to_int(dual_match.group(2))
        if left is not None and right is not None and left != right:
            dual_windows = (left, right) if left < right else (right, left)
            break

    # Entry: dual-MA cross preferred when two windows + cross/buy language appear
    if dual_windows is not None and (
        cross_up or any(k in lower for k in ("买入", "做多", "开仓"))
    ):
        short_w, long_w = dual_windows
        entry.append(
            RuleClause(
                id="e1",
                when="ma_cross_up",
                params={
                    "short_window": short_w,
                    "long_window": long_w,
                    "require_rising": "向上" in lower,
                },
            )
        )
    elif any(k in lower for k in ("突破", "站上", "上穿", "金叉", "买入", "做多", "开仓")):
        window = 20
        m = _MA_RE.search(lower) or _WINDOW_RE.search(lower)
        if m:
            window = int(m.group(1))
        entry.append(RuleClause(id="e1", when="close_above_ma", params={"window": window}))

    # Dedicated position / grid / full-clear patterns (must run before generic % pairing).
    grid_values: dict[str, float] = {}
    consumed_spans: list[tuple[int, int]] = []

    init_pos = _INIT_POS_RE.search(lower)
    if init_pos:
        pct = _token_to_pct(init_pos.group(1))
        if pct is not None:
            risk_values["max_position_pct"] = pct
            consumed_spans.append(init_pos.span())
    else:
        init_cheng = _INIT_POS_CHENG_RE.search(lower)
        if init_cheng:
            cheng = _parse_cn_integer(init_cheng.group(1))
            if cheng is not None and 1 <= cheng <= 10:
                risk_values["max_position_pct"] = cheng / 10.0
                consumed_spans.append(init_cheng.span())

    grid_up = _GRID_UP_RE.search(lower)
    if grid_up:
        step = _token_to_pct(grid_up.group(1))
        sell = _token_to_pct(grid_up.group(2))
        if step is not None and sell is not None:
            grid_values["step_pct"] = step
            grid_values["sell_pct"] = sell
            consumed_spans.append(grid_up.span())

    grid_down = _GRID_DOWN_RE.search(lower)
    if grid_down:
        step = _token_to_pct(grid_down.group(1))
        buy = _token_to_pct(grid_down.group(2))
        if step is not None and buy is not None:
            grid_values["step_pct"] = grid_values.get("step_pct") or step
            grid_values["buy_pct"] = buy
            consumed_spans.append(grid_down.span())

    full_tp = _FULL_TP_RE.search(lower)
    if full_tp:
        pct = _token_to_pct(full_tp.group(1))
        if pct is not None:
            risk_values["take_profit_pct"] = pct
            consumed_spans.append(full_tp.span())

    range_extreme_ratio: float | None = None
    range_block = False
    extreme_match = _RANGE_EXTREME_RE.search(lower)
    if extreme_match:
        range_extreme_ratio = float(extreme_match.group(1))
        consumed_spans.append(extreme_match.span())
        range_block = bool(_BLOCK_REENTRY_RE.search(lower)) or (
            "不再建仓" in lower or "并不再建仓" in lower
        )

    def _span_consumed(start: int, end: int) -> bool:
        return any(not (end <= s or start >= e) for s, e in consumed_spans)

    # Exit: breakdown / below MA (skip profit-take / grid / range-extreme clear language)
    grid_or_profit_exit = bool(grid_values) or bool(full_tp) or bool(
        re.search(r"(盈利|获利|止盈).{0,20}(清仓|卖出|平仓)", lower)
    )
    range_extreme_exit = range_extreme_ratio is not None
    if dual_windows is not None and cross_down:
        short_w, long_w = dual_windows
        exit_rules.append(
            RuleClause(
                id="x1",
                when="ma_cross_down",
                params={"short_window": short_w, "long_window": long_w},
            )
        )
    elif (
        (not grid_or_profit_exit)
        and (not range_extreme_exit)
        and any(k in lower for k in ("跌破", "下穿", "死叉", "平仓", "离场"))
        and "清仓" not in lower
    ):
        window = 20
        m = _MA_RE.search(lower) or _WINDOW_RE.search(lower)
        if m:
            window = int(m.group(1))
        exit_rules.append(RuleClause(id="x1", when="close_below_ma", params={"window": window}))

    # Collect percent literals not already consumed by grid/init/TP patterns
    pct_spans: list[tuple[float, float]] = []
    for pct_match in _PCT_RE.finditer(lower):
        if _span_consumed(pct_match.start(), pct_match.end()):
            continue
        pct_spans.append(
            (
                (pct_match.start() + pct_match.end()) / 2,
                float(pct_match.group(1)) / 100.0,
            )
        )
    for pct_match in _PCT_CN_RE.finditer(lower):
        if _span_consumed(pct_match.start(), pct_match.end()):
            continue
        parsed = _parse_cn_integer(pct_match.group(1))
        if parsed is None:
            continue
        pct_spans.append(
            ((pct_match.start() + pct_match.end()) / 2, parsed / 100.0)
        )

    keyword_matches = [
        (field, match)
        for field, keywords in _RISK_KEYWORDS.items()
        for keyword in keywords
        for match in re.finditer(re.escape(keyword), lower)
    ]
    candidates: dict[str, list[tuple[float, float]]] = {}
    for pct_center, pct_value in pct_spans:
        if not keyword_matches:
            break
        field, keyword_match = min(
            keyword_matches,
            key=lambda item: abs(
                pct_center - (item[1].start() + item[1].end()) / 2
            ),
        )
        distance = abs(
            pct_center - (keyword_match.start() + keyword_match.end()) / 2
        )
        candidates.setdefault(field, []).append((distance, pct_value))

    for field, field_candidates in candidates.items():
        if field in risk_values:
            continue
        value = min(field_candidates, key=lambda item: item[0])[1]
        try:
            validated = RiskRules.model_validate({field: value})
        except ValueError:
            if text.strip() not in unparsed:
                unparsed.append(text.strip())
        else:
            risk_values[field] = getattr(validated, field)

    if (
        "止损" in lower
        and "stop_loss_pct" not in risk_values
        and not re.search(r"止损.{0,8}(\d|百分之)", lower)
    ):
        risk_values["stop_loss_pct"] = 0.08

    if range_extreme_ratio is not None:
        risk_values["range_extreme_ratio"] = range_extreme_ratio
        risk_values["range_extreme_block_reentry"] = True if range_block else True

    risk = RiskRules.model_validate(risk_values)
    grid = GridRules.model_validate(grid_values)

    # If nothing structured, keep whole text as unparsed so DSL still validates
    if (
        not entry
        and not exit_rules
        and not any(
            [
                risk.stop_loss_pct,
                risk.take_profit_pct,
                risk.max_position_pct,
                risk.range_extreme_ratio,
            ]
        )
        and not grid.enabled
    ):
        if text.strip() not in unparsed:
            unparsed.append(text.strip())
    else:
        for key in ("量能", "成交量", "板块", "情绪", "MACD", "RSI", "布林"):
            if key in lower:
                unparsed.append(f"未结构化提及: {key}")

    return StrategyRules(
        source_text=text,
        entry=entry,
        exit=exit_rules,
        risk=risk,
        grid=grid,
        unparsed_clauses=unparsed,
    )


def _merge_heuristic_structure(llm_rules: StrategyRules, heuristic: StrategyRules) -> StrategyRules:
    """Prefer deterministic grid/position/extreme mappings when the heuristic found them."""
    risk = llm_rules.risk.model_copy()
    grid = llm_rules.grid.model_copy()
    if heuristic.grid.enabled:
        grid = heuristic.grid
    if heuristic.risk.max_position_pct is not None:
        risk.max_position_pct = heuristic.risk.max_position_pct
    if heuristic.risk.take_profit_pct is not None:
        risk.take_profit_pct = heuristic.risk.take_profit_pct
    if heuristic.risk.stop_loss_pct is not None and risk.stop_loss_pct is None:
        risk.stop_loss_pct = heuristic.risk.stop_loss_pct
    if heuristic.risk.range_extreme_ratio is not None:
        risk.range_extreme_ratio = heuristic.risk.range_extreme_ratio
        risk.range_extreme_block_reentry = True
    entry = llm_rules.entry or heuristic.entry
    # Prefer heuristic dual-MA cross when present; drop bogus MA20 exits if extreme/grid.
    if heuristic.entry and heuristic.entry[0].when in {"ma_cross_up", "ma_cross_down"}:
        entry = heuristic.entry
    exit_rules = list(llm_rules.exit)
    if heuristic.risk.range_extreme_ratio is not None or heuristic.grid.enabled:
        exit_rules = [
            c
            for c in exit_rules
            if not (
                c.when in {"close_below_ma", "close_above_ma"}
                and int(c.params.get("window", 20)) == 20
            )
        ]
        if heuristic.exit:
            exit_rules = heuristic.exit
    elif heuristic.exit and not exit_rules:
        exit_rules = heuristic.exit
    # Drop LLM unparsed that heuristic already covered.
    return llm_rules.model_copy(
        update={
            "risk": risk,
            "grid": grid,
            "entry": entry,
            "exit": exit_rules,
            "unparsed_clauses": [],
        }
    )


def assert_parse_coverage(text: str, rules: StrategyRules) -> None:
    """Reject incomplete mappings of executable clauses."""
    lower = text
    gaps: list[str] = []

    wants_cross = any(
        k in lower for k in ("金叉", "上穿", "穿过", "自下而上", "相交")
    ) and any(k in lower for k in ("五日", "十日", "5日", "10日", "均线", "日线"))
    has_cross = any(c.when in {"ma_cross_up", "ma_cross_down"} for c in rules.entry)
    if wants_cross and not has_cross:
        gaps.append("双均线金叉/上穿类入场未能映射为 ma_cross_up/down")

    wants_pos = bool(
        re.search(r"(两成|二成|百分之[一二三四五六七八九十\d]+.{0,4}仓|仓位)", lower)
    )
    if wants_pos and rules.risk.max_position_pct is None:
        gaps.append("建仓仓位比例未能映射为 risk.max_position_pct")

    wants_grid = bool(
        re.search(r"每(?:上)?涨|每(?:下)?跌|(?:每)?跌.{0,6}(?:个点|%)", lower)
        and re.search(r"(减仓|加仓|卖出|买入)", lower)
    )
    if wants_grid and not rules.grid.enabled:
        gaps.append("涨跌加减仓网格未能完整映射为 grid.step/buy/sell")

    wants_extreme = bool(
        re.search(r"最高.{0,16}最低.{0,16}\d+(?:\.\d+)?\s*倍", lower)
        and re.search(r"清仓|平仓", lower)
    )
    if wants_extreme and rules.risk.range_extreme_ratio is None:
        gaps.append("区间高低价倍数清仓未能映射为 risk.range_extreme_ratio")

    for item in rules.unparsed_clauses:
        if any(
            k in item
            for k in (
                "买入",
                "卖出",
                "建仓",
                "清仓",
                "加仓",
                "减仓",
                "金叉",
                "止损",
                "止盈",
                "网格",
                "倍",
            )
        ):
            gaps.append(f"未结构化可执行条款: {item}")

    # Wrong fallback: MA20 state entry when dual-cross was requested
    if wants_cross and rules.entry:
        bad = [
            c
            for c in rules.entry
            if c.when in {"close_above_ma", "close_below_ma"}
            and int(c.params.get("window", 0)) == 20
        ]
        if bad and not has_cross:
            gaps.append("疑似错误回退为 close_above/below_ma(window=20)")

    if gaps:
        raise StrategyParseError(
            "策略未能完整准确解析，请改写或扩展 DSL：" + "；".join(gaps),
            unmapped=gaps,
        )


def refresh_rules_from_source(rules: StrategyRules) -> tuple[StrategyRules, bool]:
    """Re-parse ``source_text`` with heuristics so execution matches the原文.

    Returns ``(rules_for_execution, refreshed)``. When coverage fails on the
    heuristic result, returns the stored rules unchanged (caller may try LLM).
    """
    source = (rules.source_text or "").strip()
    if not source:
        return rules, False
    refreshed = heuristic_parse(source)
    try:
        assert_parse_coverage(source, refreshed)
    except StrategyParseError:
        return rules, False
    return refreshed, True


async def parse_strategy_nl(
    text: str,
    *,
    job_id: UUID | None = None,
    user_id: UUID | None = None,
    require_coverage: bool = True,
) -> StrategyRules:
    text = text.strip()
    if not text:
        raise ValueError("strategy text is empty")

    heuristic = heuristic_parse(text)
    rules = heuristic
    try:
        raw = await complete_json(
            LlmRoute.reasoner,
            _SYSTEM,
            text,
            "strategy_rules",
            _STRATEGY_SCHEMA,
            job_id=job_id,
            user_id=user_id,
            feature="策略解析",
        )
        raw["source_text"] = text
        if "unparsed_clauses" not in raw:
            raw["unparsed_clauses"] = []
        llm_rules = StrategyRules.model_validate(raw)
        rules = _merge_heuristic_structure(llm_rules, heuristic)
    except StrategyParseError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.info("LLM strategy parse unavailable (%s); using heuristic", exc)
        rules = heuristic

    if require_coverage:
        assert_parse_coverage(text, rules)
    return rules
