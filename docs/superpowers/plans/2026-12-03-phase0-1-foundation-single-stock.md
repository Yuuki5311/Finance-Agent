# Phase 0–1 Foundation & Single-Stock Analysis Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the self-hosted A-share MAS foundation (FastAPI + ARQ worker + Postgres + Redis + pluggable data providers + LLM gateway) and a single-stock analysis job that returns a sourced structured report.

**Architecture:** FastAPI accepts authenticated job requests and enqueues work; ARQ workers run a LangGraph single-ticker pipeline that may call tools only through DataService; all numbers in the report must cite `tool_call_id` / `sources[]`. Business code never imports akshare/baostock/tushare directly.

**Tech Stack:** Python 3.11+, FastAPI, SQLAlchemy 2.x + asyncpg, Alembic, Redis + ARQ, LangGraph, Pydantic v2, httpx, BaoStock/AKShare adapters, React + Vite (minimal console), Docker Compose, pytest + pytest-asyncio.

**Spec:** `docs/superpowers/specs/2026-12-03-a-share-mas-trading-assistant-design.md`

## Global Constraints

- Market: A-share only; ticker form `600000.SH` / `000001.SZ`
- No local LLM; cloud APIs via LLM Gateway (`lite` / `reasoner` / `coder`)
- No live trading; paper/backtest deferred to later plans
- Data access only via `DataService` / Provider protocols; `DATA_PROVIDER` config switchable
- Every price/fundamental figure in LLM-facing or user-facing text must have a source (`tool_call_id` or `sources[]`)
- LLM must not invent numbers without tool results
- Small team auth: `admin` / `member`; resources owned by `user_id`
- Python 3.11+; package root `src/finance_agent`

## Scope of This Plan

**In scope:** Phase 0 + Phase 1 from the design spec.  
**Out of scope (follow-on plans):** funnel multi-stock MAS, Strategy Registry full CRUD UI, backtest/`advance`, paper trading, Feishu/WeCom bot.

## File Structure (target)

```text
pyproject.toml
docker-compose.yml
.env.example
alembic.ini
alembic/versions/
src/finance_agent/
  __init__.py
  config.py
  db/session.py
  db/models.py
  auth/passwords.py
  auth/tokens.py
  auth/deps.py
  data/types.py
  data/protocols.py
  data/cache.py
  data/service.py
  data/providers/baostock_market.py
  data/providers/akshare_fundamentals.py
  data/providers/akshare_announcements.py
  data/providers/reference_stub.py
  llm/types.py
  llm/gateway.py
  llm/providers_openai_compatible.py
  tools/registry.py
  tools/market_tools.py
  tools/audit.py
  signals/models.py
  agents/state.py
  agents/single_stock_graph.py
  agents/nodes/parse_intent.py
  agents/nodes/fetch_and_report.py
  agents/nodes/persist_report.py
  api/main.py
  api/schemas.py
  api/routes/health.py
  api/routes/auth.py
  api/routes/jobs.py
  worker/settings.py
  worker/tasks.py
web/   # minimal React+Vite console
tests/
```

---

### Task 1: Project skeleton, config, Docker Compose

**Files:**
- Create: `pyproject.toml`
- Create: `docker-compose.yml`
- Create: `.env.example`
- Create: `src/finance_agent/__init__.py`
- Create: `src/finance_agent/config.py`
- Create: `tests/test_config.py`
- Create: `README.md`

**Interfaces:**
- Consumes: nothing
- Produces: `Settings` via `get_settings()` with fields listed below

- [ ] **Step 1: Write the failing config test**

```python
# tests/test_config.py
from finance_agent.config import Settings

def test_settings_defaults_from_env(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://fa:fa@localhost:5432/finance_agent")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setenv("JWT_SECRET", "test-secret-at-least-32-chars-long")
    s = Settings()
    assert s.market == "CN"
    assert s.data_provider_market == "baostock"
    assert s.data_provider_fundamentals == "akshare"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd /Users/l/Desktop/Finance-Agent && python -m pytest tests/test_config.py -v`  
Expected: FAIL (package / Settings not found)

