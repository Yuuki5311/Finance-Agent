import asyncio
import logging
import re
import threading
from datetime import UTC, datetime, timedelta
from importlib.resources import files

import akshare as ak
import baostock as bs

from finance_agent.data.types import Bar, BarsResult, DataMeta

# BaoStock adjustflag: 1=hfq, 2=qfq, 3=none
_ADJUST_FLAGS = {"hfq": "1", "qfq": "2", "none": "3"}
_BS_LOCK = threading.Lock()
# `turn` = 换手率（百分比数值，如 2.5 表示 2.5%）
_FIELDS = "date,open,high,low,close,volume,amount,turn"
_LOGGER = logging.getLogger(__name__)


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


def _load_static_connect_universe() -> list[str]:
    snapshot = (
        files("finance_agent.data")
        .joinpath("static")
        .joinpath("connect_universe.txt")
        .read_text(encoding="utf-8")
    )
    codes = [
        line.strip()
        for line in snapshot.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    unique_codes = list(dict.fromkeys(codes))
    if len(unique_codes) < 150 or any(
        re.fullmatch(r"\d{6}", code) is None for code in unique_codes
    ):
        raise RuntimeError("Built-in Connect universe snapshot is invalid")
    return unique_codes


def _fetch_connect_universe_from_akshare_sync(exclude_st: bool) -> list[str]:
    # BaoStock 0.8.x does not expose Connect constituent APIs. AkShare is
    # already a production dependency and its northbound holdings endpoint
    # supplies the union of Shanghai and Shenzhen Connect stocks.
    end = datetime.now(UTC)
    frame = ak.stock_hsgt_stock_statistics_em(
        symbol="北向持股",
        start_date=(end - timedelta(days=7)).strftime("%Y%m%d"),
        end_date=end.strftime("%Y%m%d"),
    )
    code_column = "股票代码" if "股票代码" in frame.columns else "代码"
    name_column = "股票简称" if "股票简称" in frame.columns else "名称"
    codes: list[str] = []
    seen: set[str] = set()
    for raw_code, raw_name in zip(frame[code_column], frame[name_column], strict=True):
        code = str(raw_code).strip().zfill(6)
        name = str(raw_name).upper()
        if (
            re.fullmatch(r"\d{6}", code)
            and code[0] in "023689"
            and code not in seen
            and (not exclude_st or "ST" not in name)
        ):
            seen.add(code)
            codes.append(code)
    if not codes:
        raise RuntimeError("AkShare Connect universe query returned no stocks")
    return codes


def _fetch_connect_universe_sync(exclude_st: bool) -> list[str]:
    try:
        return _fetch_connect_universe_from_akshare_sync(exclude_st)
    except Exception:
        _LOGGER.warning(
            "Live AkShare Connect universe unavailable; using built-in snapshot",
            exc_info=True,
        )
        return _load_static_connect_universe()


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
            row = rs.get_row_data()
            # Compatible with older mocks that omit `turn`.
            if len(row) >= 8:
                d, o, h, low, c, v, a, turn = row[:8]
            else:
                d, o, h, low, c, v, a = row[:7]
                turn = ""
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
                    turnover_rate=_to_float(turn),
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
