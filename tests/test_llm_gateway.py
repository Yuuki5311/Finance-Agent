import json
import uuid

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from finance_agent.config import Settings, get_settings
from finance_agent.db.models import Job, LlmCallLog, User
from finance_agent.llm.gateway import complete_json
from finance_agent.llm.types import (
    LlmConfigError,
    LlmHttpError,
    LlmResponseError,
    LlmRoute,
)

SCHEMA = {"type": "object", "required": ["rating", "summary"]}


def _settings(**over) -> Settings:
    base = {
        "llm_lite_api_key": "k-lite",
        "llm_lite_base_url": "https://lite.example/v1",
        "llm_lite_model": "lite-m",
        "llm_reasoner_api_key": "k-rea",
        "llm_reasoner_base_url": "https://rea.example",
        "llm_reasoner_model": "rea-m",
        "llm_coder_api_key": "k-cod",
        "llm_coder_model": "cod-m",
    }
    base.update(over)
    return Settings(_env_file=None, **base)


def _ok(content, usage=None):
    body = {"choices": [{"message": {"content": content}}]}
    if usage:
        body["usage"] = usage
    return httpx.Response(200, json=body)


async def _nosleep(_):
    return None


async def test_complete_json_success_and_request_shape():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return _ok('{"rating": "buy", "summary": "ok"}')

    out = await complete_json(
        LlmRoute.lite, "sys", "usr", "verdict", SCHEMA,
        settings=_settings(), transport=httpx.MockTransport(handler),
    )
    assert out == {"rating": "buy", "summary": "ok"}
    req = seen[0]
    assert str(req.url) == "https://lite.example/v1/chat/completions"
    assert req.headers["authorization"] == "Bearer k-lite"
    body = json.loads(req.content)
    assert body["model"] == "lite-m"
    assert body["response_format"] == {"type": "json_object"}
    assert body["messages"][0]["role"] == "system" and "verdict" in body["messages"][0]["content"]
    assert body["messages"][1] == {"role": "user", "content": "usr"}


async def test_routes_use_own_config():
    urls = []

    def handler(req):
        urls.append((str(req.url), json.loads(req.content)["model"], req.headers["authorization"]))
        return _ok('{"rating": 1, "summary": "s"}')

    t = httpx.MockTransport(handler)
    for r in (LlmRoute.reasoner, LlmRoute.coder):
        await complete_json(r, "s", "u", "n", SCHEMA, settings=_settings(), transport=t)
    assert urls[0] == ("https://rea.example/chat/completions", "rea-m", "Bearer k-rea")
    assert urls[1] == ("https://api.deepseek.com/chat/completions", "cod-m", "Bearer k-cod")


async def test_missing_required_key_raises():
    t = httpx.MockTransport(lambda r: _ok('{"rating": "buy"}'))
    with pytest.raises(LlmResponseError, match="summary"):
        await complete_json(LlmRoute.lite, "s", "u", "n", SCHEMA, settings=_settings(), transport=t)


async def test_invalid_json_and_non_object_raise():
    for content in ("not json", "[1, 2]"):
        t = httpx.MockTransport(lambda r, c=content: _ok(c))
        with pytest.raises(LlmResponseError):
            await complete_json(LlmRoute.lite, "s", "u", "n", SCHEMA, settings=_settings(), transport=t)


async def test_code_fenced_json_is_accepted():
    t = httpx.MockTransport(lambda r: _ok('```json\n{"rating": "a", "summary": "b"}\n```'))
    out = await complete_json(LlmRoute.lite, "s", "u", "n", SCHEMA, settings=_settings(), transport=t)
    assert out["rating"] == "a"


async def test_missing_api_key_raises_config_error():
    with pytest.raises(LlmConfigError):
        await complete_json(
            LlmRoute.lite, "s", "u", "n", SCHEMA,
            settings=_settings(llm_lite_api_key=""), transport=httpx.MockTransport(lambda r: _ok("{}")),
        )


@pytest.mark.parametrize("status", [429, 503])
async def test_retries_then_succeeds(status):
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) <= 2:
            return httpx.Response(status, text="busy")
        return _ok('{"rating": "x", "summary": "y"}')

    out = await complete_json(
        LlmRoute.lite, "s", "u", "n", SCHEMA,
        settings=_settings(), transport=httpx.MockTransport(handler), sleep=_nosleep,
    )
    assert out["summary"] == "y"
    assert len(calls) == 3


