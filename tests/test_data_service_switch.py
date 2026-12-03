import pytest

from finance_agent.config import get_settings
from finance_agent.data.service import build_data_service


@pytest.fixture(autouse=True)
def _clear_settings():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_build_data_service_uses_configured_market_provider(monkeypatch):
    monkeypatch.setenv("DATA_PROVIDER_MARKET", "fake")
    get_settings.cache_clear()
    ds = build_data_service(get_settings())
    assert ds.market_provider_name == "fake"


def test_build_data_service_baostock(monkeypatch):
    monkeypatch.setenv("DATA_PROVIDER_MARKET", "baostock")
    get_settings.cache_clear()
    ds = build_data_service(get_settings())
    assert ds.market_provider_name == "baostock"


async def test_fake_service_get_bars(monkeypatch):
    monkeypatch.setenv("DATA_PROVIDER_MARKET", "fake")
    get_settings.cache_clear()
    ds = build_data_service(get_settings())
    res = await ds.get_bars("600000.SH", "2024-01-01", "2024-01-31")
    assert res.meta.source == "fake"
    assert len(res.bars) == 2
