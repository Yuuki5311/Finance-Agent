# Finance Agent

Self-hosted A-share multi-agent trading assistant for a small team: natural-language stock research, sourced reports, and (later) strategy backtests and paper trading. Cloud LLMs handle reasoning; local Python services own market data, persistence, and deterministic analytics. No live broker orders in this phase.

## Setup

```bash
docker compose up -d
pip install -e ".[dev]"
```

## Run

```bash
uvicorn finance_agent.api.main:app --reload
arq finance_agent.worker.settings.WorkerSettings
```

Jobs API (Bearer token required): `POST /jobs/single-stock` (`{"query": "..."}` → `{"job_id"}`), `GET /jobs/{job_id}`, `GET /jobs/{job_id}/report`. Members can only access their own jobs; admins can read all.
