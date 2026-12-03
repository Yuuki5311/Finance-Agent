# Phase 0–1 Acceptance Checklist

Run date: 2026-12-03 (local macOS, Python 3.12, Postgres 16 + Redis 7 via docker compose).

**Result: 7/7 PASS.** Acceptance uses `DATA_PROVIDER_MARKET=fake` (no live BaoStock) and `DATA_PROVIDER_FUNDAMENTALS=none`
(no live AKShare). No LLM key is configured: intent parsing falls back to the deterministic regex parser, so
queries must contain a ticker such as `600000.SH`.

**Path used for item 4:** real `uvicorn` API process + real `arq` worker process (Redis queue), driven over HTTP by
`scripts/acceptance_phase0_1.py` (httpx). Not an inline `run_job` call.

## Prerequisites

```bash
cd /path/to/Finance-Agent
source .venv/bin/activate
pip install -e ".[dev]"
docker compose up -d
```

## Checklist

### 1. docker compose + migrations OK — PASS

```bash
docker compose up -d
docker compose ps            # postgres + redis "Up"
alembic upgrade head
alembic current              # -> 0001 (head)
```

Evidence: `finance-agent-postgres-1` and `finance-agent-redis-1` Up; `alembic upgrade head` succeeded;
`alembic current` → `0001 (head)`.

### 2. Switch `DATA_PROVIDER_MARKET` fake ↔ baostock without code changes — PASS

```bash
pytest tests/test_data_service_switch.py -v
```

Evidence: 4 passed. `build_data_service` yields `market_provider_name == "fake"` / `"baostock"` purely from the
`DATA_PROVIDER_MARKET` env var, and raises `ValueError` for an unknown name. Full suite: `pytest -q` → 52 passed
(1 integration test deselected). Note: run pytest with `DATA_PROVIDER_*` unset in your shell, since
`tests/test_config.py` asserts defaults.

### 3–7. API + worker flow — PASS

Terminal A (API), terminal B (worker), both with the fake provider:

```bash
export DATA_PROVIDER_MARKET=fake DATA_PROVIDER_FUNDAMENTALS=none
uvicorn finance_agent.api.main:app --port 8000          # terminal A
arq finance_agent.worker.settings.WorkerSettings        # terminal B
```

Terminal C:

```bash
python scripts/acceptance_phase0_1.py                   # optional arg: base URL
```

The script registers two fresh users (A, B), then checks items 3–7 and exits non-zero on any failure.

Recorded output:

```
[PASS] 3 register/login: register=201, login=200, /auth/me=200, bad password=401
[PASS] 4 job completes via worker: job=d0733908-3870-43ab-a5d7-d5e2f454c4d7 status=succeeded
[PASS] 5 report has [n] + tool_call_id: sources=[(1, 'get_bars', '7b44158c-4de5-437f-9258-e53bf2ed7d6a')]
[PASS] 6 tool_call_logs rows exist: rows=['get_bars', 'get_fundamentals'], all source ids found=True
[PASS] 7 other user gets 403: GET job=403, GET report=403
```

| # | Item | How verified | Result |
|---|------|--------------|--------|
| 3 | Register/login | `POST /auth/register` 201, `POST /auth/login` 200, `GET /auth/me` 200, wrong password 401 | PASS |
| 4 | Single-stock job; worker completes | `POST /jobs/single-stock` → poll `GET /jobs/{id}` until `succeeded`; worker log shows `run_job` completed, 0 failed | PASS |
| 5 | Report has `[n]` + `tool_call_id` | `GET /jobs/{id}/report`: markdown contains `[1]`; every `sources[]` entry has a `tool_call_id` | PASS |
| 6 | `tool_call_logs` rows exist | `select id, tool_name from tool_call_logs where job_id = :job`; every source `tool_call_id` is a row id (rows: `get_bars`, `get_fundamentals`) | PASS |
| 7 | Other user cannot read job | User B `GET /jobs/{id}` and `/jobs/{id}/report` → 403 | PASS |

Manual SQL equivalent for item 6:

```bash
docker compose exec postgres psql -U fa -d finance_agent \
  -c "select id, tool_name, created_at from tool_call_logs where job_id = '<JOB_ID>';"
```

Automated equivalents (inline enqueue, no worker): `pytest tests/test_jobs_api.py tests/test_auth.py tests/test_tool_audit.py -v`.

## Notes

- The `get_fundamentals` row in `tool_call_logs` is a *failed* call (provider not configured with
  `DATA_PROVIDER_FUNDAMENTALS=none`); failed calls are audit-logged by design and the report degrades to
  "Fundamentals data unavailable." With `akshare` configured and network access, it produces a second source.
- Live BaoStock/AKShare and real LLM keys are out of scope for acceptance (`pytest -m integration` runs the live-network provider tests).
- `ruff check` reports pre-existing findings (mostly FastAPI `B008`); none block acceptance.
