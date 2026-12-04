# Multi-Strategy Backtest Orchestration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Multi-select strategies on one shared paper account, optional NL orchestration, selection-order conflict adjudication with explicit signal markers.

**Architecture:** Extract single-strategy day intent from existing backtest rules; add orchestration parse + multi-strategy day merger; widen API/job + UI. Single-strategy path becomes a one-element multi-strategy run.

**Tech Stack:** FastAPI, existing StrategyRules/grid backtest, React hub UI, pytest.

**Spec:** `docs/superpowers/specs/2026-12-04-multi-strategy-backtest-orchestration-design.md`

## Global Constraints

- Conflict policy default: `selection_order` (checkbox / `strategy_version_ids` order).
- All selected strategies participate; suppressed intents are recorded, not dropped from the run.
- Shared cash/shares book for one ticker.
- Legacy `strategy_version_id` remains accepted.
- End-of-range `liquidate` stays labeled as forced flat, not a strategy signal.
- TDD; Chinese UI copy.

---

### Task 1: Day intent helper (single strategy)

**Files:**
- Create: `src/finance_agent/strategies/backtest_intent.py`
- Modify: `src/finance_agent/strategies/backtest.py` (reuse helpers / call intent)
- Test: `tests/test_backtest_intent.py`

**Interfaces:**
- Produces: `Intent = TypedDict` with `kind: Literal["hold","entry","scale_in","scale_out","exit","stop_loss","take_profit"]`, `side: Literal["buy","sell","none"]`, `budget_pct: float | None`, `shares_hint: float | None`, `details: list[dict]`
- Produces: `compute_intent(rules: StrategyRules, bars_through_today: list[dict], *, shares: float, avg_cost: float | None, anchor_price: float | None, initial_cash: float) -> Intent`

- [ ] **Step 1: Write failing tests** for entry when flat + MA cross / always; hold when no signal; take_profit when avg move ≥ threshold; scale_out when grid up-step.
- [ ] **Step 2: Implement `compute_intent`** by lifting decision branches from `simulate_strategy` without mutating portfolio.
- [ ] **Step 3: Refactor `simulate_strategy`** to call `compute_intent` then apply fills (behavior unchanged for existing tests).
- [ ] **Step 4: Run** `pytest tests/test_backtest_intent.py tests/test_strategy_backtest.py tests/test_strategy_dsl.py -q` → pass.

---

### Task 2: Orchestration parse (MVP)

**Files:**
- Create: `src/finance_agent/strategies/orchestration.py`
- Test: `tests/test_orchestration_parse.py`

**Interfaces:**
- Produces: `OrchestrationPlan` pydantic model: `priority: list[str]` (strategy version id or name tokens), `conditions: list[OrchestrationCondition]`, `unparsed_clauses: list[str]`, `conflict_policy: Literal["selection_order"]`
- Produces: `parse_orchestration(text: str, *, strategy_labels: dict[str, str]) -> OrchestrationPlan`
- Condition MVP: `when_flat` / `when_in_position` bound to a strategy id when text says「空仓时/持仓时 + 策略名」

- [ ] **Step 1: Failing tests** — empty text → empty priority + selection_order; 「优先执行A再B」maps names; unknown sentence → unparsed.
- [ ] **Step 2: Implement heuristic parser** (LLM optional later; MVP heuristic + optional merge like strategy NL).
- [ ] **Step 3: pytest** `tests/test_orchestration_parse.py -q` → pass.

---

### Task 3: Multi-strategy simulator + conflict markers

**Files:**
- Create: `src/finance_agent/strategies/backtest_multi.py`
- Test: `tests/test_backtest_multi.py`

**Interfaces:**
- Consumes: `compute_intent`, `parse_orchestration`, `StrategyRules`
- Produces: `simulate_strategies(strategies: list[tuple[str, str, StrategyRules]], bars, start, end, *, orchestration_text: str = "", initial_cash: float = 1e6) -> dict`
  - `strategies` items: `(strategy_version_id, strategy_name, rules)` in default priority order
  - Result includes `signal_days` with `strategy_version_id`, `strategy_name`, `conflict`, `suppressed_by`, `orchestration` block, metrics compatible with current report

**Conflict rules:**
- buy-like = `{entry, scale_in}`; sell-like = `{scale_out, exit, stop_loss, take_profit}`
- Opposite groups → keep highest priority (first in effective priority list); mark others `conflict=True` with `suppressed_by`
- Same group → execute all sequentially

- [ ] **Step 1: Failing tests** — buy vs sell same day → winner by order + suppressed note; two scale_ins both execute; single strategy equals `simulate_strategy` returns for trade count/direction on fixture bars.
- [ ] **Step 2: Implement merger + shared book fills.**
- [ ] **Step 3: pytest** → pass.

---

### Task 4: API + job runner

**Files:**
- Modify: `src/finance_agent/api/schemas.py` (`StrategyBacktestJobRequest`)
- Modify: `src/finance_agent/api/routes/jobs.py`
- Modify: `src/finance_agent/agents/strategy_backtest.py`
- Test: `tests/test_jobs_strategy_backtest_multi_api.py` (or extend existing API tests)

**Request fields:**
- `strategy_version_ids: list[UUID] | None = None`
- `strategy_version_id: UUID | None = None` (legacy)
- `orchestration_text: str | None = None`
- Validator: at least one id; normalize to ordered unique list

- [ ] **Step 1: Failing API test** posts `strategy_version_ids` + orchestration_text, job queued with those fields in `input_json`.
- [ ] **Step 2: Wire `run_strategy_backtest_job`** to load all versions, call `simulate_strategies`, extend report「编排与优先级」+ conflict notes.
- [ ] **Step 3: pytest** API + agent tests → pass.

---

### Task 5: Web UI

**Files:**
- Modify: `web/src/api.ts`
- Modify: `web/src/App.tsx`
- Modify: `web/src/App.css` (if needed)

- [ ] Replace backtest `<select>` with ordered multi-checkbox (push id on check, remove on uncheck).
- [ ] Add orchestration textarea.
- [ ] `createStrategyBacktestJob` sends `strategyVersionIds` + `orchestrationText`.
- [ ] `npm run build` succeeds.

---

### Task 6: Smoke + worker restart

- [ ] Restart ARQ worker with new code.
- [ ] Manual/script smoke: two strategies, opposite intents on a synthetic path covered by unit tests already; UI build green.

## Spec coverage check

| Spec item | Task |
|-----------|------|
| Multi-select + order priority | 3, 4, 5 |
| NL orchestration optional | 2, 4, 5 |
| All strategies participate + suppression markers | 3 |
| Shared account | 3 |
| Legacy single id | 4 |
| Report sections | 4 |
| End-of-range liquidate label | 3 |

## Placeholder scan

None intentional.
