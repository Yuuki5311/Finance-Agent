# Strategy Multiselect, CRUD & Screening Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let users multi-select strategy versions (AND), patch/delete strategies, and run async strategy-screen jobs over custom / full A-share / default沪深股通 random-100 universes with dated entry hits.

**Architecture:** Extend the existing Strategy Registry + Job/ARQ pipeline. Evaluation gains day-range entry scanning; DataService gains universe listing; `job_type=strategy_screen` runs in the worker; single-stock jobs read `input_json.strategy_version_ids[]` and AND-fit in `apply_user_strategy`.

**Tech Stack:** Python 3.11+, FastAPI, SQLAlchemy/Alembic, ARQ, Pydantic v2, existing Fake/BaoStock providers, React+Vite console, pytest-asyncio.

**Spec:** `docs/superpowers/specs/2026-12-03-strategy-multiselect-screen-design.md`

## Global Constraints

- Multi-strategy combination is **AND** on the **same** evaluation day (entry clauses only for screening)
- Date hit rule: any trading day in `[start, end]` with all selected strategies' entries `passed`
- Default universe when omitted: `connect_sample` (沪股通 ∪ 深股通, random 100); `universe_note` **must** disclose sampling
- `custom` tickers cap 500; `sample_size` default 100, max 500
- `jobs.strategy_version_id` column kept as first id for FK compat; logic reads `input_json.strategy_version_ids`
- No live trading / target weights; exit/risk documented only
- Data only via DataService / providers; Fake must cover connect + all_a without network
- Owner isolation: 403 on others' strategies

## Prerequisite

Strategy Registry MVP must exist (models `Strategy`/`StrategyVersion`, migration `0002`, `strategies/` DSL+parse+evaluate, routes draft/create/list/get/versions, single-stock optional `strategy_version_id`, web draft UI, tests). If that work is still uncommitted on the branch, **commit it first** as Task 0 before Task 1.

## File Structure (delta)

```text
alembic/versions/0003_strategy_delete_fks.py          # CASCADE / SET NULL
src/finance_agent/strategies/evaluate.py              # range scan + multi AND helpers
src/finance_agent/strategies/universe.py              # sample + normalize tickers + notes
src/finance_agent/data/protocols.py                   # list_a_share / list_connect
src/finance_agent/data/service.py                     # proxy universe methods
src/finance_agent/data/providers/fake.py              # demo universes + richer bars for scan tests
src/finance_agent/data/providers/baostock_market.py   # real lists (best-effort)
src/finance_agent/api/schemas.py                      # patch, screen request, multi ids
src/finance_agent/api/routes/strategies.py            # PATCH/DELETE
src/finance_agent/api/routes/jobs.py                  # multi ids + strategy-screen
src/finance_agent/agents/nodes/apply_user_strategy.py # multi-version AND fit
src/finance_agent/agents/strategy_screen.py           # screen job runner
src/finance_agent/worker/tasks.py                     # branch on job_type
web/src/api.ts
web/src/App.tsx
tests/test_strategy_scan.py
tests/test_strategy_crud_delete.py
tests/test_strategy_screen_api.py
```

---

### Task 0: Land Strategy Registry MVP (if needed)

**Files:** existing uncommitted MVP paths under `src/finance_agent/strategies/`, `api/routes/strategies.py`, `alembic/versions/0002_strategies.py`, agents/web/tests as present.

- [ ] **Step 1: Check status**

```bash
git status -sb
pytest tests/test_strategy_dsl.py tests/test_strategies_api.py -q
```

Expected: MVP files present; 7 strategy tests pass (with providers unset if `.env` forces fake).

- [ ] **Step 2: Commit MVP only if uncommitted**

```bash
git add alembic/versions/0002_strategies.py src/finance_agent/strategies \
  src/finance_agent/api/routes/strategies.py src/finance_agent/api/schemas.py \
  src/finance_agent/api/routes/jobs.py src/finance_agent/api/main.py \
  src/finance_agent/db/models.py src/finance_agent/agents \
  web/src/api.ts web/src/App.tsx tests/test_strategy_dsl.py tests/test_strategies_api.py
git commit -m "$(cat <<'EOF'
feat: strategy registry MVP with NL draft and single-stock bind

EOF
)"
```

If already committed, skip.

---

### Task 1: Day-range entry scan (deterministic)

**Files:**
- Modify: `src/finance_agent/strategies/evaluate.py`
- Test: `tests/test_strategy_scan.py`

