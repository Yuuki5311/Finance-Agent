"""Scheduled end-of-day refresh of the 涨停池 (runs in the ARQ worker at 15:30 Shanghai time).

The pool is only final after the 15:00 close, so the day's snapshot is re-fetched
unconditionally here and replaces any intraday snapshot stored earlier. Failures
and empty responses keep whatever is already cached.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import date
from typing import Any

from finance_agent.clock import shanghai_today
from finance_agent.db import session as db_session
from finance_agent.limit_up.ingest import (
    ensure_window,
    fetch_zt_pool,
    normalize_zt_rows,
)

logger = logging.getLogger(__name__)

DAILY_HOUR = 15
DAILY_MINUTE = 30


async def refresh_limit_up_daily(
    ctx: dict | None = None,
    *,
    today: date | None = None,
    fetch: Callable[[date], list[dict[str, Any]]] | None = None,
) -> str:
    """Fetch today's 涨停池 and store it, replacing any earlier intraday snapshot."""
    trade_date = today or shanghai_today()
    fetch_fn = fetch or fetch_zt_pool
    try:
        rows = await asyncio.to_thread(fetch_fn, trade_date)
    except Exception:
        logger.exception(
            "daily limit-up fetch failed for %s; keeping cached data", trade_date
        )
        return "fetch_failed"

    normalized = normalize_zt_rows(rows)
    if not normalized:
        # Holiday, or a provider hiccup: ensure_window keeps any existing rows.
        logger.warning("daily limit-up fetch returned no rows for %s", trade_date)

    async with db_session.async_session_factory() as session:
        await ensure_window(
            session,
            days=1,
            force_latest=True,
            fetch_fn=lambda d: normalized if d == trade_date else [],
            today=trade_date,
        )
    logger.info("daily limit-up refresh for %s: %s rows", trade_date, len(normalized))
    return "ok" if normalized else "empty"
