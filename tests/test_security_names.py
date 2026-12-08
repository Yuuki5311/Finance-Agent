import pytest

from finance_agent.data.security_names import (
    NameCatalog,
    build_catalog,
    resolve_code_from_query,
    resolve_name_to_code,
    set_name_catalog_for_tests,
)
from finance_agent.strategies.universe import (
    normalize_market_ticker,
    normalize_tickers,
    resolve_market_ticker_from_query,
)


@pytest.fixture(autouse=True)
def catalog():
    cat = build_catalog(
        [
            ("600381", "青海春天"),
            ("600000", "浦发银行"),
            ("000001", "平安银行"),
            ("000002", "万  科Ａ"),
            ("600519", "贵州茅台"),
        ]
    )
    set_name_catalog_for_tests(cat)
    yield cat
    set_name_catalog_for_tests(None)


def test_exact_name_and_spaced_name(catalog: NameCatalog):
    assert resolve_name_to_code("青海春天", catalog) == "600381"
    assert resolve_name_to_code("万科A", catalog) == "000002"
    assert resolve_name_to_code("不存在的票", catalog) == ""


def test_query_substring_unique():
    assert resolve_code_from_query("分析青海春天上涨逻辑") == "600381"
    assert resolve_market_ticker_from_query("分析青海春天上涨逻辑") == "600381.SH"


def test_normalize_tickers_accepts_names():
    assert normalize_tickers(["青海春天", "600000.SH", "bad"]) == ["600381", "600000"]
    assert normalize_market_ticker("青海春天") == "600381.SH"
    assert normalize_market_ticker("浦发银行") == "600000.SH"


def test_ambiguous_substring_raises():
    set_name_catalog_for_tests(
        build_catalog(
            [
                ("600381", "青海春天"),
                ("999999", "春天股份"),
            ]
        )
    )
    with pytest.raises(ValueError, match="不唯一"):
        resolve_code_from_query("对比青海春天和春天股份")
