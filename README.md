# Finance Agent

Self-hosted A-share multi-agent trading assistant for a small team: natural-language stock research, sourced reports, and (later) strategy backtests and paper trading. Cloud LLMs handle reasoning; local Python services own market data, persistence, and deterministic analytics. No live broker orders in this phase.

## Setup

```bash
docker compose up -d
pip install -e ".[dev]"
```
