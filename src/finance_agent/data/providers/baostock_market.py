import asyncio
import re
import threading
from datetime import UTC, datetime

import baostock as bs

from finance_agent.data.types import Bar, BarsResult, DataMeta

# BaoStock adjustflag: 1=hfq, 2=qfq, 3=none
_ADJUST_FLAGS = {"hfq": "1", "qfq": "2", "none": "3"}
_BS_LOCK = threading.Lock()
_FIELDS = "date,open,high,low,close,volume,amount"
_CONNECT_QUERY_NAMES = ("query_sh_connect_stocks", "query_sz_connect_stocks")


def to_baostock_code(ticker: str) -> str:
    """Map ``600000.SH`` -> ``sh.600000``."""
    try:
        code, exchange = ticker.strip().upper().split(".")
    except ValueError as exc:
        raise ValueError(f"Invalid ticker (expected CODE.EXCHANGE): {ticker!r}") from exc
    if exchange not in {"SH", "SZ", "BJ"} or not code:
        raise ValueError(f"Unsupported ticker: {ticker!r}")
    return f"{exchange.lower()}.{code}"


def _to_float(value: str) -> float | None:
    return float(value) if value not in ("", None) else None


def _query_rows(result: object, label: str) -> list[list[str]]:
    if result.error_code != "0":
        raise RuntimeError(f"baostock {label} query failed: {result.error_msg}")
    rows: list[list[str]] = []
    while result.next():
        rows.append(result.get_row_data())
    return rows


def _fetch_a_share_universe_sync(exclude_st: bool) -> list[str]:
    with _BS_LOCK:
        login = bs.login()
        if login.error_code != "0":
            raise RuntimeError(f"baostock login failed: {login.error_msg}")
        try:
            rows = _query_rows(bs.query_stock_basic(), "A-share universe")
            return [
                code.split(".", 1)[1]
                for code, name, _ipo, _out, security_type, status in rows
                if security_type == "1"
                and status == "1"
                and code.startswith(("sh.", "sz.", "bj."))
                and (not exclude_st or "ST" not in name.upper())
            ]
        finally:
            bs.logout()


def _connect_code(row: list[str]) -> str | None:
    for value in row:
        match = re.fullmatch(r"(?:sh|sz)\.(\d{6})", value.strip().lower())
        if match is not None:
            return match.group(1)
    return None


def _fetch_connect_universe_sync(exclude_st: bool) -> list[str]:
    query_functions = [getattr(bs, name, None) for name in _CONNECT_QUERY_NAMES]
    if not all(callable(query) for query in query_functions):
        raise RuntimeError(
            "baostock connect universe APIs are unavailable in this baostock version"
        )

    with _BS_LOCK:
        login = bs.login()
        if login.error_code != "0":
            raise RuntimeError(f"baostock login failed: {login.error_msg}")
        try:
            codes: list[str] = []
            seen: set[str] = set()
            for query in query_functions:
                rows = _query_rows(query(), "connect universe")
                for row in rows:
                    code = _connect_code(row)
                    is_st = any("ST" in value.upper() for value in row)
                    if (
                        code is not None
                        and code not in seen
                        and (not exclude_st or not is_st)
                    ):
                        seen.add(code)
                        codes.append(code)
            return codes
        finally:
            bs.logout()


def _fetch_bars_sync(ticker: str, start: str, end: str, adjust: str) -> list[Bar]:
    if adjust not in _ADJUST_FLAGS:
        raise ValueError(f"Unsupported adjust: {adjust!r}")
    bs_code = to_baostock_code(ticker)
    # BaoStock login state is process-global: serialize login->query->logout so
    # concurrent to_thread calls cannot log each other out mid-query.
    with _BS_LOCK:
        return _fetch_bars_locked(bs_code, start, end, adjust)


def _fetch_bars_locked(bs_code: str, start: str, end: str, adjust: str) -> list[Bar]:
    login = bs.login()
    if login.error_code != "0":
        raise RuntimeError(f"baostock login failed: {login.error_msg}")
    try:
        rs = bs.query_history_k_data_plus(
            bs_code,
            _FIELDS,
            start_date=start,
            end_date=end,
            frequency="d",
            adjustflag=_ADJUST_FLAGS[adjust],
        )
        if rs.error_code != "0":
            raise RuntimeError(f"baostock query failed: {rs.error_msg}")
        bars: list[Bar] = []
        while rs.next():
            d, o, h, low, c, v, a = rs.get_row_data()
            o_f, h_f, l_f, c_f = _to_float(o), _to_float(h), _to_float(low), _to_float(c)
            if None in (o_f, h_f, l_f, c_f):
                continue  # suspended day / missing prices
            bars.append(
                Bar(
                    trade_date=d,
                    open=o_f,
                    high=h_f,
                    low=l_f,
                    close=c_f,
                    volume=_to_float(v) or 0.0,
                    amount=_to_float(a),
                )
            )
        return bars
    finally:
        bs.logout()


class BaoStockMarketProvider:
    async def get_bars(self, ticker: str, start: str, end: str, adjust: str = "qfq") -> BarsResult:
        bars = await asyncio.to_thread(_fetch_bars_sync, ticker, start, end, adjust)
        return BarsResult(
            ticker=ticker,
            bars=bars,
            meta=DataMeta(
                source="baostock",
                as_of=end,
                adjust=adjust,
                fetched_at=datetime.now(UTC).isoformat(),
                pit_approx=True,
                pit_compliant=False,
            ),
        )

    async def list_a_share_universe(self, *, exclude_st: bool = True) -> list[str]:
        return await asyncio.to_thread(_fetch_a_share_universe_sync, exclude_st)

    async def list_connect_universe(self, *, exclude_st: bool = True) -> list[str]:
        return await asyncio.to_thread(_fetch_connect_universe_sync, exclude_st)
