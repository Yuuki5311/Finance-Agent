import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from finance_agent.config import Settings, get_settings
from finance_agent.db.models import Job, LlmCallLog
from finance_agent.db.session import async_session_factory
from finance_agent.llm.pricing import estimate_cost_usd
from finance_agent.llm.providers_openai_compatible import chat_completion, provider_name
from finance_agent.llm.types import (
    ChatCompletion,
    LlmConfigError,
    LlmResponseError,
    LlmRoute,
    RouteConfig,
)

__all__ = ["LlmRoute", "complete_json"]

PREVIEW_MAX_CHARS = 500
_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


def resolve_route(route: LlmRoute, settings: Settings) -> RouteConfig:
    prefix = f"llm_{LlmRoute(route).value}"
    cfg = RouteConfig(
        route=LlmRoute(route),
        base_url=getattr(settings, f"{prefix}_base_url"),
        model=getattr(settings, f"{prefix}_model"),
        api_key=getattr(settings, f"{prefix}_api_key"),
    )
    if not cfg.api_key:
        raise LlmConfigError(f"LLM route '{cfg.route.value}' has no API key configured ({prefix}_api_key)")
    return cfg


def _parse_json_object(content: str) -> dict[str, Any]:
    text = content.strip()
    m = _FENCE_RE.match(text)
    if m:
        text = m.group(1)
    try:
        parsed = json.loads(text)
    except ValueError as exc:
        raise LlmResponseError(f"LLM returned invalid JSON: {content[:200]}") from exc
    if not isinstance(parsed, dict):
        raise LlmResponseError(f"LLM JSON must be an object, got {type(parsed).__name__}")
    return parsed


def _validate_required(parsed: dict[str, Any], schema: dict, schema_name: str) -> None:
    missing = [k for k in schema.get("required", []) if k not in parsed]
    if missing:
        raise LlmResponseError(f"LLM response for '{schema_name}' missing required keys: {missing}")


def _build_messages(system: str, user: str, schema_name: str, schema: dict) -> list[dict[str, str]]:
    # json_object mode needs the word "JSON" in the prompt; also tell the model the shape.
    system_full = (
        f"{system}\n\nRespond with a single JSON object matching the schema "
        f"'{schema_name}':\n{json.dumps(schema, ensure_ascii=False)}"
    )
    return [{"role": "system", "content": system_full}, {"role": "user", "content": user}]


async def _resolve_user_id(
    factory: async_sessionmaker[AsyncSession],
    job_id: UUID | None,
    user_id: UUID | None,
) -> UUID | None:
    if user_id is not None:
        return user_id
    if job_id is None:
        return None
    async with factory() as session:
        job = await session.get(Job, job_id)
        return job.owner_user_id if job is not None else None


async def _log_call(
    factory: async_sessionmaker[AsyncSession],
    job_id: UUID | None,
    user_id: UUID | None,
    feature: str | None,
    cfg: RouteConfig,
    request_hash: str,
    result: ChatCompletion,
) -> None:
    now = datetime.now(timezone.utc)
    cost = estimate_cost_usd(
        cfg.model,
        hit=result.prompt_cache_hit_tokens,
        miss=result.prompt_cache_miss_tokens,
        completion=result.completion_tokens,
        at=now,
    )
    async with factory() as session:
        session.add(
            LlmCallLog(
                job_id=job_id,
                user_id=user_id,
                feature=feature,
                route=cfg.route.value,
                provider=provider_name(cfg.base_url),
                model=cfg.model,
                prompt_tokens=result.prompt_tokens,
                completion_tokens=result.completion_tokens,
                prompt_cache_hit_tokens=result.prompt_cache_hit_tokens,
                prompt_cache_miss_tokens=result.prompt_cache_miss_tokens,
                cost_usd=cost,
                request_hash=request_hash,
                response_preview=result.content[:PREVIEW_MAX_CHARS],
            )
        )
        await session.commit()


async def complete_json(
    route: LlmRoute,
    system: str,
    user: str,
    schema_name: str,
    schema: dict,
    job_id: UUID | None = None,
    user_id: UUID | None = None,
    feature: str | None = None,
    *,
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    sleep: Callable[[float], Awaitable[None]] | None = None,
) -> dict:
    """Call the route's OpenAI-compatible chat/completions endpoint and return a JSON object.

    Validates that all keys in `schema["required"]` are present. Persists an LlmCallLog
    (including responses that fail validation) when `job_id` or `user_id` is set.
    """
    cfg = resolve_route(route, settings or get_settings())
    messages = _build_messages(system, user, schema_name, schema)
    request_hash = hashlib.sha256(
        json.dumps({"model": cfg.model, "messages": messages}, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()

    kwargs: dict[str, Any] = {"transport": transport}
    if sleep is not None:
        kwargs["sleep"] = sleep
    result = await chat_completion(cfg, messages, **kwargs)

    if job_id is not None or user_id is not None:
        factory = session_factory or async_session_factory
        resolved_user = await _resolve_user_id(factory, job_id, user_id)
        await _log_call(factory, job_id, resolved_user, feature, cfg, request_hash, result)

    parsed = _parse_json_object(result.content)
    _validate_required(parsed, schema, schema_name)
    return parsed
