from finance_agent.config import Settings
from finance_agent.data.cache import (
    BarsCache,
    NullBarsCache,
    RedisBarsCache,
    bars_cache_key,
)
from finance_agent.data.protocols import (
    AnnouncementProvider,
    FundamentalProvider,
    MarketDataProvider,
)
from finance_agent.data.types import BarsResult, FundamentalsResult


class DataService:
    def __init__(
        self,
        market: MarketDataProvider,
        fundamentals: FundamentalProvider | None,
        announcements: AnnouncementProvider | None,
        market_provider_name: str,
        cache: BarsCache | None = None,
    ) -> None:
        self._market = market
        self._fundamentals = fundamentals
        self._announcements = announcements
        self._cache: BarsCache = cache or NullBarsCache()
        self.market_provider_name = market_provider_name

    async def get_bars(
        self, ticker: str, start: str, end: str, adjust: str = "qfq"
    ) -> BarsResult:
        key = bars_cache_key(ticker, start, end, adjust)
        cached = await self._cache.get(key)
        if cached is not None:
            return cached
        result = await self._market.get_bars(ticker, start, end, adjust)
        await self._cache.set(key, result)
        return result

    async def list_a_share_universe(self, *, exclude_st: bool = True) -> list[str]:
        return await self._market.list_a_share_universe(exclude_st=exclude_st)

    async def list_connect_universe(self, *, exclude_st: bool = True) -> list[str]:
        return await self._market.list_connect_universe(exclude_st=exclude_st)

    async def get_fundamentals(self, ticker: str, as_of: str) -> FundamentalsResult:
        if self._fundamentals is None:
            raise RuntimeError("Fundamentals provider is not configured")
        return await self._fundamentals.get_fundamentals(ticker, as_of)


def _build_fundamentals(name: str) -> FundamentalProvider | None:
    if name == "akshare":
        from finance_agent.data.providers.akshare_fundamentals import (
            AkShareFundamentalProvider,
        )

        return AkShareFundamentalProvider()
    if name in ("", "none", "fake"):
        return None
    raise ValueError(
        f"Unknown data_provider_fundamentals: {name!r} (expected 'akshare' or 'none')"
    )


def _build_announcements(name: str) -> AnnouncementProvider | None:
    if name == "akshare":
        from finance_agent.data.providers.akshare_announcements import (
            AkShareAnnouncementProvider,
        )

        return AkShareAnnouncementProvider()
    if name in ("", "none", "fake"):
        return None
    raise ValueError(
        f"Unknown data_provider_announcements: {name!r} (expected 'akshare' or 'none')"
    )


def build_data_service(settings: Settings) -> DataService:
    name = settings.data_provider_market
    cache: BarsCache
    if name == "baostock":
        from finance_agent.data.providers.baostock_market import BaoStockMarketProvider

        market: MarketDataProvider = BaoStockMarketProvider()
        cache = RedisBarsCache(settings.redis_url)
    elif name == "fake":
        from finance_agent.data.providers.fake import FakeMarketDataProvider

        market = FakeMarketDataProvider()
        cache = NullBarsCache()
    else:
        raise ValueError(
            f"Unknown data_provider_market: {name!r} (expected 'baostock' or 'fake')"
        )
    fundamentals = _build_fundamentals(settings.data_provider_fundamentals)
    announcements = _build_announcements(settings.data_provider_announcements)
    return DataService(
        market=market,
        fundamentals=fundamentals,
        announcements=announcements,
        market_provider_name=name,
        cache=cache,
    )