- [ ] **Step 3: Create `pyproject.toml` and package**

```toml
[project]
name = "finance-agent"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = [
  "fastapi>=0.115.0",
  "uvicorn[standard]>=0.32.0",
  "sqlalchemy[asyncio]>=2.0.36",
  "asyncpg>=0.30.0",
  "alembic>=1.14.0",
  "pydantic-settings>=2.6.0",
  "python-jose[cryptography]>=3.3.0",
  "passlib[bcrypt]>=1.7.4",
  "redis>=5.2.0",
  "arq>=0.26.0",
  "httpx>=0.28.0",
  "langgraph>=0.2.0",
  "langchain-core>=0.3.0",
  "baostock>=0.8.8",
  "akshare>=1.14.0",
  "pandas>=2.2.0",
]

[project.optional-dependencies]
dev = ["pytest>=8.3.0", "pytest-asyncio>=0.24.0", "ruff>=0.8.0"]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/finance_agent"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
pythonpath = ["src"]
```

```python
# src/finance_agent/__init__.py
__version__ = "0.1.0"
```

```python
# src/finance_agent/config.py
from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://fa:fa@localhost:5432/finance_agent"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret: str = "change-me-in-production-32chars"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60 * 24 * 7
    market: str = "CN"
    data_provider_market: str = "baostock"
    data_provider_fundamentals: str = "akshare"
    data_provider_announcements: str = "akshare"
    llm_lite_base_url: str = "https://api.deepseek.com"
    llm_lite_model: str = "deepseek-chat"
    llm_lite_api_key: str = ""
    llm_reasoner_base_url: str = "https://api.deepseek.com"
    llm_reasoner_model: str = "deepseek-reasoner"
    llm_reasoner_api_key: str = ""
    llm_coder_base_url: str = "https://api.deepseek.com"
    llm_coder_model: str = "deepseek-chat"
    llm_coder_api_key: str = ""

@lru_cache
def get_settings() -> Settings:
    return Settings()
```

```yaml
# docker-compose.yml
services:
  postgres:
    image: postgres:16
    environment:
      POSTGRES_USER: fa
      POSTGRES_PASSWORD: fa
      POSTGRES_DB: finance_agent
    ports: ["5432:5432"]
    volumes: ["pgdata:/var/lib/postgresql/data"]
  redis:
    image: redis:7
    ports: ["6379:6379"]
volumes:
  pgdata:
```

```bash
# .env.example
DATABASE_URL=postgresql+asyncpg://fa:fa@localhost:5432/finance_agent
REDIS_URL=redis://localhost:6379/0
JWT_SECRET=replace-with-long-random-secret
DATA_PROVIDER_MARKET=baostock
DATA_PROVIDER_FUNDAMENTALS=akshare
LLM_LITE_API_KEY=
LLM_REASONER_API_KEY=
LLM_CODER_API_KEY=
```

README: one-paragraph project purpose + `docker compose up -d` + `pip install -e ".[dev]"`.

- [ ] **Step 4: Install and run test**

Run:
```bash
docker compose up -d
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest tests/test_config.py -v
```
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml docker-compose.yml .env.example src/finance_agent/__init__.py src/finance_agent/config.py tests/test_config.py README.md
git commit -m "chore: scaffold project config and compose services"
```

---

### Task 2: Database models and Alembic

**Files:**
- Create: `src/finance_agent/db/session.py`
- Create: `src/finance_agent/db/models.py`
- Create: `alembic.ini`
- Create: `alembic/env.py`
- Create: `alembic/versions/0001_initial.py`
- Create: `tests/test_models_smoke.py`

**Interfaces:**
- Consumes: `Settings.database_url`
- Produces: ORM models `User`, `Job`, `ToolCallLog`, `LlmCallLog`, `RunSnapshot`; `async_session_factory()`

- [ ] **Step 1: Write failing smoke test**

```python
# tests/test_models_smoke.py
from finance_agent.db.models import User, Job

def test_user_and_job_tablename():
    assert User.__tablename__ == "users"
    assert Job.__tablename__ == "jobs"
