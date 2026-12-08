import asyncio
import math
from datetime import UTC, date, datetime
from typing import Any

from finance_agent.data.providers.akshare_common import to_bare_code
from finance_agent.data.types import DataMeta, FundamentalsResult

_DATE_COLUMNS = ("日期", "报告期", "date")


def _clean(value: Any) -> float | str | None:
    if value is None:
        return None
    if isinstance(value, str):
        v = value.strip()
        if v in ("", "--", "nan", "None"):
            return None
        try:
            return float(v)
        except ValueError:
            return v
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    return None if math.isnan(f) else f


def disclosure_deadline(report_date: str) -> str:
    """Statutory last day to publish the report for period ``report_date`` (A-share rules).

    Q1 (03-31) -> 04-30, H1 (06-30) -> 08-31, Q3 (09-30) -> 10-31, annual (12-31) -> next 04-30.
    Companies often publish earlier; using the deadline is the conservative choice, so a
    report is never used before it could have been public.
    """
    y, m, d = (int(part) for part in report_date.split("-"))
    period_end = date(y, m, d)
    candidates = [date(y, 4, 30), date(y, 8, 31), date(y, 10, 31), date(y + 1, 4, 30)]
    return next(c for c in candidates if c > period_end).isoformat()


def _normalize_date(value: Any) -> str:
    s = str(value).strip()[:10]
    if len(s) == 8 and s.isdigit():
        s = f"{s[:4]}-{s[4:6]}-{s[6:]}"
    return s


class AkShareFundamentalProvider:
    """Fundamentals via AKShare (Sina financial analysis indicators).

    Point-in-time is approximate: a report period is usable for ``as_of`` only once its
    statutory disclosure deadline has passed (see ``disclosure_deadline``). The values
    are the provider's current figures, which may include later restatements.
    """

    def _fetch(self, code: str, as_of: str) -> Any:
        import akshare as ak

        start_year = str(max(int(as_of[:4]) - 2, 1990))
        return ak.stock_financial_analysis_indicator(symbol=code, start_year=start_year)

    async def get_fundamentals(self, ticker: str, as_of: str) -> FundamentalsResult:
        code = to_bare_code(ticker)
        df = await asyncio.to_thread(self._fetch, code, as_of)
        fields: dict[str, float | str | None] = {}
        if df is not None and len(df) > 0:
            date_col = next((c for c in _DATE_COLUMNS if c in df.columns), None)
            records = df.to_dict("records")
            if date_col is not None:
                dated = [(_normalize_date(r[date_col]), r) for r in records]
                eligible = [(d, r) for d, r in dated if disclosure_deadline(d) <= as_of]
                if eligible:
                    report_date, row = max(eligible, key=lambda x: x[0])
                    fields["report_date"] = report_date
                    fields["disclosure_deadline"] = disclosure_deadline(report_date)
                    for k, v in row.items():
                        if k != date_col:
                            fields[str(k)] = _clean(v)
        return FundamentalsResult(
            ticker=ticker,
            fields=fields,
            meta=DataMeta(
                source="akshare",
                as_of=as_of,
                adjust="none",
                fetched_at=datetime.now(UTC).isoformat(),
                pit_compliant=False,
                pit_approx=True,
            ),
        )
