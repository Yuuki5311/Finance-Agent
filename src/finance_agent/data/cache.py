import logging
from datetime import date
from typing import Protocol

from finance_agent.data.types import BarsResult

logger = logging.getLogger(__name__)

# Closed history (window ends before today) changes only on dividends/splits.
BARS_TTL_SECONDS = 24 * 60 * 60
# A window that reaches today is still being traded/published: keep it briefly so
# a bar fetched before the close (or before the provider publishes it) is not
# served for a whole day.
BARS_LIVE_TTL_SECONDS = 15 * 60


def bars_cache_key(ticker: str, start: str, end: str, adjust: str) -> str:
    # v2: bars include turnover_rate (BaoStock turn) alongside volume/amount.
    return f"bars:v2:{ticker}:{start}:{end}:{adjust}"


def bars_ttl(end: str, today: date) -> int:
    """TTL for a bars window ending on ``end`` (YYYY-MM-DD), given the Shanghai date ``today``."""
    return (
        BARS_LIVE_TTL_SECONDS if date.fromisoformat(end) >= today else BARS_TTL_SECONDS
    )


class BarsCache(Protocol):
    async def get(self, key: str) -> BarsResult | None: ...

    async def set(
        self, key: str, value: BarsResult, ttl: int | None = None
    ) -> None: ...


class NullBarsCache:
    async def get(self, key: str) -> BarsResult | None:
        return None

    async def set(self, key: str, value: BarsResult, ttl: int | None = None) -> None:
        return None


class RedisBarsCache:
    """Redis-backed cache (default TTL 24h; callers pass a shorter TTL for live windows)."""

    def __init__(self, redis_url: str, ttl: int = BARS_TTL_SECONDS) -> None:
        from redis.asyncio import Redis

        self._redis = Redis.from_url(redis_url)
        self._ttl = ttl

    async def get(self, key: str) -> BarsResult | None:
        try:
            raw = await self._redis.get(key)
            return BarsResult.model_validate_json(raw) if raw else None
        except Exception:
            logger.warning("bars cache get failed", exc_info=True)
            return None

    async def set(self, key: str, value: BarsResult, ttl: int | None = None) -> None:
        try:
            await self._redis.set(key, value.model_dump_json(), ex=ttl or self._ttl)
        except Exception:
            logger.warning("bars cache set failed", exc_info=True)
