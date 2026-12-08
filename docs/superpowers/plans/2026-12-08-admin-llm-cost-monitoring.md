# Admin LLM Cost Monitoring Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let admins monitor DeepSeek API spend (precise USD estimates from cache hit/miss + peak/off-peak) and account balance in 数据总览 + a new「API 开支」module.

**Architecture:** Extend `llm_call_logs` with user/feature/cache tokens/`cost_usd` computed at call time; fix jobless NL-parse logging; poll `GET /user/balance` hourly into `llm_balance_snapshots`; expose admin aggregate APIs and React admin UI.

**Tech Stack:** FastAPI, SQLAlchemy/Alembic, ARQ cron, React+Vite admin console, pytest, httpx mocks.

**Spec:** `docs/superpowers/specs/2026-12-08-admin-llm-cost-monitoring-design.md`

## Global Constraints

- Cost currency and pricing defaults are **USD** per DeepSeek docs checked 2026-12.
- Precise pricing: `prompt_cache_hit_tokens` / `prompt_cache_miss_tokens` + peak windows UTC Mon–Fri `[01:00,04:00)` and `[06:00,10:00)`.
- Low-balance alert: USD `total_balance < 5.0` or `is_available == false`; UI badge only (no email/SMS).
- Do not backfill historical `cost_usd` (old rows stay 0); UI notes “精确费用自本功能上线后起计”.
- Admin-only routes stay `include_in_schema=False` and 404 for non-admins.
- Exclude `role=admin` users from by-user cost rankings (same as activity stats).
- Chinese replies for user-facing copy in admin UI.

## File Structure (delta)

```text
alembic/versions/0011_llm_cost_monitoring.py
src/finance_agent/db/models.py                 # LlmCallLog cols; LlmBalanceSnapshot
src/finance_agent/config.py                    # pricing + alert threshold settings
src/finance_agent/llm/types.py                 # ChatCompletion cache fields
src/finance_agent/llm/pricing.py               # NEW: peak check + estimate_cost_usd
src/finance_agent/llm/providers_openai_compatible.py
src/finance_agent/llm/gateway.py               # user_id/feature; always log when either set
src/finance_agent/llm/balance.py               # NEW: fetch + persist balance snapshot
src/finance_agent/agents/nodes/parse_intent.py # feature=
src/finance_agent/agents/nodes/fetch_and_report.py
src/finance_agent/agents/strategy_backtest.py
src/finance_agent/strategies/parse_nl.py
src/finance_agent/api/routes/strategies.py     # pass user_id into parse_strategy_nl
src/finance_agent/api/schemas.py               # AdminLlm* schemas; overview llm_summary
src/finance_agent/api/routes/admin.py          # cost/balance endpoints + overview field
src/finance_agent/worker/settings.py           # hourly balance cron
web/src/api.ts
web/src/AdminApp.tsx
web/src/admin.css
tests/test_llm_pricing.py                      # NEW
tests/test_llm_gateway.py                      # extend
tests/test_llm_balance.py                      # NEW
tests/test_admin_llm_cost.py                   # NEW
```

---

### Task 1: Pricing helpers (peak + cost)

**Files:**
- Create: `src/finance_agent/llm/pricing.py`
- Modify: `src/finance_agent/config.py`
- Test: `tests/test_llm_pricing.py`

**Interfaces:**
- Produces: `is_peak_utc(dt: datetime) -> bool`, `estimate_cost_usd(model: str, *, hit: int, miss: int, completion: int, at: datetime, settings: Settings | None = None) -> Decimal`
- Settings fields: `llm_balance_alert_usd: float = 5.0` plus optional per-model rate overrides only if already easy; default rates hardcoded in `pricing.py` matching spec table

- [ ] **Step 1: Write failing tests**

```python
from datetime import datetime, timezone
from decimal import Decimal
from finance_agent.llm.pricing import estimate_cost_usd, is_peak_utc

def test_peak_weekday_windows():
    assert is_peak_utc(datetime(2026, 12, 7, 1, 0, tzinfo=timezone.utc))  # Mon 01:00
    assert is_peak_utc(datetime(2026, 12, 7, 3, 59, tzinfo=timezone.utc))
    assert not is_peak_utc(datetime(2026, 12, 7, 4, 0, tzinfo=timezone.utc))
    assert is_peak_utc(datetime(2026, 12, 7, 6, 0, tzinfo=timezone.utc))
    assert not is_peak_utc(datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc))
    assert not is_peak_utc(datetime(2026, 12, 5, 2, 0, tzinfo=timezone.utc))  # Sat

def test_flash_peak_cost():
    # 1M hit @0.006 + 1M miss @0.30 + 1M out @1.20 = 1.506 at peak
    at = datetime(2026, 12, 7, 2, 0, tzinfo=timezone.utc)
    c = estimate_cost_usd("deepseek-flash", hit=1_000_000, miss=1_000_000, completion=1_000_000, at=at)
    assert c == Decimal("1.506000")
```

- [ ] **Step 2: Run tests — expect FAIL (module missing)**

Run: `pytest tests/test_llm_pricing.py -v`

- [ ] **Step 3: Implement `pricing.py` + `llm_balance_alert_usd` on Settings**

