"""Fundamental analysis engine: pros/cons/risks; same report => same lock."""

from finance_agent.agents.fundamental_risk import analyze_fundamentals
from finance_agent.agents.investment_scorecard import score_investment


def test_same_report_same_fingerprint():
    fields = {
        "report_date": "2024-12-31",
        "资产负债率(%)": 75.0,
        "流动比率": 0.8,
        "净资产收益率(%)": -2.0,
        "净利润增长率(%)": -55.0,
        "每股经营性现金流(元)": -1.2,
    }
    a = analyze_fundamentals(fields, industry="软件和信息技术服务业")
    b = analyze_fundamentals(fields, industry="软件和信息技术服务业")
    assert a["fingerprint"] == b["fingerprint"]
    assert a["high_risk_count"] == b["high_risk_count"]
    assert [f["code"] for f in a["high_risks"]] == [f["code"] for f in b["high_risks"]]
    assert a["has_high_risk"] is True
    assert a["quality"] == "stressed"


def test_balanced_report_has_strengths_and_quality():
    fields = {
        "report_date": "2024-12-31",
        "资产负债率(%)": 28.0,
        "流动比率": 2.5,
        "速动比率": 2.0,
        "净资产收益率(%)": 12.0,
        "销售净利率(%)": 8.0,
        "净利润增长率(%)": 25.0,
        "主营业务收入增长率(%)": 18.0,
        "每股经营性现金流(元)": 1.5,
        "摊薄每股收益(元)": 0.8,
    }
    out = analyze_fundamentals(fields, industry="互联网和相关服务")
    assert out["strengths"], "expected fundamental strengths"
    assert out["has_high_risk"] is False
    assert out["quality"] in {"strong", "balanced"}
    assert out["quality_label"] in {"基本面偏强", "基本面中性偏稳"}


def test_high_debt_non_financial():
    out = analyze_fundamentals(
        {"report_date": "2024-12-31", "资产负债率(%)": 72.0},
        industry="互联网和相关服务",
    )
    codes = {f["code"] for f in out["high_risks"]}
    assert "DEBT_HIGH" in codes


def test_bank_debt_not_generic_high():
    out = analyze_fundamentals(
        {"report_date": "2024-12-31", "资产负债率(%)": 92.1},
        industry="货币金融服务",
    )
    codes = {f["code"] for f in out["high_risks"]}
    assert "DEBT_HIGH" not in codes
    assert out["is_financial"] is True


def test_high_risk_blocks_suitable_in_scorecard():
    evidence = {
        "has_fundamentals": True,
        "industry_profile": {"行业": "软件"},
        "has_headlines": True,
        "has_announcements": True,
        "window_change_pct": 3.0,
        "fundamental_has_high_risk": True,
        "fundamental_high_risk_count": 2,
        "fundamental_high_risk_titles": ["资产负债率过高", "经营现金流为负"],
    }
    verdict = score_investment(evidence)
    assert verdict["suitability"] != "suitable"
    assert verdict["fundamental_has_high_risk"] is True
