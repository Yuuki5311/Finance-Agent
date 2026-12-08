from dataclasses import dataclass
from enum import Enum


class LlmRoute(str, Enum):
    lite = "lite"
    reasoner = "reasoner"
    coder = "coder"


class LlmError(Exception):
    """Base error for the LLM gateway."""


class LlmConfigError(LlmError):
    """Route is not configured (e.g. missing API key)."""


class LlmHttpError(LlmError):
    def __init__(self, status_code: int, body: str):
        super().__init__(f"LLM HTTP {status_code}: {body[:200]}")
        self.status_code = status_code
        self.body = body


class LlmResponseError(LlmError):
    """Response was not valid JSON or failed client-side schema validation."""


@dataclass(frozen=True)
class RouteConfig:
    route: LlmRoute
    base_url: str
    model: str
    api_key: str


@dataclass(frozen=True)
class ChatCompletion:
    content: str
    prompt_tokens: int
    completion_tokens: int
    prompt_cache_hit_tokens: int = 0
    prompt_cache_miss_tokens: int = 0
