# 涨停聚焦（连板天梯）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a hub module「涨停聚焦」with a 连板天梯 grid (dates × 板数), auto-ingest A-share limit-up ladder data, per-cell notes (stock+date+board) with a green-dot indicator, and keep a strategy-screen stock group「连板股」synced to every ticker currently on the ladder.

**Architecture:** Shared ladder cache in Postgres (AkShare Eastmoney 涨停股池 → normalize to date/ticker/board). Owner-scoped notes. On refresh/open, rebuild the owner's「连板股」`StockGroup.tickers`. Frontend hub view renders a ladder matrix like the reference screenshot (not OCR).

**Tech Stack:** Python 3.11+, FastAPI, SQLAlchemy/Alembic, AkShare (`stock_zt_pool_em`), existing `StockGroup` + auth, React+Vite console, pytest.

## Clarifications (locked)

| Question | Decision |
| --- | --- |
| Data source | **A** — Auto-fetch via AkShare `stock_zt_pool_em(date)`; field `连板数` = board count; refresh on open when stale + manual button |
| Notes granularity | **B** — Per cell: `(owner, trade_date, ticker)` with denormalized `board_count`; green dot when note non-empty |
| Market scope | Use Eastmoney 涨停股池 as-is (主板/创业/科创 included; rare ST only if EM lists them) |
| Window | Default **15** trading days back from latest available zt-pool day; columns = board levels **1 … max** in window (cap display at 12; overflow bucket `12+` if needed) |
|「连板股」sync | After each successful ladder load/refresh for a user: upsert group name exact `连板股` (create if missing); set `tickers` = sorted unique codes in the current window |
| Stale rule | Cache per `trade_date`; re-fetch a date if missing or `fetched_at` older than 6 hours **and** date is the latest trading day; historical dates immutable once fetched non-empty |
| Failures | Empty EM response for a date → keep prior rows if any, else mark day empty; surface toast/banner on refresh failure |

## Global Constraints

