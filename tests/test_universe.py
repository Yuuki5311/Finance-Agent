import pandas as pd
import pytest

from finance_agent.data.providers import baostock_market as bm
from finance_agent.data.providers.fake import FakeMarketDataProvider
from finance_agent.data.service import DataService
from finance_agent.strategies.universe import (
    CONNECT_SAMPLE_NOTE,
    normalize_market_ticker,
    normalize_tickers,
    sample_connect_universe,
    to_market_ticker,
)


class _Result:
    def __init__(self, rows, error_code="0", error_msg=""):
        self._rows = list(rows)
        self._index = -1
        self.error_code = error_code
        self.error_msg = error_msg

    def next(self):
        self._index += 1
        return self._index < len(self._rows)

    def get_row_data(self):
        return self._rows[self._index]


def test_normalize_tickers_extracts_bare_codes_and_deduplicates():
    assert normalize_tickers(
        [" sh.600000 ", "600000.SH", "000001", "bad", "SZ.000001", "300750.SZ"]
    ) == ["600000", "000001", "300750"]


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("600000", "600000.SH"),
        ("900901", "900901.SH"),
        ("000001", "000001.SZ"),
        ("200002", "200002.SZ"),
        ("300750", "300750.SZ"),
        ("430047", "430047.BJ"),
        ("830799", "830799.BJ"),
    ],
)
def test_to_market_ticker_maps_a_share_prefixes(code, expected):
    assert to_market_ticker(code) == expected


def test_normalize_market_ticker_accepts_bare_and_suffixed():
    assert normalize_market_ticker("600000") == "600000.SH"
    assert normalize_market_ticker("003010") == "003010.SZ"
    assert normalize_market_ticker("002351.SH") == "002351.SZ"
    with pytest.raises(ValueError, match="无法识别"):
        normalize_market_ticker("bad")


def test_connect_sample_note_and_size():
    pool = [f"{i:06d}" for i in range(200)]
    sampled = sample_connect_universe(pool, 100)

    assert len(sampled) == 100
    assert len(set(sampled)) == 100
    assert set(sampled) <= set(pool)
    note = CONNECT_SAMPLE_NOTE.format(n=100)
    assert "随机抽取" in note and "沪股通" in note


def test_connect_sample_uses_all_available_tickers_when_pool_is_small():
    assert set(sample_connect_universe(["000001", "600000"], 100)) == {
        "000001",
        "600000",
    }


async def test_fake_provider_and_data_service_list_universes():
    provider = FakeMarketDataProvider()
    service = DataService(provider, None, None, "fake")

    connect = await service.list_connect_universe()
    all_a = await service.list_a_share_universe()

    assert len(connect) >= 100
    assert len(all_a) >= 120
    assert len(connect) == len(set(connect))
    assert set(connect) <= set(all_a)
    assert all(len(code) == 6 and code.isdigit() for code in all_a)


async def test_baostock_a_share_universe_filters_non_stock_inactive_and_st(monkeypatch):
    rows = [
        ["sh.600000", "浦发银行", "1999-11-10", "", "1", "1"],
        ["sz.000001", "平安银行", "1991-04-03", "", "1", "1"],
        ["sh.600001", "*ST示例", "1999-01-01", "", "1", "1"],
        ["sh.510300", "沪深300ETF", "2012-05-28", "", "2", "1"],
        ["sz.000002", "退市示例", "1991-01-29", "2024-01-01", "1", "0"],
    ]
    calls = {}
    monkeypatch.setattr(bm.bs, "login", lambda: _Result([]))
    monkeypatch.setattr(bm.bs, "logout", lambda: calls.setdefault("logout", True))
    monkeypatch.setattr(bm.bs, "query_stock_basic", lambda: _Result(rows))

    result = await bm.BaoStockMarketProvider().list_a_share_universe()

    assert result == ["600000", "000001"]
    assert calls["logout"] is True


async def test_baostock_connect_universe_falls_back_to_akshare(monkeypatch):
    calls = {}

    def stock_hsgt_stock_statistics_em(**kwargs):
        calls.update(kwargs)
        return pd.DataFrame(
            {
                "股票代码": ["600000", "000001", "600001", "000001"],
                "股票简称": ["浦发银行", "平安银行", "*ST示例", "平安银行"],
            }
        )

    monkeypatch.setattr(
        bm.ak, "stock_hsgt_stock_statistics_em", stock_hsgt_stock_statistics_em
    )

    result = await bm.BaoStockMarketProvider().list_connect_universe()

    assert result == ["600000", "000001"]
    assert calls["symbol"] == "北向持股"


async def test_baostock_connect_universe_uses_static_fallback_when_akshare_fails(
    monkeypatch,
):
    def unavailable(**_kwargs):
        raise RuntimeError("AkShare endpoint unavailable")

    monkeypatch.setattr(bm.ak, "stock_hsgt_stock_statistics_em", unavailable)

    result = await bm.BaoStockMarketProvider().list_connect_universe()

    assert len(result) >= 150
    assert len(result) == len(set(result))
    assert any(code.startswith("6") for code in result)
    assert any(code.startswith(("0", "3")) for code in result)
    assert all(len(code) == 6 and code.isdigit() for code in result)