```

- [ ] **Step 2: Run test — expect FAIL**

Run: `pytest tests/test_models_smoke.py -v`  
Expected: FAIL import error

- [ ] **Step 3: Implement models + session**

```python
# src/finance_agent/db/session.py
from collections.abc import AsyncGenerator
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from finance_agent.config import get_settings

_settings = get_settings()
engine = create_async_engine(_settings.database_url, pool_pre_ping=True)
async_session_factory = async_sessionmaker(engine, expire_on_commit=False)

async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with async_session_factory() as session:
        yield session
```

```python
# src/finance_agent/db/models.py
import uuid
from datetime import datetime
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

class Base(DeclarativeBase):
    pass

class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(32), default="member")  # admin|member
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), index=True)
    job_type: Mapped[str] = mapped_column(String(64))  # single_stock_analysis
    status: Mapped[str] = mapped_column(String(32), default="queued")  # queued|running|succeeded|failed
    input_json: Mapped[dict] = mapped_column(JSONB)
    result_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    error_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    strategy_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

class ToolCallLog(Base):
    __tablename__ = "tool_call_logs"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("jobs.id"), index=True)
    tool_name: Mapped[str] = mapped_column(String(128))
    args_json: Mapped[dict] = mapped_column(JSONB)
    result_meta_json: Mapped[dict] = mapped_column(JSONB)  # source, as_of, adjust, pit_approx, fetched_at
    result_preview: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

class LlmCallLog(Base):
    __tablename__ = "llm_call_logs"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("jobs.id"), index=True)
    route: Mapped[str] = mapped_column(String(32))  # lite|reasoner|coder
    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    request_hash: Mapped[str] = mapped_column(String(64))
    response_preview: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

class RunSnapshot(Base):
    __tablename__ = "run_snapshots"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("jobs.id"), unique=True)
    state_json: Mapped[dict] = mapped_column(JSONB)
    report_markdown: Mapped[str] = mapped_column(Text)
    sources_json: Mapped[list] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
```

Wire Alembic `env.py` to `Base.metadata` and `Settings.database_url` (sync URL: replace `postgresql+asyncpg` → `postgresql+psycopg` **or** use `postgresql://` with `psycopg` installed). Prefer adding `psycopg[binary]` for migrations.

Initial revision must create all five tables above.

- [ ] **Step 4: Migrate and test**

Run:
```bash
pip install "psycopg[binary]>=3.2.0"
alembic upgrade head
pytest tests/test_models_smoke.py -v
```
Expected: PASS; tables exist in Postgres

- [ ] **Step 5: Commit**

```bash
git add src/finance_agent/db alembic.ini alembic tests/test_models_smoke.py pyproject.toml
git commit -m "feat: add core ORM models and initial migration"
```

---

### Task 3: Auth (register/login/JWT)

**Files:**
- Create: `src/finance_agent/auth/passwords.py`
- Create: `src/finance_agent/auth/tokens.py`
- Create: `src/finance_agent/auth/deps.py`
- Create: `src/finance_agent/api/schemas.py`
- Create: `src/finance_agent/api/routes/auth.py`
- Create: `src/finance_agent/api/routes/health.py`
- Create: `src/finance_agent/api/main.py`
- Create: `tests/test_auth.py`

**Interfaces:**
- Consumes: `User` model, `get_settings()`
- Produces: `create_access_token(user_id, role) -> str`; `get_current_user` FastAPI dependency; routes `POST /auth/register`, `POST /auth/login`, `GET /health`

- [ ] **Step 1: Write failing auth tests**

```python
# tests/test_auth.py
import pytest
from httpx import ASGITransport, AsyncClient
from finance_agent.api.main import app

@pytest.mark.asyncio
async def test_register_and_login():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post("/auth/register", json={
            "email": "a@example.com", "password": "password123"
        })
        assert r.status_code == 201
        r2 = await client.post("/auth/login", json={
            "email": "a@example.com", "password": "password123"
        })
        assert r2.status_code == 200
        assert "access_token" in r2.json()
```

Note: use a test DB or truncate users in fixture; if full DB fixture is heavy, unit-test `hash_password`/`verify_password` and `create_access_token` first, then add API test with dependency overrides.

