import asyncio
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlparse

import httpx

from finance_agent.llm.types import (
    ChatCompletion,
    LlmHttpError,
    LlmResponseError,
    RouteConfig,
)

MAX_RETRIES = 2  # retries after the first attempt -> up to 3 attempts
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
DEFAULT_TIMEOUT = 120.0


def provider_name(base_url: str) -> str:
    return urlparse(base_url).hostname or base_url


def _is_retryable(status: int) -> bool:
    return status == 429 or 500 <= status < 600


def _unsupported_response_format(resp: httpx.Response) -> bool:
    return resp.status_code in (400, 422) and "response_format" in resp.text.lower()


async def chat_completion(
    cfg: RouteConfig,
    messages: list[dict[str, str]],
    *,
    json_mode: bool = True,
    transport: httpx.AsyncBaseTransport | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    timeout: float = DEFAULT_TIMEOUT,
) -> ChatCompletion:
    """POST {base_url}/chat/completions with retries on 429/5xx.

    Uses response_format json_object when `json_mode`; if the provider rejects it
    with a 400/422 mentioning response_format, retries once without it.
    """
    url = f"{cfg.base_url.rstrip('/')}/chat/completions"
    headers = {"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json"}
    use_json_mode = json_mode
    retries_left = MAX_RETRIES
    attempt = 0

    async with httpx.AsyncClient(transport=transport, timeout=timeout) as client:
        while True:
            # DeepSeek V4+ enables thinking by default; for structured JSON we
            # disable it so the final `content` stays a clean JSON object.
            payload: dict[str, Any] = {
                "model": cfg.model,
                "messages": messages,
                "temperature": 0,
                "thinking": {"type": "disabled"},
            }
            if use_json_mode:
                payload["response_format"] = {"type": "json_object"}
            try:
                resp = await client.post(url, headers=headers, json=payload)
            except httpx.TransportError:
                if retries_left <= 0:
                    raise
                retries_left -= 1
                await sleep(0.5 * 2**attempt)
                attempt += 1
                continue

            if resp.status_code < 400:
                return _parse(resp)
            if use_json_mode and _unsupported_response_format(resp):
                use_json_mode = False
                continue
            if _is_retryable(resp.status_code) and retries_left > 0:
                retries_left -= 1
                await sleep(0.5 * 2**attempt)
                attempt += 1
                continue
            raise LlmHttpError(resp.status_code, resp.text)


def _parse(resp: httpx.Response) -> ChatCompletion:
    try:
        data = resp.json()
        content = data["choices"][0]["message"]["content"] or ""
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LlmResponseError(f"Malformed chat/completions response: {resp.text[:200]}") from exc
    usage = data.get("usage") or {}
    prompt_tokens = int(usage.get("prompt_tokens") or 0)
    hit = int(usage.get("prompt_cache_hit_tokens") or 0)
    if "prompt_cache_miss_tokens" in usage:
        miss = int(usage.get("prompt_cache_miss_tokens") or 0)
    else:
        details = usage.get("prompt_tokens_details") or {}
        cached = int(details.get("cached_tokens") or 0)
        hit = hit or cached
        miss = max(0, prompt_tokens - hit)
    return ChatCompletion(
        content=content,
        prompt_tokens=prompt_tokens,
        completion_tokens=int(usage.get("completion_tokens") or 0),
        prompt_cache_hit_tokens=hit,
        prompt_cache_miss_tokens=miss,
    )
