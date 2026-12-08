"""DeepSeek account balance polling into llm_balance_snapshots."""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from finance_agent.config import Settings, get_settings
from finance_agent.db.models import LlmBalanceSnapshot
from finance_agent.db.session import async_session_factory
from finance_agent.llm.providers_openai_compatible import provider_name

logger = logging.getLogger(__name__)

BALANCE_PATH = "/user/balance"
DEFAULT_TIMEOUT = 60.0


class BalanceConfigError(RuntimeError):
    """No LLM API key configured for balance polling."""


def _pick_api_key(settings: Settings) -> tuple[str, str]:
    """Return (api_key, base_url) preferring lite → coder → reasoner."""
    for prefix in ("lite", "coder", "reasoner"):
        key = getattr(settings, f"llm_{prefix}_api_key") or ""
        if key:
            base = getattr(settings, f"llm_{prefix}_base_url") or "https://api.deepseek.com"
            return key, base
    raise BalanceConfigError("No LLM API key configured for balance polling")


def _parse_balance_payload(data: dict[str, Any]) -> dict[str, Any]:
    infos = data.get("balance_infos") or []
    # Prefer USD if present; otherwise first entry.
    chosen = None
    for info in infos:
        if (info.get("currency") or "").upper() == "USD":
            chosen = info
            break
    if chosen is None and infos:
        chosen = infos[0]
    if chosen is None:
        chosen = {
            "currency": "USD",
            "total_balance": "0",
            "granted_balance": "0",
            "topped_up_balance": "0",
        }
    return {
        "currency": str(chosen.get("currency") or "USD"),
        "total_balance": Decimal(str(chosen.get("total_balance") or "0")),
        "granted_balance": Decimal(str(chosen.get("granted_balance") or "0")),
        "topped_up_balance": Decimal(str(chosen.get("topped_up_balance") or "0")),
        "is_available": bool(data.get("is_available", True)),
    }


async def fetch_and_store_balance(
    *,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> LlmBalanceSnapshot:
    cfg = settings or get_settings()
    api_key, base_url = _pick_api_key(cfg)
    url = f"{base_url.rstrip('/')}{BALANCE_PATH}"
    headers = {"Authorization": f"Bearer {api_key}"}

    async with httpx.AsyncClient(transport=transport, timeout=timeout) as client:
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        data = resp.json()

    parsed = _parse_balance_payload(data if isinstance(data, dict) else {})
    snap = LlmBalanceSnapshot(
        provider=provider_name(base_url) or (urlparse(base_url).hostname or "deepseek"),
        currency=parsed["currency"],
        total_balance=parsed["total_balance"],
        granted_balance=parsed["granted_balance"],
        topped_up_balance=parsed["topped_up_balance"],
        is_available=parsed["is_available"],
        raw_json=data if isinstance(data, dict) else {"raw": data},
    )
    factory = session_factory or async_session_factory
    async with factory() as session:
        session.add(snap)
        await session.commit()
        await session.refresh(snap)
        return snap


async def refresh_llm_balance(ctx=None) -> str:
    """ARQ cron entry: poll DeepSeek balance; never raise out of the worker."""
    del ctx
    try:
        snap = await fetch_and_store_balance()
        return f"ok:{snap.currency}:{snap.total_balance}"
    except BalanceConfigError as exc:
        logger.warning("llm balance cron skipped: %s", exc)
        return "skipped:no_api_key"
    except Exception as exc:  # noqa: BLE001
        logger.exception("llm balance cron failed: %s", exc)
        return f"error:{type(exc).__name__}"