async def test_retries_exhausted_raises_after_three_attempts():
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(500, text="boom")

    with pytest.raises(LlmHttpError) as ei:
        await complete_json(
            LlmRoute.lite, "s", "u", "n", SCHEMA,
            settings=_settings(), transport=httpx.MockTransport(handler), sleep=_nosleep,
        )
    assert ei.value.status_code == 500
    assert len(calls) == 3


async def test_non_retryable_4xx_fails_immediately():
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(401, text="bad key")

    with pytest.raises(LlmHttpError):
        await complete_json(
            LlmRoute.lite, "s", "u", "n", SCHEMA,
            settings=_settings(), transport=httpx.MockTransport(handler), sleep=_nosleep,
        )
    assert len(calls) == 1


async def test_falls_back_without_response_format_when_unsupported():
    bodies = []

    def handler(req):
        body = json.loads(req.content)
        bodies.append(body)
        if "response_format" in body:
            return httpx.Response(400, text='{"error": "response_format is not supported"}')
        return _ok('{"rating": "x", "summary": "y"}')

    out = await complete_json(
        LlmRoute.reasoner, "s", "u", "n", SCHEMA, settings=_settings(), transport=httpx.MockTransport(handler)
    )
    assert out["rating"] == "x"
    assert len(bodies) == 2 and "response_format" not in bodies[1]


async def test_logs_llm_call_when_job_id_set():
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s:
            user = User(username=f"{uuid.uuid4().hex}@example.com", password_hash="x")
            s.add(user)
            await s.flush()
            job = Job(owner_user_id=user.id, job_type="single_stock_analysis", input_json={})
            s.add(job)
            await s.commit()
            job_id = job.id
            user_id = user.id

        t = httpx.MockTransport(
            lambda r: _ok('{"rating": "buy", "summary": "ok"}', {"prompt_tokens": 11, "completion_tokens": 7})
        )
        await complete_json(
            LlmRoute.lite, "s", "u", "n", SCHEMA, job_id=job_id, feature="单标分析",
            settings=_settings(), transport=t, session_factory=factory,
        )
        # no job_id and no user_id -> no extra log row
        await complete_json(LlmRoute.lite, "s", "u", "n", SCHEMA, settings=_settings(), transport=t)

        async with factory() as s:
            rows = (await s.execute(select(LlmCallLog).where(LlmCallLog.job_id == job_id))).scalars().all()
        assert len(rows) == 1
        row = rows[0]
        assert (row.route, row.model, row.provider) == ("lite", "lite-m", "lite.example")
        assert (row.prompt_tokens, row.completion_tokens) == (11, 7)
        assert row.user_id == user_id
        assert row.feature == "单标分析"
        assert row.prompt_cache_miss_tokens == 11
        assert row.prompt_cache_hit_tokens == 0
        assert float(row.cost_usd) > 0
        assert len(row.request_hash) == 64
        assert "buy" in row.response_preview
    finally:
        await engine.dispose()


async def test_logs_llm_call_with_user_id_without_job():
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s:
            user = User(username=f"{uuid.uuid4().hex}@example.com", password_hash="x")
            s.add(user)
            await s.commit()
            user_id = user.id

        usage = {
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "prompt_cache_hit_tokens": 40,
            "prompt_cache_miss_tokens": 60,
        }
        t = httpx.MockTransport(lambda r: _ok('{"rating": "buy", "summary": "ok"}', usage))
        await complete_json(
            LlmRoute.lite,
            "s",
            "u",
            "n",
            SCHEMA,
            user_id=user_id,
            feature="策略选股",
            settings=_settings(llm_lite_model="deepseek-flash"),
            transport=t,
            session_factory=factory,
        )

        async with factory() as s:
            rows = (
                await s.execute(select(LlmCallLog).where(LlmCallLog.user_id == user_id))
            ).scalars().all()
        assert len(rows) == 1
        row = rows[0]
        assert row.job_id is None
        assert row.feature == "策略选股"
        assert (row.prompt_cache_hit_tokens, row.prompt_cache_miss_tokens) == (40, 60)
        assert float(row.cost_usd) > 0
    finally:
        await engine.dispose()
