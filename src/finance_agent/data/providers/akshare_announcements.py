import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from finance_agent.data.providers.akshare_common import to_bare_code
from finance_agent.data.types import AnnouncementItem, AnnouncementsResult, DataMeta

logger = logging.getLogger(__name__)


def _str_or_none(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return None if s in ("", "nan", "NaT", "None") else s


class AkShareAnnouncementProvider:
    """Announcements via AKShare (Eastmoney). Soft-fails to empty items."""

    def __init__(self, lookback_days: int = 365) -> None:
        self._lookback_days = lookback_days

    def _fetch(self, code: str) -> Any:
        import akshare as ak

        end = datetime.now(UTC)
        start = end - timedelta(days=self._lookback_days)
        return ak.stock_individual_notice_report(
            symbol=code,
            indicator="全部",
            start_date=start.strftime("%Y%m%d"),
            end_date=end.strftime("%Y%m%d"),
        )

    async def search_announcements(self, ticker: str, limit: int = 10) -> AnnouncementsResult:
        now = datetime.now(UTC)
        meta = DataMeta(
            source="akshare",
            as_of=now.date().isoformat(),
            adjust="none",
            fetched_at=now.isoformat(),
            pit_compliant=False,
            pit_approx=True,
        )
        items: list[AnnouncementItem] = []
        try:
            code = to_bare_code(ticker)
            df = await asyncio.to_thread(self._fetch, code)
            if df is not None and len(df) > 0:
                if "公告日期" in df.columns:
                    df = df.sort_values("公告日期", ascending=False)
                for r in df.head(limit).to_dict("records"):
                    title = _str_or_none(r.get("公告标题"))
                    if not title:
                        continue
                    items.append(
                        AnnouncementItem(
                            title=title,
                            published_at=_str_or_none(r.get("公告日期")),
                            url=_str_or_none(r.get("网址")),
                            snippet=_str_or_none(r.get("公告类型")),
                        )
                    )
        except Exception as exc:  # noqa: BLE001 - soft failure: degrade, never raise
            logger.warning("AKShare announcements failed for %s: %s", ticker, exc)
            return AnnouncementsResult(
                ticker=ticker,
                items=[],
                meta=meta.model_copy(
                    update={
                        "degraded": True,
                        "note": f"announcements unavailable: {type(exc).__name__}: {exc}",
                    }
                ),
            )
        return AnnouncementsResult(ticker=ticker, items=items, meta=meta)
