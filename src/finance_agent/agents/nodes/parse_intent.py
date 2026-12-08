import logging
import re
from datetime import date
from uuid import UUID

from finance_agent.agents.state import SingleStockState
from finance_agent.llm.gateway import LlmRoute, complete_json
from finance_agent.strategies.universe import (
    resolve_market_ticker_from_query,
    try_normalize_market_ticker,
)

logger = logging.getLogger(__name__)

_CODE_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

INTENT_SCHEMA = {
    "type": "object",
    "properties": {
        "ticker": {
            "type": "string",
            "description": (
                "A-share 6-digit code like 600000 (preferred), or the exact security "
                "short name if the code is unknown"
            ),
        },
        "as_of": {"type": "string", "description": "YYYY-MM-DD analysis date, or empty"},
        "focus": {"type": "string"},
    },
    "required": ["ticker"],
}

_SYSTEM = (
    "You extract the stock analysis intent from a user query about a China A-share. "
    "Prefer returning the ticker as a bare 6-digit code (or NNNNNN.SH/SZ). "
    "If only a Chinese security name is present, return that exact short name as ticker. "
    "Also return an optional as_of date (YYYY-MM-DD, empty if unspecified) and a short focus phrase."
)


def normalize_intent_ticker(raw: str) -> str:
    """Accept bare ``003010`` or suffixed forms; infer exchange from the 6-digit code."""
    return try_normalize_market_ticker(raw)


def _regex_parse(query: str) -> dict:
    ticker = ""
    m = _CODE_RE.search(query)
    if m:
        ticker = normalize_intent_ticker(m.group(1))
    if not ticker:
        ticker = resolve_market_ticker_from_query(query)
    d = _DATE_RE.search(query)
    return {
        "ticker": ticker,
        "as_of": d.group(0) if d else "",
        "focus": "",
    }


async def parse_intent(state: SingleStockState) -> dict:
    query = state.get("raw_query", "")
    context = (state.get("context_text") or "").strip()
    parse_input = query if not context else f"{query}\n\n补充信息:\n{context}"
    intent: dict | None = None
    try:
        raw = await complete_json(
            LlmRoute.lite,
            _SYSTEM,
            parse_input,
            "stock_intent",
            INTENT_SCHEMA,
            job_id=UUID(state["job_id"]) if state.get("job_id") else None,
            feature="单标分析",
        )
        raw_ticker = str(raw.get("ticker", "")).strip()
        # Accept bare/suffixed codes, or a Chinese short name from the LLM.
        ticker = normalize_intent_ticker(raw_ticker) or resolve_market_ticker_from_query(
            raw_ticker or parse_input
        )
        if ticker:
            intent = {
                "ticker": ticker,
                "as_of": str(raw.get("as_of") or ""),
                "focus": str(raw.get("focus") or ""),
            }
        else:
            logger.warning(
                "LLM returned unusable ticker %r; falling back to regex/name catalog",
                raw.get("ticker"),
            )
    except Exception as exc:  # noqa: BLE001 - LLM unavailable/misconfigured -> deterministic parser
        logger.info("LLM intent parsing unavailable (%s); using regex/name parser", exc)

    if intent is None:
        intent = _regex_parse(parse_input)
    if not intent["ticker"]:
        # Last resort: name catalog against the full user query (no LLM).
        intent["ticker"] = resolve_market_ticker_from_query(parse_input)
    if not intent["ticker"]:
        raise ValueError(
            "无法识别 A 股代码或名称。请使用 6 位代码（如 600381）或准确证券简称"
            f"（如 青海春天）。原始问题: {query!r}"
        )

    as_of = intent["as_of"] if _DATE_RE.fullmatch(intent["as_of"]) else ""
    as_of = as_of or state.get("as_of") or date.today().isoformat()
    intent["as_of"] = as_of
    return {"intent": intent, "ticker": intent["ticker"], "as_of": as_of}
