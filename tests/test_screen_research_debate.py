"""Strategy screen optional research debate Top-N."""

from finance_agent.agents.strategy_screen import _match_quality, _report_markdown
from finance_agent.api.schemas import StrategyScreenJobRequest


def test_screen_request_debate_defaults():
    body = StrategyScreenJobRequest(
        strategy_version_ids=["11111111-1111-1111-1111-111111111111"],
        start="2024-01-01",
        end="2024-01-31",
    )
    assert body.enable_research_debate is False
    assert body.debate_top_n == 5


def test_match_quality_prefers_more_and_later_hits():
    a = {"ticker": "A", "hit_dates": ["2024-01-01", "2024-01-02"]}
    b = {"ticker": "B", "hit_dates": ["2024-01-10"]}
    c = {"ticker": "C", "hit_dates": ["2024-01-02", "2024-01-03"]}
    ranked = sorted([a, b, c], key=_match_quality, reverse=True)
    assert ranked[0]["ticker"] == "C"
    assert ranked[1]["ticker"] == "A"


def test_report_includes_research_summaries():
    md = _report_markdown(
        {
            "universe": "connect_sample",
            "scanned": 2,
            "matches": [
                {
                    "ticker": "600000.SH",
                    "hit_dates": ["2024-01-10"],
                    "research": {
                        "signal": {"value": 0.2},
                        "risk_gate": {"allowed": True, "blocked_reasons": []},
                    },
                }
            ],
            "errors": [],
            "research_ran": True,
            "debate_top_n": 5,
        }
    )
    assert "研究辩论：已对 Top-5" in md
    assert "Signal=0.2" in md
    assert "放行" in md
