from typing import Protocol

from finance_agent.data.types import AnnouncementsResult, BarsResult, FundamentalsResult


class MarketDataProvider(Protocol):
    async def get_bars(self, ticker: str, start: str, end: str, adjust: str = "qfq") -> BarsResult: ...

    async def list_a_share_universe(self, *, exclude_st: bool = True) -> list[str]: ...

    async def list_connect_universe(self, *, exclude_st: bool = True) -> list[str]: ...


class FundamentalProvider(Protocol):
    async def get_fundamentals(self, ticker: str, as_of: str) -> FundamentalsResult: ...


class AnnouncementProvider(Protocol):
    async def search_announcements(self, ticker: str, limit: int = 10) -> AnnouncementsResult: ...