Minimal password unit test if API test is deferred one commit:

```python
from finance_agent.auth.passwords import hash_password, verify_password

def test_password_roundtrip():
    h = hash_password("password123")
    assert verify_password("password123", h)
    assert not verify_password("wrong", h)
```

- [ ] **Step 2: Run — expect FAIL**

- [ ] **Step 3: Implement auth + FastAPI app**

```python
# src/finance_agent/auth/passwords.py
from passlib.context import CryptContext
_pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")

def hash_password(password: str) -> str:
    return _pwd.hash(password)

def verify_password(password: str, password_hash: str) -> bool:
    return _pwd.verify(password, password_hash)
```

```python
# src/finance_agent/auth/tokens.py
from datetime import datetime, timedelta, timezone
from uuid import UUID
from jose import jwt
from finance_agent.config import get_settings

def create_access_token(user_id: UUID, role: str) -> str:
    s = get_settings()
    exp = datetime.now(timezone.utc) + timedelta(minutes=s.access_token_expire_minutes)
    return jwt.encode(
        {"sub": str(user_id), "role": role, "exp": exp},
        s.jwt_secret,
        algorithm=s.jwt_algorithm,
    )
```

`deps.py`: parse Bearer token → load `User` → 401 if missing/inactive.  
`routes/auth.py`: register (409 on duplicate email), login (401 on bad creds).  
`main.py`: include routers; CORS for local Vite `http://localhost:5173`.

- [ ] **Step 4: Run tests — expect PASS**

Run: `pytest tests/test_auth.py -v`

- [ ] **Step 5: Commit**

```bash
git commit -am "feat: add JWT auth register/login and health endpoint"
```

---

### Task 4: Data types + Provider protocols + in-memory fake

**Files:**
- Create: `src/finance_agent/data/types.py`
- Create: `src/finance_agent/data/protocols.py`
- Create: `src/finance_agent/data/providers/fake.py`
- Create: `tests/test_data_protocols.py`

**Interfaces:**
- Consumes: nothing
- Produces:

```python
# types
class Bar(BaseModel):
    trade_date: str  # YYYY-MM-DD
    open: float
    high: float
    low: float
    close: float
    volume: float
    amount: float | None = None

class DataMeta(BaseModel):
    source: str
    as_of: str
    adjust: str  # qfq|hfq|none
    fetched_at: str  # ISO8601
    pit_compliant: bool = False
    pit_approx: bool = True

class BarsResult(BaseModel):
    ticker: str
    bars: list[Bar]
    meta: DataMeta

class FundamentalsResult(BaseModel):
    ticker: str
    fields: dict[str, float | str | None]
    meta: DataMeta

class AnnouncementItem(BaseModel):
    title: str
    published_at: str | None
    url: str | None
    snippet: str | None = None

class AnnouncementsResult(BaseModel):
    ticker: str
    items: list[AnnouncementItem]
    meta: DataMeta
```

Protocols (typing.Protocol):

```python
class MarketDataProvider(Protocol):
    async def get_bars(self, ticker: str, start: str, end: str, adjust: str = "qfq") -> BarsResult: ...

class FundamentalProvider(Protocol):
    async def get_fundamentals(self, ticker: str, as_of: str) -> FundamentalsResult: ...

class AnnouncementProvider(Protocol):
    async def search_announcements(self, ticker: str, limit: int = 10) -> AnnouncementsResult: ...
```

`FakeMarketDataProvider` returns two deterministic bars for `600000.SH`.

- [ ] **Step 1: Write test asserting Fake returns meta.source == "fake"**

- [ ] **Step 2: Run — FAIL**

- [ ] **Step 3: Implement types/protocols/fake**

- [ ] **Step 4: Run — PASS**

- [ ] **Step 5: Commit**

```bash
git commit -am "feat: define pluggable data provider protocols and fake provider"
```

---

### Task 5: BaoStock market provider + DataService factory

**Files:**
- Create: `src/finance_agent/data/providers/baostock_market.py`
- Create: `src/finance_agent/data/cache.py`
- Create: `src/finance_agent/data/service.py`
- Create: `tests/test_baostock_provider.py`
- Create: `tests/test_data_service_switch.py`