**Interfaces:**
- Produces:
  - `max_entry_lookback(rules_list: list[StrategyRules]) -> int`
  - `entries_passed(rules: StrategyRules, bars: list[dict]) -> tuple[bool, list[dict]]`  
    (`True` only if every entry clause status is `passed`; empty entry list → `True` with note)
  - `scan_strategies_in_range(rules_by_id: dict[str, StrategyRules], bars: list[dict], start: str, end: str) -> dict`  
    returns `{hit_dates: list[str], per_day: dict[str, dict], first_hit_notes: list[dict]}`  
    A day is a hit iff **all** strategy ids have `entries_passed` on bars truncated through that day.

- [ ] **Step 1: Write failing tests**

```python
# tests/test_strategy_scan.py
from finance_agent.strategies.dsl import RuleClause, StrategyRules
from finance_agent.strategies.evaluate import scan_strategies_in_range


def _bar(d: str, close: float) -> dict:
    return {"trade_date": d, "open": close, "high": close, "low": close, "close": close, "volume": 1.0}


def test_scan_and_hit_on_middle_day_only():
    # 5 days; MA2: day3 close above ma of day2-3
    bars = [
        _bar("2024-01-01", 10),
        _bar("2024-01-02", 10),
        _bar("2024-01-03", 12),  # above ma(10,12)=11
        _bar("2024-01-04", 9),   # below
        _bar("2024-01-05", 9),
    ]
    r1 = StrategyRules(
        entry=[RuleClause(id="e1", when="close_above_ma", params={"window": 2})],
        source_text="t",
    )
    r2 = StrategyRules(
        entry=[RuleClause(id="e1", when="always", params={})],
        source_text="t",
    )
    out = scan_strategies_in_range(
        {"v1": r1, "v2": r2}, bars, start="2024-01-02", end="2024-01-05"
    )
    assert "2024-01-03" in out["hit_dates"]
    assert "2024-01-04" not in out["hit_dates"]


def test_scan_and_fails_if_one_strategy_fails():
    bars = [_bar("2024-01-01", 10), _bar("2024-01-02", 12)]
    r_ok = StrategyRules(entry=[RuleClause(id="e1", when="always", params={})], source_text="t")
    r_fail = StrategyRules(
        entry=[RuleClause(id="e1", when="close_below_ma", params={"window": 2})],
        source_text="t",
    )
    out = scan_strategies_in_range(
        {"a": r_ok, "b": r_fail}, bars, start="2024-01-02", end="2024-01-02"
    )
    assert out["hit_dates"] == []
```

- [ ] **Step 2: Run tests — expect FAIL**

```bash
pytest tests/test_strategy_scan.py -v
```

Expected: import/attribute error for `scan_strategies_in_range`.

- [ ] **Step 3: Implement helpers in `evaluate.py`**

```python
def max_entry_lookback(rules_list: list[StrategyRules]) -> int:
    windows = [20]
    for rules in rules_list:
        for c in rules.entry:
            windows.append(int(c.params.get("window", 20)))
    return max(windows)


def entries_passed(rules: StrategyRules, bars: list[dict]) -> tuple[bool, list[dict]]:
    details = []
    ok = True
    if not rules.entry:
        return True, [{"note": "no entry clauses", "status": "passed"}]
    for c in rules.entry:
        status, note = _eval_clause(c, bars)
        details.append({"id": c.id, "when": c.when, "status": status, "note": note})
        if status != "passed":
            ok = False
    return ok, details


def scan_strategies_in_range(
    rules_by_id: dict[str, StrategyRules],
    bars: list[dict],
    start: str,
    end: str,
) -> dict:
    # index bars by date; for each trade_date in [start,end] present in bars:
    # truncate bars[:i+1], AND entries_passed across rules_by_id
    ...
```

- [ ] **Step 4: Run tests — expect PASS**

```bash
pytest tests/test_strategy_scan.py -v
```

- [ ] **Step 5: Commit**

```bash
git add src/finance_agent/strategies/evaluate.py tests/test_strategy_scan.py
git commit -m "feat: scan multi-strategy entry hits over a date range"
```

---

### Task 2: Universe listing + connect sample helper

**Files:**
- Create: `src/finance_agent/strategies/universe.py`
- Modify: `src/finance_agent/data/protocols.py`, `service.py`, `providers/fake.py`, `providers/baostock_market.py`
- Test: `tests/test_strategy_scan.py` (add cases) or `tests/test_universe.py`

