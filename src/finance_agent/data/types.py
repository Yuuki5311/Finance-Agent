from pydantic import BaseModel


class Bar(BaseModel):
    trade_date: str  # YYYY-MM-DD
    open: float
    high: float
    low: float
    close: float
    volume: float
    amount: float | None = None
    # BaoStock `turn`: percent units, e.g. 2.5 means 2.5% turnover that day.
    turnover_rate: float | None = None


class DataMeta(BaseModel):
    source: str
    as_of: str
    adjust: str  # qfq|hfq|none
    fetched_at: str  # ISO8601
    pit_compliant: bool = False
    pit_approx: bool = True
    degraded: bool = False
    note: str | None = None


class BarsResult(BaseModel):
    ticker: str
    bars: list[Bar]
    meta: DataMeta


class FundamentalsResult(BaseModel):
    ticker: str
    fields: dict[str, float | str | None]
    meta: DataMeta


class AnnouncementItem(BaseModel):
    title: str
    published_at: str | None
    url: str | None
    snippet: str | None = None


class AnnouncementsResult(BaseModel):
    ticker: str
    items: list[AnnouncementItem]
    meta: DataMeta
