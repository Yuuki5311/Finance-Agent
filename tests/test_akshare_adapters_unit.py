import akshare as ak
import pandas as pd
import pytest

from finance_agent.config import get_settings
from finance_agent.data.providers.akshare_announcements import (
    AkShareAnnouncementProvider,
)
from finance_agent.data.providers.akshare_common import to_bare_code
from finance_agent.data.providers.akshare_fundamentals import AkShareFundamentalProvider
from finance_agent.data.service import build_data_service


@pytest.mark.parametrize(
    "raw", ["600000.SH", "600000", "sh600000", "SH.600000", "600000.sh"]
)
def test_to_bare_code(raw):
    assert to_bare_code(raw) == "600000"


def test_to_bare_code_invalid():
    with pytest.raises(ValueError):
        to_bare_code("AAPL")


async def test_fundamentals_picks_latest_period_before_as_of(monkeypatch):
    calls = {}

    def fake(symbol, start_year="1900"):
        calls["symbol"] = symbol
        return pd.DataFrame(
            {
                "日期": ["2023-12-31", "2024-03-31", "2024-06-30"],
                "净资产收益率(%)": ["10.5", "2.1", "4.0"],
                "资产负债率(%)": [90.0, 91.0, None],
            }
        )

    monkeypatch.setattr(ak, "stock_financial_analysis_indicator", fake)
    res = await AkShareFundamentalProvider().get_fundamentals("600000.SH", "2024-05-01")
    assert calls["symbol"] == "600000"
    assert res.ticker == "600000.SH"
    assert res.meta.source == "akshare"
    assert res.meta.pit_approx is True
    assert res.fields["report_date"] == "2024-03-31"
    assert res.fields["净资产收益率(%)"] == 2.1
    assert res.fields["资产负债率(%)"] == 91.0


async def test_fundamentals_none_eligible_gives_empty_fields(monkeypatch):
    monkeypatch.setattr(
        ak,
        "stock_financial_analysis_indicator",
        lambda symbol, start_year="1900": pd.DataFrame({"日期": ["2025-03-31"], "x": [1.0]}),
    )
    res = await AkShareFundamentalProvider().get_fundamentals("000001.SZ", "2024-05-01")
    assert res.fields == {}
    assert res.meta.source == "akshare"


async def test_fundamentals_hard_failure_raises(monkeypatch):
    def boom(symbol, start_year="1900"):
        raise RuntimeError("network down")

    monkeypatch.setattr(ak, "stock_financial_analysis_indicator", boom)
    with pytest.raises(RuntimeError):
        await AkShareFundamentalProvider().get_fundamentals("600000.SH", "2024-05-01")


async def test_announcements_parsed_sorted_and_limited(monkeypatch):
    calls = {}

    def fake(symbol, indicator="全部", start_date=None, end_date=None):
        calls["symbol"] = symbol
        return pd.DataFrame(
            {
                "公告标题": ["old", "new", "mid"],
                "公告类型": ["A", "B", "C"],
                "公告日期": ["2024-01-01", "2024-03-01", "2024-02-01"],
                "网址": ["u1", "u2", "u3"],
            }
        )

    monkeypatch.setattr(ak, "stock_individual_notice_report", fake)
    res = await AkShareAnnouncementProvider().search_announcements("600000.SH", limit=2)
    assert calls["symbol"] == "600000"
    assert [i.title for i in res.items] == ["new", "mid"]
    assert res.items[0].url == "u2"
    assert res.meta.source == "akshare"
    assert res.meta.pit_approx is True
    assert res.meta.degraded is False


async def test_announcements_failure_degrades_without_raising(monkeypatch):
    def boom(**kwargs):
        raise ConnectionError("blocked")

    monkeypatch.setattr(ak, "stock_individual_notice_report", boom)
    res = await AkShareAnnouncementProvider().search_announcements("600000.SH")
    assert res.items == []
    assert res.meta.source == "akshare"
    assert res.meta.degraded is True
    assert "ConnectionError" in (res.meta.note or "")


def test_build_data_service_wires_akshare(monkeypatch):
    monkeypatch.setenv("DATA_PROVIDER_MARKET", "fake")
    get_settings.cache_clear()
    try:
        ds = build_data_service(get_settings())
        assert isinstance(ds._fundamentals, AkShareFundamentalProvider)
        assert isinstance(ds._announcements, AkShareAnnouncementProvider)
    finally:
        get_settings.cache_clear()


def test_disclosure_deadline_follows_statutory_calendar():
    from finance_agent.data.providers.akshare_fundamentals import disclosure_deadline

    assert disclosure_deadline("2024-03-31") == "2024-04-30"
    assert disclosure_deadline("2024-06-30") == "2024-08-31"
    assert disclosure_deadline("2024-09-30") == "2024-10-31"
    assert disclosure_deadline("2024-12-31") == "2025-04-30"


async def test_fundamentals_respects_disclosure_deadline(monkeypatch):
    frame = pd.DataFrame({"日期": ["2023-12-31", "2024-03-31"], "x": [1.0, 2.0]})
    monkeypatch.setattr(ak, "stock_financial_analysis_indicator", lambda symbol, start_year="1900": frame)
    # 2024-03-31 report is not yet due on 04-15 (deadline 04-30); 2023 annual is due 04-30 too
    res = await AkShareFundamentalProvider().get_fundamentals("600000.SH", "2024-04-15")
    assert res.fields == {}
    # on the deadline day the Q1 report may be used
    res = await AkShareFundamentalProvider().get_fundamentals("600000.SH", "2024-04-30")
    assert res.fields["report_date"] == "2024-03-31"
    assert res.fields["disclosure_deadline"] == "2024-04-30"