**Interfaces:**
- `MarketDataProvider.list_a_share_universe(self, *, exclude_st: bool = True) -> list[str]`  # bare 6-digit codes
- `MarketDataProvider.list_connect_universe(self, *, exclude_st: bool = True) -> list[str]`
- `DataService` proxies both
- `normalize_tickers(raw: list[str]) -> list[str]`  # strip, take 6 digits, dedupe
- `CONNECT_SAMPLE_NOTE = "未指定股票池：已从沪股通与深股通标的中随机抽取 {n} 只进行筛选，结果不代表全市场。"`
- `sample_connect_universe(tickers: list[str], sample_size: int = 100) -> list[str]`  # `secrets.SystemRandom().sample`

Fake provider: return ≥100 distinct demo codes for connect; ≥120 for all_a (can be supersets).

- [ ] **Step 1: Failing test**

```python
def test_connect_sample_note_and_size():
    from finance_agent.strategies.universe import (
        CONNECT_SAMPLE_NOTE,
        sample_connect_universe,
    )
    pool = [f"{i:06d}" for i in range(200)]
    sampled = sample_connect_universe(pool, 100)
    assert len(sampled) == 100
    assert len(set(sampled)) == 100
    note = CONNECT_SAMPLE_NOTE.format(n=100)
    assert "随机抽取" in note and "沪股通" in note
```

- [ ] **Step 2: Implement `universe.py` + Fake lists + protocol/service**

Fake example:

```python
_FAKE_CONNECT = [f"{600000 + i:06d}" for i in range(80)] + [f"{1 + i:06d}" for i in range(80)]

class FakeMarketDataProvider:
    async def list_connect_universe(self, *, exclude_st: bool = True) -> list[str]:
        return list(_FAKE_CONNECT)

    async def list_a_share_universe(self, *, exclude_st: bool = True) -> list[str]:
        return list(_FAKE_CONNECT) + [f"{300000 + i:06d}" for i in range(40)]
```

BaoStock: use stock basic / 沪股通深股通 APIs available in baostock (e.g. query stock industry + SH/SZ connect lists if available); on failure raise clear error. Prefer wrapping sync calls the same way existing `get_bars` does.

- [ ] **Step 3: Tests pass + commit**

```bash
pytest tests/test_universe.py tests/test_strategy_scan.py -q
git add src/finance_agent/strategies/universe.py src/finance_agent/data \
  tests/test_universe.py
git commit -m "feat: list A-share and connect universes with random sample helper"
```

---

### Task 3: Strategy PATCH + DELETE (+ FK migration)

**Files:**
- Create: `alembic/versions/0003_strategy_delete_fks.py`
- Modify: `src/finance_agent/api/schemas.py`, `routes/strategies.py`
- Test: `tests/test_strategy_crud_delete.py`

**Interfaces:**
- `StrategyPatchRequest(name: str | None = None, description: str | None = None)`
- `PATCH /strategies/{id}` → `StrategyOut`
- `DELETE /strategies/{id}` → 204
- Before delete: `UPDATE jobs SET strategy_version_id = NULL WHERE strategy_version_id IN (versions of strategy)`; then delete versions; then strategy.  
  Migration 0003: `strategy_versions.strategy_id` ON DELETE CASCADE; `jobs.strategy_version_id` ON DELETE SET NULL (recreate FK).

- [ ] **Step 1: Failing API tests**

```python
async def test_patch_and_delete_strategy(client, factory):
    h = await _headers(factory)
    # create via POST /strategies with minimal rules_json
    ...
    r = await client.patch(f"/strategies/{sid}", headers=h, json={"name": "新名"})
    assert r.status_code == 200 and r.json()["name"] == "新名"
    # bind job to version then delete strategy
    r = await client.delete(f"/strategies/{sid}", headers=h)
    assert r.status_code == 204
    assert (await client.get(f"/strategies/{sid}", headers=h)).status_code == 404


async def test_cannot_delete_others_strategy(client, factory):
    ...
    assert r.status_code == 403
```

- [ ] **Step 2: Implement migration + routes**

```python
@router.patch("/{strategy_id}", response_model=StrategyOut)
async def patch_strategy(...):
    strat = await _owned_strategy(...)
    if body.name is not None:
        strat.name = body.name
    if body.description is not None:
        strat.description = body.description
    await session.commit()
    ...

@router.delete("/{strategy_id}", status_code=204)
async def delete_strategy(...):
    strat = await _owned_strategy(...)
    # null job FKs; delete versions; delete strategy
```

- [ ] **Step 3: `alembic upgrade head` + tests pass + commit**

