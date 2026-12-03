import pytest

from finance_agent.data.protocols import (
    AnnouncementProvider,
    FundamentalProvider,
    MarketDataProvider,
)
from finance_agent.data.providers.fake import FakeMarketDataProvider
from finance_agent.data.types import (
    AnnouncementItem,
    AnnouncementsResult,
    Bar,
    BarsResult,
    DataMeta,
    FundamentalsResult,
)


@pytest.mark.asyncio
async def test_fake_market_data_provider_returns_fake_source():
    provider = FakeMarketDataProvider()
    result = await provider.get_bars("600000.SH", start="2024-01-01", end="2024-01-31")

    assert isinstance(result, BarsResult)
    assert result.ticker == "600000.SH"
    assert result.meta.source == "fake"
    assert result.meta.adjust == "qfq"
    assert len(result.bars) == 2
    assert all(isinstance(bar, Bar) for bar in result.bars)


def test_provider_protocols_and_result_types_are_defined():
    assert MarketDataProvider is not None
    assert FundamentalProvider is not None
    assert AnnouncementProvider is not None
    assert FundamentalsResult is not None
    assert AnnouncementItem is not None
    assert AnnouncementsResult is not None


def test_data_meta_defaults():
    meta = DataMeta(
        source="fake",
        as_of="2024-01-31",
        adjust="qfq",
        fetched_at="2024-01-31T00:00:00+00:00",
    )
    assert meta.pit_compliant is False
    assert meta.pit_approx is True
