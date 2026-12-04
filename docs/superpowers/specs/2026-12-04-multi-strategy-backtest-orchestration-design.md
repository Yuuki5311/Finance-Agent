# Multi-Strategy Backtest Orchestration Design

**Date:** 2026-12-04  
**Status:** Approved (product) — pending implementation plan  
**Worktree:** `strategy-multiselect-screen`

## Goal

Strategy backtest must support selecting **multiple** strategies on one ticker/account, optionally with natural-language orchestration. Every selected strategy must participate in execution. Same-day conflicts are resolved by **selection order** (or parsed priority), and conflict adjudications are visible in「涨跌与信号时点」.

## Confirmed decisions

1. Architecture: orchestration DSL + deterministic day simulator (not per-day LLM adjudication, not independent parallel P&Ls stitched later).
2. Default conflict policy: **selection order** (first checked = higher priority).
3. Multi-select means **all** selected strategies are active participants; conflict does not drop a strategy from the run—it suppresses that day’s losing intent and records the suppression.
4. Shared paper account for one ticker over the date range.

## UX

- Backtest page: multi-select strategies; checkbox order defines default priority.
- Optional「编排说明」textarea for NL orchestration.
- Placeholder when empty: conflicts use selection order and will be marked in signals.
- Keep ticker + start/end unchanged.
- Backward compatible: single selection still works.

## Simulation model

### Shared account

One cash/shares book. All strategies propose intents against the same state; fills update the shared book.

### Daily loop

1. For each selected strategy (in priority order), compute the **intent** that strategy would take alone given current bars/state (entry / scale_in / scale_out / exit / stop_loss / take_profit / hold), reusing existing single-strategy rule evaluation and grid logic.
2. Apply orchestration filters (e.g. “strategy B only while in position”) when parsed.
3. Classify remaining intents:
   - **Compatible / same-direction**: execute all in priority order (e.g. two scale-ins both apply if cash/shares allow).
   - **Conflicting**: opposite direction (buy/scale_in vs sell/scale_out/exit/take_profit/stop/liquidate). Execute only the highest-priority intent; mark others suppressed.
4. Append signal rows for executed and suppressed intents.
5. End-of-range open position still gets `liquidate` with note that it is **end-of-window forced flat**, not a strategy signal.

### Conflict definition (MVP)

- Opposite side on the same bar: buy-like vs sell-like.
- Same-direction intents are not conflicts; execute sequentially under shared constraints (cash, shares).
- “Hold” never conflicts.

### Orchestration NL (MVP)

Parse into structured plan when possible:

- Explicit priority among named strategies.
- Simple predicates: flat / in_position; optional “after strategy X fires”.

Unparsed sentences go to `unparsed_clauses` and are shown in the report; runtime falls back to selection-order priority for unspecified aspects.

## API

### Request

`POST /jobs/strategy-backtest`

| Field | Notes |
|-------|--------|
| `strategy_version_ids` | Ordered list; selection order = default priority |
| `strategy_version_id` | Legacy single id → treated as one-element list |
| `orchestration_text` | Optional NL |
| `ticker`, `start`, `end` | Unchanged |

Job type remains `strategy_backtest` (or keep type and widen `input_json`).

### Result additions

- `orchestration`: `{ priority: [...], conditions: [...], unparsed_clauses: [...], conflict_policy: "selection_order" }`
- Each `signal_days[]` item:
  - `strategy_version_id`, `strategy_name`
  - `conflict`: boolean
  - `suppressed_by?`: `{ strategy_name, reason }`
  - Human `note` including adjudication text when relevant
- Report markdown:
  - Section「编排与优先级」
  -「涨跌与信号时点」renders strategy name + conflict markers

## Frontend

- Replace single `<select>` with ordered multi-checkbox list (record check order).
- Add orchestration textarea.
- Poll/result UI unchanged aside from richer markdown.

## Non-goals (MVP)

- Multi-ticker portfolio in one backtest.
- LLM choosing the winner each day.
- Partial fill negotiation beyond sequential same-direction execution.
- Editing orchestration as a visual graph.

## Testing

- Unit: conflict matrix (buy vs sell → higher priority wins + suppression flag).
- Unit: two compatible scale-ins both execute.
- Unit: empty orchestration → selection order.
- Unit: orchestration priority overrides checkbox order when parsed.
- API: accepts `strategy_version_ids` + legacy `strategy_version_id`.
- Report contains conflict annotation string when adjudication occurs.

## Self-review

- No placeholders left for core conflict policy.
- Compatible with existing single-strategy grid/MA/take-profit behavior by treating one strategy as a degenerate multi-strategy run.
- Scope limited to one ticker shared account + MVP orchestration predicates.
