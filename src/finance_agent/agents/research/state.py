from typing import TypedDict


class ResearchState(TypedDict, total=False):
    job_id: str
    user_id: str
    ticker: str
    as_of: str
    context_text: str
    attachments: list[dict]
    # Evidence gather
    tool_payloads: list[dict]
    sources: list[dict]
    evidence: dict
    factual_markdown: str
    fund_risk: dict
    scorecard: dict
    # Multi-view
    view_reports: dict
    # Debate
    investment_debate_state: dict
    investment_plan: dict
    # Signal + risk
    signal: dict
    risk_debate_state: dict
    risk_gate: dict
    # Final
    investment_memo: dict
    report_markdown: str
    error: str