```bash
alembic upgrade head
pytest tests/test_strategy_crud_delete.py -v
git add alembic/versions/0003_strategy_delete_fks.py \
  src/finance_agent/api/schemas.py src/finance_agent/api/routes/strategies.py \
  tests/test_strategy_crud_delete.py
git commit -m "feat: patch and delete strategies with safe job FK clearing"
```

---

### Task 4: Multi `strategy_version_ids` on single-stock + AND fit

**Files:**
- Modify: `src/finance_agent/api/schemas.py` (`SingleStockJobRequest`)
- Modify: `src/finance_agent/api/routes/jobs.py`
- Modify: `src/finance_agent/agents/nodes/apply_user_strategy.py`
- Modify: `src/finance_agent/strategies/evaluate.py` (`format_multi_fit_markdown` optional)
- Test: extend `tests/test_strategies_api.py`

**Interfaces:**
- Request: `strategy_version_ids: list[UUID] | None = None` plus legacy `strategy_version_id`
- Helper `def normalize_strategy_version_ids(ids, single) -> list[UUID]`
- `input_json["strategy_version_ids"] = [str,...]`; `Job.strategy_version_id = ids[0] if ids else None`
- `apply_user_strategy`: load all ids from `input_json`; for each evaluate fit on same bars; overall `and_ok` if every strategy has all entry clauses passed (use `entries_passed`); append per-strategy markdown sections

- [ ] **Step 1: Failing test — job accepts list and report has two sections**

Create two strategies (one `always` entry, one MA); post single-stock with both ids; assert report contains two version markers / AND summary.

- [ ] **Step 2: Implement normalize + apply multi**

```python
# jobs.py create_single_stock_job
ids = normalize_strategy_version_ids(body.strategy_version_ids, body.strategy_version_id)
for vid in ids:
    await _authorized_strategy_version(vid, user, session)
...
input_json={"query": body.query, "strategy_version_ids": [str(x) for x in ids]},
strategy_version_id=ids[0] if ids else None,
```

```python
# apply_user_strategy.py
ids = job.input_json.get("strategy_version_ids") or (
    [str(job.strategy_version_id)] if job.strategy_version_id else []
)
fits = []
for vid in ids:
    ver = await session.get(StrategyVersion, UUID(vid))
    ...
    fit = evaluate_strategy_fit(rules, bars)
    ok, _ = entries_passed(rules, bars)
    fits.append({"strategy_version_id": vid, "entry_and_ok": ok, "fit": fit})
strategy_fit = {"strategies": fits, "and_ok": all(f["entry_and_ok"] for f in fits)}
```

- [ ] **Step 3: Tests pass + commit**

```bash
pytest tests/test_strategies_api.py -v
git commit -m "feat: bind multiple strategy versions with AND fit on single-stock jobs"
```

---

### Task 5: `strategy_screen` job runner + API

**Files:**
- Create: `src/finance_agent/agents/strategy_screen.py`
- Modify: `src/finance_agent/worker/tasks.py`, `api/schemas.py`, `api/routes/jobs.py`
- Test: `tests/test_strategy_screen_api.py`

**Interfaces:**
- `StrategyScreenJobRequest`:
  - `strategy_version_ids: list[UUID]` (min_length=1)
  - `start: str`, `end: str` (ISO dates, `start <= end`)
  - `universe: Literal["connect_sample","custom","all_a"] | None = None`  # None → connect_sample
  - `tickers: list[str] | None = None`
  - `sample_size: int = Field(default=100, ge=1, le=500)`
- `POST /jobs/strategy-screen` → 202 `JobCreatedOut`
- `async def run_strategy_screen_job(job_id: UUID) -> None`
- Worker:

```python
async def run_job(ctx, job_id: str) -> None:
    async with async_session_factory() as session:
        job = await session.get(Job, UUID(job_id))
        jt = job.job_type if job else None
    if jt == "strategy_screen":
        await run_strategy_screen_job(UUID(job_id))
    else:
        await run_single_stock_job(UUID(job_id))
```

**Screen runner algorithm:**
1. Mark job `running`
2. Load + validate strategy versions → `rules_by_id`
3. Resolve universe:
   - `connect_sample`: `list_connect_universe` → `sample_connect_universe`; set `universe_note = CONNECT_SAMPLE_NOTE.format(n=len(sampled))`
   - `custom`: `normalize_tickers`; 400 at API if empty; cap 500
   - `all_a`: `list_a_share_universe(exclude_st=any(rules.universe_hints.exclude_st))`
