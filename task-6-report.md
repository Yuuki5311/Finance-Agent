# Task 6 Review Fixes

- Deleting strategies now refreshes the surviving strategy/version set and removes stale IDs from `selectedStrategyIds`, `analysisVersionIds`, and `screenVersionIds`.
- `GET /jobs/{id}` now includes typed strategy-screen `matches` entries with `ticker` and `hit_dates`, while retaining `universe_note`.
- The web screen consumes `result_summary.matches` directly instead of parsing report Markdown.
- Verification:
  - `pytest tests/test_strategy_screen_api.py tests/test_jobs_api.py -q` — 10 passed
  - `npm run build` — passed
  - `npm run lint` — passed with one pre-existing React effect warning
