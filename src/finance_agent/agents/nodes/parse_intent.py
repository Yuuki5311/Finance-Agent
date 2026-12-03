import logging
import re
from datetime import date
from uuid import UUID

from finance_agent.agents.state import SingleStockState
from finance_agent.llm.gateway import LlmRoute, complete_json

logger = logging.getLogger(__name__)

TICKER_RE = re.compile(r"[0-9]{6}\.(?:SH|SZ)", re.IGNORECASE)
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

INTENT_SCHEMA = {
    "type": "object",
    "properties": {
        "ticker": {"type": "string", "description": "A-share ticker like 600000.SH"},
        "as_of": {"type": "string", "description": "YYYY-MM-DD analysis date, or empty"},
        "focus": {"type": "string"},
    },
    "required": ["ticker"],
}

_SYSTEM = (
    "You extract the stock analysis intent from a user query about a China A-share. "
    "Return the ticker in the form NNNNNN.SH or NNNNNN.SZ, an optional as_of date "
    "(YYYY-MM-DD, empty if unspecified) and a short focus phrase."
)


def _regex_parse(query: str) -> dict:
    m = TICKER_RE.search(query)
    d = _DATE_RE.search(query)
    return {
        "ticker": m.group(0).upper() if m else "",
        "as_of": d.group(0) if d else "",
        "focus": "",
    }


async def parse_intent(state: SingleStockState) -> dict:
    query = state.get("raw_query", "")
    intent: dict | None = None
    try:
        raw = await complete_json(
            LlmRoute.lite,
            _SYSTEM,
            query,
            "stock_intent",
            INTENT_SCHEMA,
            job_id=UUID(state["job_id"]) if state.get("job_id") else None,
        )
        ticker = str(raw.get("ticker", "")).strip().upper()
        if TICKER_RE.fullmatch(ticker):
            intent = {
                "ticker": ticker,
                "as_of": str(raw.get("as_of") or ""),
                "focus": str(raw.get("focus") or ""),
            }
        else:
            logger.warning("LLM returned unusable ticker %r; falling back to regex", ticker)
    except Exception as exc:  # noqa: BLE001 - LLM unavailable/misconfigured -> deterministic parser
        logger.info("LLM intent parsing unavailable (%s); using regex parser", exc)

    if intent is None:
        intent = _regex_parse(query)
    if not intent["ticker"]:
        raise ValueError(f"Could not identify an A-share ticker (e.g. 600000.SH) in query: {query!r}")

    as_of = intent["as_of"] if _DATE_RE.fullmatch(intent["as_of"]) else ""
    as_of = as_of or state.get("as_of") or date.today().isoformat()
    intent["as_of"] = as_of
    return {"intent": intent, "ticker": intent["ticker"], "as_of": as_of}
