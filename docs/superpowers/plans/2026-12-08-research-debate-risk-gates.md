# Research Debate + Risk Gates Implementation Plan

> **For agentic workers:** Implement task-by-task. Steps use checkbox syntax.

**Goal:** Ship multi-view analysis, bounded bull/bear + risk debate, deterministic risk gates for single-stock; optional Top-N research on strategy screen.

**Architecture:** Shared LangGraph research subgraph under `agents/research/`; single-stock wires it after parse_intent; screen optionally calls `run_ticker_research` on Top-N matches.

**Tech Stack:** FastAPI, LangGraph, ARQ, Pydantic Signal, React/Vite, pytest.

## Global Constraints

- Numbers only from tools; debate structured and bounded (bull/bear ≤2 each; risk stances 1 each).
- Hard gates deterministic and non-overridable by LLM.
- Screen debate default off; Top-N default 5 max 10.
- Serial views for resource limits.

---

### Task 1: Research package core

- [ ] Add `agents/research/` modules: state, evidence, views, debate, signal, risk, compose, graph
- [ ] Unit tests for hard gates + debate round caps + signal clamp
- [ ] Wire `single_stock_graph` + persist fields
- [ ] Screen schema/API/UI toggle + Top-N pass
- [ ] Integration tests with mocked LLM; deploy
