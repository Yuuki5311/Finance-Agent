from datetime import UTC, datetime

from finance_agent.data.types import Bar, BarsResult, DataMeta

_FAKE_BARS = (
    Bar(
        trade_date="2024-01-02",
        open=10.0,
        high=10.5,
        low=9.8,
        close=10.2,
        volume=1_000_000.0,
        amount=10_200_000.0,
    ),
    Bar(
        trade_date="2024-01-03",
        open=10.2,
        high=10.8,
        low=10.1,
        close=10.6,
        volume=1_200_000.0,
        amount=12_720_000.0,
    ),
)


class FakeMarketDataProvider:
    async def get_bars(self, ticker: str, start: str, end: str, adjust: str = "qfq") -> BarsResult:
        return BarsResult(
            ticker=ticker,
            bars=list(_FAKE_BARS),
            meta=DataMeta(
                source="fake",
                as_of=end,
                adjust=adjust,
                fetched_at=datetime.now(UTC).isoformat(),
            ),
        )
