import logging
from typing import Protocol

from finance_agent.data.types import BarsResult

logger = logging.getLogger(__name__)

BARS_TTL_SECONDS = 24 * 60 * 60


def bars_cache_key(ticker: str, start: str, end: str, adjust: str) -> str:
    return f"bars:{ticker}:{start}:{end}:{adjust}"


class BarsCache(Protocol):
    async def get(self, key: str) -> BarsResult | None: ...

    async def set(self, key: str, value: BarsResult) -> None: ...


class NullBarsCache:
    async def get(self, key: str) -> BarsResult | None:
        return None

    async def set(self, key: str, value: BarsResult) -> None:
        return None


class RedisBarsCache:
    """Redis-backed cache (TTL 24h). Fails soft: Redis errors never break data fetches."""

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

    async def set(self, key: str, value: BarsResult) -> None:
        try:
            await self._redis.set(key, value.model_dump_json(), ex=self._ttl)
        except Exception:
            logger.warning("bars cache set failed", exc_info=True)