4. `L = max_entry_lookback(...)`; fetch bars per ticker from `start - (L*3) days` calendar buffer to `end` via DataService/registry
5. `scan_strategies_in_range` per ticker; collect matches/errors; update `result_json.progress` periodically (every N tickers commit)
6. Persist `result_json` + `RunSnapshot` markdown (lead with `universe_note` if present); status `succeeded`/`failed`

**GET job summary** for screen:

```python
if job.job_type == "strategy_screen":
    summary = {
        "universe": result.get("universe"),
        "universe_note": result.get("universe_note"),
        "match_count": len(result.get("matches") or []),
        "scanned": result.get("scanned"),
        "progress": result.get("progress"),
    }
```

- [ ] **Step 1: Failing tests**

```python
async def test_screen_default_connect_sample_has_note(client, factory):
    # create strategy with entry always; POST /jobs/strategy-screen without universe
    ...
    assert job["status"] == "succeeded"
    # fetch report or result via get job — need result exposure
    # Assert universe_note contains 随机抽取


async def test_screen_custom_and_filters(client, factory):
    # custom tickers; strategy close_above_ma with crafted fake bars if needed
    ...
```

For fake bars currently only 2 days: either extend FakeMarketDataProvider to generate synthetic series from `start`/`end` when `ticker` starts with a test prefix, **or** use `always` entry so any bar day in range hits. Prefer `always` for API smoke; unit tests already cover MA scan.

- [ ] **Step 2: Implement runner + route + worker branch**

- [ ] **Step 3: Tests pass + commit**

```bash
pytest tests/test_strategy_screen_api.py -v
git commit -m "feat: async strategy-screen jobs with connect-sample default universe"
```

---

### Task 6: Web — multi-select, delete/rename, screening UI

**Files:**
- Modify: `web/src/api.ts`, `web/src/App.tsx`

**API client additions:**
- `patchStrategy`, `deleteStrategy`, `createStrategyVersion`
- `createSingleStockJob(..., strategyVersionIds?: string[])`
- `createStrategyScreenJob({ strategyVersionIds, start, end, universe?, tickers?, sampleSize? })`

**UI:**
- Strategy list: checkboxes; Delete selected; inline rename (patch name); keep NL draft → save / optional “升版” on selected strategy
- Analyze form: multi-select strategies (checkboxes), hint “需同时满足（AND）”
- New section 「策略选股」: multi-select, date inputs, radio universe default `connect_sample` labeled 「未指定（沪深股通随机100）」, custom textarea, `all_a`; on success poll job; show `universe_note` prominently; table of matches (`ticker`, `hit_dates`)

- [ ] **Step 1: Implement api.ts helpers**
- [ ] **Step 2: Wire App.tsx sections**
- [ ] **Step 3: `cd web && npm run build`**
- [ ] **Step 4: Commit**

```bash
git add web/src/api.ts web/src/App.tsx
git commit -m "feat: web multi-select strategies, delete/rename, and screening UI"
```

---

### Task 7: Acceptance sweep

**Files:** tests only if gaps found.

- [ ] **Step 1: Run focused suites**

```bash
unset DATA_PROVIDER_MARKET DATA_PROVIDER_FUNDAMENTALS DATA_PROVIDER_ANNOUNCEMENTS
pytest tests/test_strategy_dsl.py tests/test_strategy_scan.py tests/test_universe.py \
  tests/test_strategy_crud_delete.py tests/test_strategies_api.py \
  tests/test_strategy_screen_api.py -v
cd web && npm run build
```

Expected: all listed tests PASS; web build OK.

- [ ] **Step 2: Manual smoke (optional)**  
Login → save two strategies → screen with default universe → confirm note → delete one strategy → analyze with remaining multi-select.

- [ ] **Step 3: Final commit if test fixes needed**

```bash
git commit -m "test: acceptance coverage for strategy multiselect and screening"
```

---

## Spec coverage checklist

| Spec requirement | Task |
|------------------|------|
| Multi-select AND | 1, 4, 5, 6 |
| PATCH name/description | 3, 6 |
| DELETE + clear job FK | 3 |
| Immutable new versions for rule edits | existing + 6 UI升版 |
| strategy_screen async job | 5 |
| Date any-day hit + lookback | 1, 5 |
| custom / all_a / default connect_sample | 2, 5, 6 |
| universe_note disclosure | 2, 5, 6 |
| Fake universes for tests | 2, 5, 7 |
| Single-stock multi ids + legacy field | 4 |

## Out of scope (do not implement)

- Sync full-market HTTP scan
- ScreenRun sharding tables
- OR semantics / exit-based filters
- Company-name → ticker resolution
