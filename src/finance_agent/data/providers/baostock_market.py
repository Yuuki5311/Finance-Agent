import asyncio
import threading
from datetime import UTC, datetime

import baostock as bs

from finance_agent.data.types import Bar, BarsResult, DataMeta

# BaoStock adjustflag: 1=hfq, 2=qfq, 3=none
_ADJUST_FLAGS = {"hfq": "1", "qfq": "2", "none": "3"}
_BS_LOCK = threading.Lock()
_FIELDS = "date,open,high,low,close,volume,amount"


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
