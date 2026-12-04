from typing import TypedDict


class SingleStockState(TypedDict, total=False):
    job_id: str
    user_id: str
    raw_query: str
    context_text: str
    attachments: list[dict]
    ticker: str
    as_of: str
    intent: dict
    tool_payloads: list[dict]
    report_markdown: str
    sources: list[dict]
    investment_memo: dict
    strategy_fit: dict | None
    error: str