**Interfaces:**
- Consumes: `MarketDataProvider`, Settings
- Produces: `DataService.get_bars(...)`; `build_data_service(settings) -> DataService`

- [ ] **Step 1: Write switch test**

```python
def test_build_data_service_uses_configured_market_provider(monkeypatch):
    monkeypatch.setenv("DATA_PROVIDER_MARKET", "fake")
    from finance_agent.config import get_settings
    get_settings.cache_clear()
    from finance_agent.data.service import build_data_service
    ds = build_data_service(get_settings())
    assert ds.market_provider_name == "fake"
```

- [ ] **Step 2: Run — FAIL**

- [ ] **Step 3: Implement BaoStock adapter**

Mapping: `600000.SH` → BaoStock `sh.600000`. Login/logout per call or connection pool; run sync baostock in `asyncio.to_thread`. Fill `DataMeta(source="baostock", adjust=..., pit_approx=True, pit_compliant=False)`.

Cache key: `bars:{ticker}:{start}:{end}:{adjust}` in Redis with TTL 24h (optional for unit tests: null cache).

`DataService`:

```python
class DataService:
    def __init__(self, market, fundamentals, announcements, market_provider_name: str):
        self._market = market
        ...
        self.market_provider_name = market_provider_name

    async def get_bars(self, ticker: str, start: str, end: str, adjust: str = "qfq") -> BarsResult:
        return await self._market.get_bars(ticker, start, end, adjust)
```

`build_data_service`: if `data_provider_market == "baostock"` use BaoStock else Fake (for tests). Never import providers from agents/api modules.

- [ ] **Step 4: Integration test (optional network)** mark `@pytest.mark.integration` for live BaoStock; default CI uses fake.

- [ ] **Step 5: Commit**

```bash
git commit -am "feat: add BaoStock market provider and DataService factory"
```

---

### Task 6: AKShare fundamentals + announcements adapters

**Files:**
- Create: `src/finance_agent/data/providers/akshare_fundamentals.py`
- Create: `src/finance_agent/data/providers/akshare_announcements.py`
- Create: `tests/test_akshare_adapters_unit.py`

**Interfaces:**
- Consumes: protocols from Task 4
- Produces: working providers with `meta.source == "akshare"`; on failure announcements return empty items with meta noting degradation (do not raise if used in report path — raise only on hard failures for fundamentals if configured)

- [ ] **Step 1: Unit-test with monkeypatched akshare functions returning a fixed DataFrame**

- [ ] **Step 2: FAIL**

- [ ] **Step 3: Implement adapters using `asyncio.to_thread`; normalize ticker; set `pit_approx=True`**

- [ ] **Step 4: PASS**

- [ ] **Step 5: Commit**

```bash
git commit -am "feat: add AKShare fundamentals and announcements providers"
```

---

### Task 7: Tool layer + ToolCallLog audit wrapper

**Files:**
- Create: `src/finance_agent/tools/audit.py`
- Create: `src/finance_agent/tools/market_tools.py`
- Create: `src/finance_agent/tools/registry.py`
- Create: `tests/test_tool_audit.py`

**Interfaces:**
- Consumes: `DataService`, `async_session_factory`, `ToolCallLog`
- Produces:

```python
async def get_bars_tool(job_id: UUID, ticker: str, start: str, end: str, adjust: str = "qfq") -> dict:
    """Returns JSON-serializable payload including tool_call_id and meta."""
```

Every tool call inserts `ToolCallLog` and returns `{"tool_call_id": str, "data": ..., "meta": ...}`.

- [ ] **Step 1: Test that calling get_bars_tool persists a ToolCallLog row (use fake DataService + test DB)**

- [ ] **Step 2: FAIL**

- [ ] **Step 3: Implement audit wrapper**

- [ ] **Step 4: PASS**

- [ ] **Step 5: Commit**

```bash
git commit -am "feat: wrap data tools with tool_call_logs auditing"
```

---

### Task 8: LLM Gateway (OpenAI-compatible)

