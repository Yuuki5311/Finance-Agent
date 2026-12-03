from typing import TypedDict


class SingleStockState(TypedDict, total=False):
    job_id: str
    user_id: str
    raw_query: str
    ticker: str
    as_of: str
    intent: dict
    tool_payloads: list[dict]
    report_markdown: str
    sources: list[dict]
    strategy_fit: dict | None
    error: str