- Ladder market data is **shared** (not per-user); notes are **owner-isolated** (403 on others' notes)
- No live trading; module is research/UI + stock-group feed only
- Tickers stored as bare 6-digit codes (same convention as stock groups)
- Do not block API on multi-day backfill: sync endpoint may fetch missing days sequentially with a hard timeout budget; worker optional later
- Fake/offline tests must not require network: provide a fixture provider or monkeypatch ingest

## File Structure (delta)

```text
alembic/versions/0007_limit_up_focus.py
src/finance_agent/db/models.py                    # LimitUpEntry, LimitUpNote
src/finance_agent/limit_up/__init__.py
src/finance_agent/limit_up/ingest.py              # AkShare fetch + normalize + upsert
src/finance_agent/limit_up/ladder.py              # build matrix + sync 连板股 group
src/finance_agent/api/schemas.py                  # ladder + note schemas
src/finance_agent/api/routes/limit_up.py          # GET ladder, POST refresh, note CRUD
src/finance_agent/api/main.py                     # include router
web/src/api.ts                                    # client helpers
web/src/App.tsx                                   # hub entry + LimitUpFocus view
web/src/styles.css                                # ladder grid styles
tests/test_limit_up_ingest.py
tests/test_limit_up_api.py
```

## Data model

**`limit_up_entries`** (shared)

| Column | Type | Notes |
| --- | --- | --- |
| id | UUID PK | |
| trade_date | Date | indexed |
| ticker | String(16) | bare 6-digit |
| name | String(64) | |
| board_count | Integer | ≥1 |
| industry | String(64) | optional |
| raw_json | JSONB | optional slim row extras |
| fetched_at | timestamptz | |
| Unique | `(trade_date, ticker)` | one board level per stock per day |

**`limit_up_notes`** (per owner)

| Column | Type | Notes |
| --- | --- | --- |
| id | UUID PK | |
| owner_user_id | UUID FK users | |
| trade_date | Date | |
| ticker | String(16) | |
| board_count | Integer | denormalized for cell key |
| note_text | Text | trimmed; empty string deletes or treated as no-note |
| updated_at | timestamptz | |
| Unique | `(owner_user_id, trade_date, ticker)` | |

## API

- `GET /limit-up/ladder?days=15` — auth required  
  Returns `{ as_of, days: [{date, entries: [{ticker,name,board_count,industry,has_note}]}], max_board, group_id?, synced_tickers }`  
  Side effect (lightweight): ensure「连板股」group exists and tickers match current window (idempotent).

- `POST /limit-up/refresh` — auth required  
  Body optional `{ days?: number }`. Ingest missing/stale dates then return same shape as GET.

- `PUT /limit-up/notes` — `{ trade_date, ticker, board_count, note_text }` → upsert; empty `note_text` deletes note.

- `GET /limit-up/notes?trade_date=&ticker=` — optional helper for editor preload.

## UI (hub)

- New `AppView = 'limit_up'`
- Hub card: title「涨停聚焦」, desc「连板天梯 · 格子备注 · 同步连板股」
- Layout: header (as_of + 刷新) → horizontal dates (newest left or right — match screenshot: **dates as columns left→right older→newer or as in shot**) → rows = 板数 descending (高位板 on top) → cells = stock name chips; green dot if `has_note`
- Click cell → side panel/modal: ticker, date, 几板, textarea, 保存
- Footer hint: 「已同步到股票组『连板股』(N)」 linking conceptually to screen custom universe

Reference: user-provided screenshot (dates × 连板数 ladder with stock names in cells).

---

### Task 1: Migration + models

**Files:**
- Create: `alembic/versions/0007_limit_up_focus.py`
- Modify: `src/finance_agent/db/models.py`

- [x] **Step 1: Add SQLAlchemy models** `LimitUpEntry`, `LimitUpNote` with uniques above.

- [x] **Step 2: Alembic 0007** create both tables + indexes.

- [x] **Step 3: Apply migration**

```bash
alembic upgrade head
```

Expected: head = `0007_limit_up_focus`.

---

### Task 2: Ingest + ladder builder + 连板股 sync

**Files:**
- Create: `src/finance_agent/limit_up/ingest.py`, `ladder.py`, `__init__.py`

- [x] **Step 1: `fetch_zt_pool(date: date) -> list[dict]`** wrapping `ak.stock_zt_pool_em`; map 代码/名称/连板数/所属行业; normalize ticker to 6 digits; skip invalid.

- [x] **Step 2: `upsert_entries(session, trade_date, rows)`** replace-or-upsert for that date.

- [x] **Step 3: `ensure_window(session, days=15, force_latest=False)`** determine trading dates by walking calendar days backward calling fetch until `days` non-empty-or-attempted dates collected (skip obvious weekends; accept empty weekday as empty session).

- [x] **Step 4: `build_ladder(session, owner_id, days=15)`** query entries + note existence → matrix DTO.

- [x] **Step 5: `sync_lianban_group(session, owner_id, tickers: list[str]) -> StockGroup`** upsert name=`连板股`.

- [x] **Step 6: Unit test ingest normalize + ladder shape with fixtures (no network).

```bash
pytest tests/test_limit_up_ingest.py -q
```

---

### Task 3: API routes

**Files:**
- Create: `src/finance_agent/api/routes/limit_up.py`
- Modify: `src/finance_agent/api/schemas.py`, `src/finance_agent/api/main.py`

- [x] **Step 1: Schemas** for ladder response, refresh body, note upsert.

- [x] **Step 2: Routes** GET ladder / POST refresh / PUT notes with `get_current_user`.

- [x] **Step 3: API tests** with DB fixture + monkeypatched ingest.

```bash
pytest tests/test_limit_up_api.py -q
```

---

### Task 4: Frontend hub module

**Files:**
- Modify: `web/src/api.ts`, `web/src/App.tsx`, `web/src/styles.css`

- [x] **Step 1: API client** `fetchLimitUpLadder`, `refreshLimitUp`, `upsertLimitUpNote`.

- [x] **Step 2: Hub entry + `limit_up` view** with ladder table, refresh, note editor, green-dot CSS.

- [x] **Step 3: Build**

```bash
cd web && npm run build
```

Expected: build succeeds.

---

### Task 5: End-to-end smoke

- [x] **Step 1: Restart API if needed; open Vite; login; open 涨停聚焦.**

- [ ] **Step 2: Refresh** — cells populate or empty-state with error banner if EM blocked.

- [ ] **Step 3: Add note** — green dot appears; reload persists.

- [ ] **Step 4: Screen page** — custom universe shows group「连板股」with synced tickers.

- [x] **Step 5: Full pytest subset**

```bash
pytest tests/test_limit_up_ingest.py tests/test_limit_up_api.py -q
```

---

## Acceptance

1. Hub shows「涨停聚焦」; ladder dates × 板数 with stock names.
2. Data auto-loads from AkShare path (refresh works when EM reachable).
3. Cell note save/load; green dot only when note non-empty.
4. Stock group「连板股」exists for user and matches ladder tickers after load/refresh.
5. Tests pass without live network.

## Out of scope (this plan)

- Intraday streaming / 炸板 pool / 跌停
- Multi-user shared notes
- OCR from screenshots
- ARQ scheduled daily job (manual + on-open refresh is enough for v1)