**Files:**
- Create: `src/finance_agent/llm/types.py`
- Create: `src/finance_agent/llm/gateway.py`
- Create: `src/finance_agent/llm/providers_openai_compatible.py`
- Create: `tests/test_llm_gateway.py`

**Interfaces:**
- Consumes: Settings, optional job_id for logging
- Produces:

```python
class LlmRoute(str, Enum):
    lite = "lite"
    reasoner = "reasoner"
    coder = "coder"

async def complete_json(
    route: LlmRoute,
    system: str,
    user: str,
    schema_name: str,
    schema: dict,
    job_id: UUID | None = None,
) -> dict:
    ...
```

Use httpx against `{base_url}/chat/completions` with `response_format` json_object when supported; validate required keys client-side. Log to `LlmCallLog` when `job_id` set. Retries: 2 times on 429/5xx.

- [ ] **Step 1: Test with httpx mock transport returning fixed JSON**

- [ ] **Step 2: FAIL**

- [ ] **Step 3: Implement gateway**

- [ ] **Step 4: PASS**

- [ ] **Step 5: Commit**

```bash
git commit -am "feat: add multi-route OpenAI-compatible LLM gateway"
```

---

### Task 9: Signal model + single-stock LangGraph

**Files:**
- Create: `src/finance_agent/signals/models.py`
- Create: `src/finance_agent/agents/state.py`
- Create: `src/finance_agent/agents/nodes/parse_intent.py`
- Create: `src/finance_agent/agents/nodes/fetch_and_report.py`
- Create: `src/finance_agent/agents/nodes/persist_report.py`
- Create: `src/finance_agent/agents/single_stock_graph.py`
- Create: `tests/test_single_stock_graph.py`

**Interfaces:**
- Consumes: LLM gateway, market tools, DB models
- Produces: `build_single_stock_graph()`; `async def run_single_stock_job(job_id: UUID) -> None`

State (TypedDict):

```python
class SingleStockState(TypedDict, total=False):
    job_id: str
    user_id: str
    raw_query: str
    ticker: str
    as_of: str
    intent: dict
    tool_payloads: list[dict]
    report_markdown: str
    sources: list[dict]
    error: str
```

`SourceRef` / `Signal` pydantic models per spec (Signal unused in Phase 1 beyond import readiness):

```python
class SourceRef(BaseModel):
    index: int
    tool: str
    args_preview: str
    source: str
    as_of: str
    tool_call_id: str

class Signal(BaseModel):
    model_name: str
    ticker: str
    date: str
    value: float  # [-1, 1]
    reasoning: str | None = None
    components: dict[str, float] = Field(default_factory=dict)
    metadata: dict = Field(default_factory=dict)
    horizon_days: int | None = None
    sources: list[SourceRef] = Field(default_factory=list)
```

Graph nodes:
1. `parse_intent` — lite LLM → `{ticker, as_of, focus}`; if LLM unavailable in test, allow deterministic parser regex for `([0-9]{6}\\.(SH|SZ))`.
2. `fetch_and_report` — call `get_bars_tool` + fundamentals tool; build markdown that **only** cites tool numbers as `[n]`; build `sources`.
3. `persist_report` — write `RunSnapshot`, set Job `succeeded` + `result_json`.

Guardrail function:

```python
def assert_no_unsourced_numbers(report: str, sources: list[dict]) -> None:
    # Phase 1 pragmatic check: every [n] in report has sources entry; fail job if bare price-like pattern without brackets when tools exist
    ...
```

- [ ] **Step 1: Test graph with Fake providers + mocked LLM returns ticker 600000.SH**

Assert snapshot has `sources` non-empty and job status succeeded.

- [ ] **Step 2: FAIL**

- [ ] **Step 3: Implement graph**

- [ ] **Step 4: PASS**

- [ ] **Step 5: Commit**

```bash
git commit -am "feat: add single-stock LangGraph analysis pipeline with sourced reports"
```

---

### Task 10: ARQ worker + Jobs API

**Files:**
- Create: `src/finance_agent/worker/settings.py`
- Create: `src/finance_agent/worker/tasks.py`
- Create: `src/finance_agent/api/routes/jobs.py`
- Modify: `src/finance_agent/api/main.py`
- Create: `tests/test_jobs_api.py`

