"""Bars cache TTL: windows that reach today are short-lived; closed history keeps 24h."""

from datetime import date

from finance_agent.data import service as service_mod
from finance_agent.data.cache import BARS_LIVE_TTL_SECONDS, BARS_TTL_SECONDS, bars_ttl
from finance_agent.data.service import DataService
from finance_agent.data.types import BarsResult, DataMeta

TODAY = date(2031, 3, 7)


def test_bars_ttl_by_window_end():
    assert bars_ttl("2031-03-07", TODAY) == BARS_LIVE_TTL_SECONDS  # today: still trading/publishing
    assert bars_ttl("2031-03-10", TODAY) == BARS_LIVE_TTL_SECONDS  # future end: treat as live
    assert bars_ttl("2031-03-06", TODAY) == BARS_TTL_SECONDS  # closed history
    assert BARS_LIVE_TTL_SECONDS < BARS_TTL_SECONDS


class _RecordingCache:
    def __init__(self):
        self.ttls = []

    async def get(self, key):
        return None

    async def set(self, key, value, ttl=None):
        self.ttls.append(ttl)


class _Market:
    async def get_bars(self, ticker, start, end, adjust="qfq"):
        return BarsResult(
            ticker=ticker,
            bars=[],
            meta=DataMeta(source="fake", as_of=end, adjust=adjust, fetched_at="x"),
        )


async def test_service_caches_today_window_briefly(monkeypatch):
    monkeypatch.setattr(service_mod, "shanghai_today", lambda: TODAY)
    cache = _RecordingCache()
    ds = DataService(_Market(), None, None, "fake", cache=cache)
    await ds.get_bars("600000", "2031-01-01", "2031-03-07", "qfq")
    await ds.get_bars("600000", "2031-01-01", "2031-03-06", "qfq")
    assert cache.ttls == [BARS_LIVE_TTL_SECONDS, BARS_TTL_SECONDS]
