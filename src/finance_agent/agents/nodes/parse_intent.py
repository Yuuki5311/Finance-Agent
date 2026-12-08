import logging
import re
from datetime import date
from uuid import UUID

from finance_agent.agents.state import SingleStockState
from finance_agent.llm.gateway import LlmRoute, complete_json
from finance_agent.strategies.universe import try_normalize_market_ticker

logger = logging.getLogger(__name__)

_CODE_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

INTENT_SCHEMA = {
    "type": "object",
    "properties": {
        "ticker": {
            "type": "string",
            "description": "A-share 6-digit code like 600000 (exchange suffix optional)",
        },
        "as_of": {"type": "string", "description": "YYYY-MM-DD analysis date, or empty"},
        "focus": {"type": "string"},
    },
    "required": ["ticker"],
}

_SYSTEM = (
    "You extract the stock analysis intent from a user query about a China A-share. "
    "Return the ticker as a bare 6-digit code (preferred) or NNNNNN.SH/SZ, an optional as_of date "
    "(YYYY-MM-DD, empty if unspecified) and a short focus phrase."
)


def normalize_intent_ticker(raw: str) -> str:
    """Accept bare ``003010`` or suffixed forms; infer exchange from the 6-digit code."""
    return try_normalize_market_ticker(raw)


def _regex_parse(query: str) -> dict:
    ticker = ""
    m = _CODE_RE.search(query)
    if m:
        ticker = normalize_intent_ticker(m.group(1))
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
        ticker = normalize_intent_ticker(str(raw.get("ticker", "")).strip())
        if ticker:
            intent = {
                "ticker": ticker,
                "as_of": str(raw.get("as_of") or ""),
                "focus": str(raw.get("focus") or ""),
            }
        else:
            logger.warning(
                "LLM returned unusable ticker %r; falling back to regex",
                raw.get("ticker"),
            )
    except Exception as exc:  # noqa: BLE001 - LLM unavailable/misconfigured -> deterministic parser
        logger.info("LLM intent parsing unavailable (%s); using regex parser", exc)

    if intent is None:
        intent = _regex_parse(parse_input)
    if not intent["ticker"]:
        raise ValueError(
            f"Could not identify an A-share ticker (e.g. 600000 or 003010) in query: {query!r}"
        )

    as_of = intent["as_of"] if _DATE_RE.fullmatch(intent["as_of"]) else ""
    as_of = as_of or state.get("as_of") or date.today().isoformat()
    intent["as_of"] = as_of
    return {"intent": intent, "ticker": intent["ticker"], "as_of": as_of}
