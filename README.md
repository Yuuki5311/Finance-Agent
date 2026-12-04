# Finance Agent

Self-hosted A-share multi-agent trading assistant for a small team: natural-language stock research, sourced reports, and (later) strategy backtests and paper trading. Cloud LLMs handle reasoning; local Python services own market data, persistence, and deterministic analytics. No live broker orders in this phase.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env        # set JWT_SECRET and (optionally) LLM_*_API_KEY
docker compose up -d        # postgres + redis
alembic upgrade head
```

Market data provider is selected by env, no code changes: `DATA_PROVIDER_MARKET=baostock` (default, live) or `fake` (offline demo/tests).
Set `DATA_PROVIDER_FUNDAMENTALS=none` to skip AKShare fundamentals.

## Run

```bash
# API (http://localhost:8000)
uvicorn finance_agent.api.main:app --reload

# Worker (separate terminal; consumes the ARQ queue in Redis)
arq finance_agent.worker.settings.WorkerSettings

# Web console (http://localhost:5173; API base via VITE_API_BASE, default http://localhost:8000)
cd web && npm install && npm run dev
```

Jobs API (Bearer token required): `POST /jobs/single-stock` (`{"query": "..."}` → `{"job_id"}`), `GET /jobs/{job_id}`, `GET /jobs/{job_id}/report`. Members can only access their own jobs; admins can read all. Queries should include a 6-digit ticker like `600000` (exchange suffix optional).

## Tests

```bash
pytest -q
```

## Acceptance

Phase 0–1 acceptance checklist, commands and recorded results: [`docs/superpowers/plans/phase0-1-acceptance.md`](docs/superpowers/plans/phase0-1-acceptance.md).
Quick offline run: start API + worker with `DATA_PROVIDER_MARKET=fake DATA_PROVIDER_FUNDAMENTALS=none`, then `python scripts/acceptance_phase0_1.py`.
