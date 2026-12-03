import json
import logging
import re
from datetime import date, timedelta
from uuid import UUID

from finance_agent.agents.state import SingleStockState
from finance_agent.signals.models import SourceRef
from finance_agent.tools.market_tools import get_bars_tool, get_fundamentals_tool

logger = logging.getLogger(__name__)

LOOKBACK_DAYS = 30
_CITE_RE = re.compile(r"\[(\d+)\]")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_TICKER_RE = re.compile(r"\d{6}\.(?:SH|SZ)")
_DECIMAL_RE = re.compile(r"\d+\.\d+")


def assert_no_unsourced_numbers(report: str, sources: list[dict]) -> None:
    """Phase 1 check: every [n] must have a sources entry, and when sources exist,
    any line with a price-like decimal must carry a [n] citation."""
    known = {int(s["index"]) for s in sources}
    for n in (int(m) for m in _CITE_RE.findall(report)):
        if n not in known:
            raise ValueError(f"Report cites [{n}] but no matching source exists")
    if not sources:
        return
    for line in report.splitlines():
        stripped = _TICKER_RE.sub("", _DATE_RE.sub("", line))
        if _DECIMAL_RE.search(_CITE_RE.sub("", stripped)) and not _CITE_RE.search(line):
            raise ValueError(f"Unsourced number in report line: {line!r}")


def _fmt(value: object) -> str:
    if isinstance(value, float):
        return f"{value:,.4f}".rstrip("0").rstrip(".")
    return str(value)


def _source_ref(index: int, tool: str, args: dict, payload: dict) -> SourceRef:
    return SourceRef(
        index=index,
        tool=tool,
        args_preview=json.dumps(args, ensure_ascii=False, sort_keys=True)[:200],
        source=str(payload["meta"].get("source", "")),
        as_of=str(payload["meta"].get("as_of", "")),
        tool_call_id=payload["tool_call_id"],
    )


async def fetch_and_report(state: SingleStockState) -> dict:
    job_id = UUID(state["job_id"])
    ticker = state["ticker"]
    as_of = state["as_of"]
    start = (date.fromisoformat(as_of) - timedelta(days=LOOKBACK_DAYS)).isoformat()

    payloads: list[dict] = []
    sources: list[SourceRef] = []
    lines: list[str] = [f"# {ticker} analysis (as of {as_of})", ""]

    bars_args = {"ticker": ticker, "start": start, "end": as_of, "adjust": "qfq"}
    bars_payload = await get_bars_tool(job_id, ticker, start, as_of, "qfq")
    bars = bars_payload["data"]
    if not bars:
        raise ValueError(f"No price bars returned for {ticker} between {start} and {as_of}")
    payloads.append({"tool": "get_bars", "args": bars_args, **bars_payload})
    bars_idx = len(sources) + 1
    sources.append(_source_ref(bars_idx, "get_bars", bars_args, bars_payload))

    first, last = bars[0], bars[-1]
    ref = f"[{bars_idx}]"
    lines += [
        "## Price action",
        f"- Latest close ({last['trade_date']}): {_fmt(last['close'])} {ref}",
        f"- Window high ({first['trade_date']} to {last['trade_date']}): "
        + f"{_fmt(max(b['high'] for b in bars))} {ref}",
        f"- Window low: {_fmt(min(b['low'] for b in bars))} {ref}",
    ]
    if first["close"]:
        change = (last["close"] / first["close"] - 1) * 100
        lines.append(f"- Change in window (close to close): {change:.2f}% {ref}")
    lines.append(f"- Latest volume: {_fmt(last['volume'])} {ref}")
    lines.append("")

    fund_args = {"ticker": ticker, "as_of": as_of}
    try:
        fund_payload = await get_fundamentals_tool(job_id, ticker, as_of)
    except Exception as exc:  # noqa: BLE001 - fundamentals are optional; the failure is audit-logged by the tool
        logger.warning("Fundamentals unavailable for %s: %s", ticker, exc)
        fund_payload = None
    lines.append("## Fundamentals")
    if fund_payload and fund_payload["data"]:
        payloads.append({"tool": "get_fundamentals", "args": fund_args, **fund_payload})
        fidx = len(sources) + 1
        sources.append(_source_ref(fidx, "get_fundamentals", fund_args, fund_payload))
        for key, value in fund_payload["data"].items():
            if value is not None:
                lines.append(f"- {key}: {_fmt(value)} [{fidx}]")
    else:
        lines.append("- Fundamentals data unavailable.")
    lines.append("")

    lines.append(
        "_All figures are taken directly from the cited tool results; "
        "bracketed numbers refer to the sources list._"
    )
    report = "\n".join(lines)
    source_dicts = [s.model_dump() for s in sources]
    assert_no_unsourced_numbers(report, source_dicts)
    return {"tool_payloads": payloads, "report_markdown": report, "sources": source_dicts}
