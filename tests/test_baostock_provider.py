import time

import pytest

from finance_agent.data.providers import baostock_market as bm
from finance_agent.data.providers.baostock_market import (
    BaoStockMarketProvider,
    to_baostock_code,
)


def test_ticker_mapping():
    assert to_baostock_code("600000.SH") == "sh.600000"
    assert to_baostock_code("000001.sz") == "sz.000001"
    with pytest.raises(ValueError):
        to_baostock_code("600000")


class _Result:
    def __init__(self, rows, error_code="0", error_msg=""):
        self._rows = list(rows)
        self._i = -1
        self.error_code = error_code
        self.error_msg = error_msg

    def next(self):
        self._i += 1
        return self._i < len(self._rows)

    def get_row_data(self):
        return self._rows[self._i]


async def test_get_bars_maps_and_runs_in_thread(monkeypatch):
    calls = {}

    def fake_query(code, fields, **kw):
        calls["code"] = code
        calls["fields"] = fields
        calls["kw"] = kw
        return _Result(
            [
                ["2024-01-02", "10.0", "10.5", "9.8", "10.2", "1000", "10200", "1.25"],
                ["2024-01-03", "", "", "", "", "0", "", ""],  # suspended
            ]
        )

    monkeypatch.setattr(bm.bs, "login", lambda: _Result([]))
    monkeypatch.setattr(bm.bs, "logout", lambda: calls.setdefault("logout", True))
    monkeypatch.setattr(bm.bs, "query_history_k_data_plus", fake_query)

    res = await BaoStockMarketProvider().get_bars("600000.SH", "2024-01-01", "2024-01-05")
    assert calls["code"] == "sh.600000"
    assert "turn" in calls["fields"]
    assert "volume" in calls["fields"]
    assert calls["kw"]["adjustflag"] == "2"
    assert calls["logout"] is True
    assert len(res.bars) == 1 and res.bars[0].close == 10.2
    assert res.bars[0].volume == 1000.0
    assert res.bars[0].turnover_rate == 1.25
    assert res.meta.source == "baostock"
    assert res.meta.pit_approx is True and res.meta.pit_compliant is False


async def test_login_failure(monkeypatch):
    monkeypatch.setattr(bm.bs, "login", lambda: _Result([], "1", "boom"))
    with pytest.raises(RuntimeError):
        await BaoStockMarketProvider().get_bars("600000.SH", "2024-01-01", "2024-01-05")


async def test_concurrent_fetches_are_serialized(monkeypatch):
    """login->query->logout must not interleave across threads (global session)."""
    import asyncio

    events: list[str] = []

    def fake_query(code, fields, **kw):
        events.append("query")
        time.sleep(0.05)  # give another thread a chance to interleave if unlocked
        return _Result([["2024-01-02", "10.0", "10.5", "9.8", "10.2", "1000", "10200"]])

    monkeypatch.setattr(bm.bs, "login", lambda: events.append("login") or _Result([]))
    monkeypatch.setattr(bm.bs, "logout", lambda: events.append("logout"))
    monkeypatch.setattr(bm.bs, "query_history_k_data_plus", fake_query)

    p = BaoStockMarketProvider()
    await asyncio.gather(
        p.get_bars("600000.SH", "2024-01-01", "2024-01-05"),
        p.get_bars("000001.SZ", "2024-01-01", "2024-01-05"),
    )
    assert events == ["login", "query", "logout", "login", "query", "logout"]


@pytest.mark.integration
async def test_live_baostock():
    res = await BaoStockMarketProvider().get_bars("600000.SH", "2024-01-02", "2024-01-10")
    assert res.bars