Hardcode flash/v4-pro rates from spec; unknown model → flash rates.

- [ ] **Step 4: Run tests — expect PASS**

- [ ] **Step 5: Commit** `feat: add DeepSeek peak/off-peak cost estimator`

---

### Task 2: Migration + models

**Files:**
- Create: `alembic/versions/0011_llm_cost_monitoring.py` (revises `0010`)
- Modify: `src/finance_agent/db/models.py` (`LlmCallLog`, new `LlmBalanceSnapshot`)

**Interfaces:**
- `LlmCallLog.job_id` nullable; new cols as in spec
- `LlmBalanceSnapshot` table as in spec

- [ ] **Step 1: Write migration + model changes** (Alembic pattern like `0009_activity_logs.py`)

- [ ] **Step 2: Apply locally** `alembic upgrade head`

- [ ] **Step 3: Commit** `feat: add llm cost columns and balance snapshots table`

---

### Task 3: Gateway logs cost + user/feature

**Files:**
- Modify: `src/finance_agent/llm/types.py`, `providers_openai_compatible.py`, `gateway.py`
- Modify call sites: `parse_intent.py`, `fetch_and_report.py`, `strategy_backtest.py`, `parse_nl.py`, `api/routes/strategies.py`
- Test: extend `tests/test_llm_gateway.py`

**Interfaces:**
- `ChatCompletion` gains `prompt_cache_hit_tokens: int`, `prompt_cache_miss_tokens: int`
- `complete_json(..., user_id: UUID | None = None, feature: str | None = None)`
- Log when `job_id or user_id`; resolve `user_id` from Job when only `job_id` given

- [ ] **Step 1: Failing test** — mock usage with cache fields + `user_id`/`feature` without job → row has hit/miss/`cost_usd`/`feature`

- [ ] **Step 2: Implement parse + gateway + call-site feature labels + strategies route `user_id`**

- [ ] **Step 3: Run** `pytest tests/test_llm_gateway.py -v` — PASS

- [ ] **Step 4: Commit** `feat: persist llm cache tokens, cost, and user/feature`

---

### Task 4: Balance client + hourly cron

**Files:**
- Create: `src/finance_agent/llm/balance.py`
- Modify: `src/finance_agent/worker/settings.py`
- Test: `tests/test_llm_balance.py`

**Interfaces:**
- `async def fetch_and_store_balance(session_factory=..., settings=..., transport=...) -> LlmBalanceSnapshot`
- Cron: hourly `refresh_llm_balance` (all weekdays/hours), timeout 60
- Uses first non-empty among lite/coder/reasoner API keys

- [ ] **Step 1: Failing tests** — mock 200 balance JSON → snapshot row; no key → raises clear error; HTTP error propagates

- [ ] **Step 2: Implement + register cron**

- [ ] **Step 3: pytest PASS**

- [ ] **Step 4: Commit** `feat: poll DeepSeek balance into snapshots`

---

### Task 5: Admin cost/balance APIs + overview summary

**Files:**
- Modify: `src/finance_agent/api/schemas.py`, `admin.py`
- Test: `tests/test_admin_llm_cost.py`

**Interfaces:**
- `GET /admin/stats/llm-cost?days=`
- `GET /admin/stats/llm-balance?days=`
- `POST /admin/stats/llm-balance/refresh`
- `AdminOverviewOut.llm_summary` optional nested object

- [ ] **Step 1: Failing API tests** with seeded `LlmCallLog` + snapshot

- [ ] **Step 2: Implement aggregation (Shanghai calendar day) + endpoints**

- [ ] **Step 3: pytest PASS**

- [ ] **Step 4: Commit** `feat: admin llm cost and balance APIs`

---

### Task 6: Admin UI (overview strip + API 开支 module)

**Files:**
- Modify: `web/src/api.ts`, `web/src/AdminApp.tsx`, `web/src/admin.css`

- [ ] **Step 1: Add client types/helpers** `adminLlmCost`, `adminLlmBalance`, `adminLlmBalanceRefresh`; extend `AdminOverview`

- [ ] **Step 2: Overview cards + low-balance banner; new nav module with KPI, daily chart, by_model/feature/user tables, refresh button, pricing note**

- [ ] **Step 3: `cd web && npm run build`** — PASS

- [ ] **Step 4: Commit** `feat: admin UI for LLM cost and balance`

---

### Task 7: Full verify + deploy

- [ ] **Step 1:** `pytest` full suite green
- [ ] **Step 2:** Deploy: rsync → `alembic upgrade head` → `VITE_API_BASE= npm run build` → restart api+worker → health check
- [ ] **Step 3:** Smoke: admin overview shows `llm_summary`; open「API 开支」; refresh balance (if key configured)

---

## Spec coverage checklist

| Spec item | Task |
|-----------|------|
| Precise cost at write time | 1, 3 |
| Migration / models | 2 |
| Fix NL parse logging | 3 |
| Balance poll + cron | 4 |
| Admin APIs + overview summary | 5 |
| UI overview + module | 6 |
| Deploy | 7 |
| No SMS/email | (constraint) |
| $5 alert | 4–6 |
