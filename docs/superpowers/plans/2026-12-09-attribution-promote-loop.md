# Attribution Promote Loop Implementation Plan

**Goal:** Closed-loop attribution → draft_patch → human accept → new version → eval-set compare.

**Tech:** FastAPI, ARQ, StrategyRules DSL, existing simulate_strategies, React backtest panel.

## Tasks

1. eval_set + attribution/patch modules  
2. Wire into strategy_backtest result_json  
3. Promotion APIs + eval_compare worker  
4. Web UI + tests + deploy  