**Interfaces:**
- Consumes: Job model, `run_single_stock_job`
- Produces:
  - `POST /jobs/single-stock` body `{ "query": str }` → `{ "job_id": UUID }`
  - `GET /jobs/{job_id}` → status + result summary (owner-only; admin may read all)
  - `GET /jobs/{job_id}/report` → markdown + sources
  - ARQ task `run_job(ctx, job_id: str)`

Worker settings: Redis from `Settings.redis_url`; enqueue after DB insert with status `queued`.

- [ ] **Step 1: API test with dependency-overridden enqueue that calls task inline**

- [ ] **Step 2: FAIL**

- [ ] **Step 3: Implement routes + worker**

Document run commands in README:
```bash
uvicorn finance_agent.api.main:app --reload
arq finance_agent.worker.settings.WorkerSettings
```

- [ ] **Step 4: PASS**

- [ ] **Step 5: Commit**

```bash
git commit -am "feat: add jobs API and ARQ worker for single-stock analysis"
```

---

### Task 11: Minimal Web console

**Files:**
- Create: `web/package.json`
- Create: `web/vite.config.ts`
- Create: `web/index.html`
- Create: `web/src/main.tsx`
- Create: `web/src/App.tsx`
- Create: `web/src/api.ts`

**Interfaces:**
- Consumes: `/auth/*`, `/jobs/*`
- Produces: login form; query submit; poll job; render markdown + sources list

- [ ] **Step 1: Scaffold Vite React-TS app manually (no need for failing test; add Playwright later)**

- [ ] **Step 2: Implement `api.ts` with `login`, `createJob`, `getJob`, `getReport`**

- [ ] **Step 3: UI: login → textarea query → submit → poll every 2s → show report + sources**

Include footer disclaimer: 「研究/教育用途，非投资建议」.

- [ ] **Step 4: Manual verify against local API**

- [ ] **Step 5: Commit**

```bash
git add web
git commit -m "feat: add minimal web console for login and single-stock reports"
```

---

### Task 12: Phase 0–1 acceptance checklist

**Files:**
- Modify: `README.md`
- Create: `docs/superpowers/plans/phase0-1-acceptance.md`

- [ ] **Step 1: Write acceptance doc with commands**

Checklist (must all pass):
1. `docker compose up -d` + migrations OK  
2. Switch `DATA_PROVIDER_MARKET=fake` vs `baostock` without code changes  
3. Register/login works  
4. Submit single-stock job; worker completes  
5. Report contains `[n]` sources with `tool_call_id`  
6. `tool_call_logs` rows exist for the job  
7. Another user cannot `GET` the job (403)

- [ ] **Step 2: Run full checklist locally; fix gaps if any**

- [ ] **Step 3: Commit**

```bash
git commit -am "docs: record Phase 0-1 acceptance checklist"
```

---

## Follow-on Plans (do not implement in this plan)

1. `2026-12-XX-phase2-funnel-strategy-registry.md` — hard screen, multi-view debate, Strategy Registry  
2. `2026-12-XX-phase3-backtest-iteration.md` — Signal aggregation, backtest, draft_patch + human_gate  
3. `2026-12-XX-phase4-paper-advance.md` — `advance`, PaperBroker, kill switch, deploy docs, bot adapter stub  

---

## Self-Review (author)

**Spec coverage (Phase 0–1):**
- Provider abstraction + BaoStock/AKShare + cache/factory → Tasks 4–6  
- tool_call_logs + sourced reports → Tasks 7, 9  
- LLM Gateway lite/reasoner/coder routes → Task 8  
- FastAPI + Worker + Postgres/Redis → Tasks 1–3, 10  
- Auth + owner isolation → Tasks 3, 10, 12  
- Web console → Task 11  
- Phase 2–4 items intentionally deferred to follow-on plans  

**Placeholder scan:** none intentional; frontend Task 11 uses manual verify instead of TDD (called out).  

**Type consistency:** `DataMeta`, `BarsResult`, `SourceRef`, `Job.status` values aligned across tasks.
