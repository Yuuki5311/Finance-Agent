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
from finance_agent.data.types import BarsResult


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
        self._fundamentals = fundamentals  # wired in Task 6
        self._announcements = announcements  # wired in Task 6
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
    return DataService(
        market=market,
        fundamentals=None,
        announcements=None,
        market_provider_name=name,
        cache=cache,
    )
