"""Deterministic investment scorecard: same evidence => same labels."""

from finance_agent.agents.investment_scorecard import (
    compute_completeness,
    enrich_evidence,
    score_investment,
)


def _base(**overrides):
    evidence = {
        "has_fundamentals": True,
        "industry_profile": {"行业": "银行"},
        "has_headlines": True,
        "has_announcements": True,
        "window_change_pct": 5.0,
        "user_context_present": False,
    }
    evidence.update(overrides)
    return evidence


def test_same_evidence_same_verdict():
    ev = _base()
    a = score_investment(ev)
    b = score_investment(ev)
    assert a["suitability"] == b["suitability"]
    assert a["horizon"] == b["horizon"]
    assert a["score"] == b["score"]
    assert a["drivers"] == b["drivers"]


def test_missing_industry_never_suitable():
    ev = _base(industry_profile={})
    verdict = score_investment(ev)
    assert verdict["suitability"] != "suitable"
    assert verdict["suitability"] == "cautious" or verdict["suitability"] == "unsuitable"


def test_high_volatility_not_long_term():
    ev = _base(window_change_pct=32.0)
    verdict = score_investment(ev)
    assert verdict["horizon"] != "long_term"
    assert verdict["horizon"] == "short_term"


def test_thin_completeness_caps_suitable():
    ev = _base(
        has_fundamentals=False,
        industry_profile={},
        has_headlines=False,
        has_announcements=False,
    )
    assert compute_completeness(ev) == "thin"
    verdict = score_investment(ev)
    assert verdict["data_completeness"] == "thin"
    assert verdict["suitability"] != "suitable"
    assert verdict["horizon"] != "long_term"


def test_enrich_extracts_half_year_metrics():
    ev = enrich_evidence(
        {
            "has_fundamentals": True,
            "industry_profile": {"行业": "银行"},
            "has_headlines": True,
            "has_announcements": False,
            "headline_items": [
                {
                    "kind": "related_industry",
                    "title": "所属行业「银行」近半年涨跌 +10%",
                    "half_year_pct": 10.5,
                    "half_year_rank": 2,
                    "half_year_universe": 90,
                }
            ],
        }
    )
    assert ev["industry_half_year_pct"] == 10.5
    assert ev["industry_half_year_rank"] == 2
    assert ev["industry_half_year_universe"] == 90
    assert ev["data_completeness"] == "full"


def test_bottom_tercile_industry_lowers_toward_cautious():
    strong = score_investment(
        _base(
            headline_items=[
                {
                    "kind": "related_industry",
                    "half_year_pct": 12.0,
                    "half_year_rank": 2,
                    "half_year_universe": 90,
                }
            ]
        )
    )
    weak = score_investment(
        _base(
            headline_items=[
                {
                    "kind": "related_industry",
                    "half_year_pct": -30.0,
                    "half_year_rank": 80,
                    "half_year_universe": 90,
                }
            ]
        )
    )
    assert weak["score"] < strong["score"]
