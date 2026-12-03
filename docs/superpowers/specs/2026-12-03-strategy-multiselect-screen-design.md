# 策略多选、删改与策略选股（设计）

日期：2026-12-03  
状态：已评审待实现  
前置：策略 Registry MVP（NL → DSL、单策略绑定单标分析）

## 目标

1. 策略支持**多选**绑定：单标分析与选股均使用多个 `strategy_version_id`，**AND** 语义（全部满足才算契合/入选）。
2. 策略支持**删除**与**修改**（元数据 PATCH；规则通过不可变新版本）。
3. 新增**策略选股**：用户选定策略版本集合 + 日期区间 + 股票池范围，筛出在区间内曾满足全部策略进场条件的股票。

## 非目标

- 自动下单 / 目标仓位建议（仍仅 `reserved` 占位）。
- 选股结果一键批量深度分析（可后续接 single-stock job）。
- 策略版本内容原地修改（规则变更一律新 version）。
- 多空辩论、全市场漏斗之外的因子排序打分。

## 决策摘要

| 项 | 选择 |
|----|------|
| 多策略组合 | AND：同一评测日全部所选策略的 entry 均 `passed` |
| 日期条件 | `[start, end]` 内**任意交易日**命中即可入选；记录 `hit_dates` |
| 策略自带回看窗 | 按该命中日截面计算（如 MA20），不要求区间内每日成立 |
| 股票池 | 用户可选 `custom` / `all_a`；**未指定时默认** `connect_sample`（沪股通∪深股通随机 100 只，结果须披露） |
| 执行模型 | 复用 Job + ARQ 异步任务（`job_type=strategy_screen`） |
| 入选硬条件 | 仅 entry；exit/risk 写入说明，不决定入选 |

## 架构数据流

```mermaid
flowchart LR
  ui[Web UI]
  stratAPI[Strategies CRUD]
  jobAPI[Jobs API]
  worker[ARQ worker]
  eval[Day scan AND entry]
  data[DataService universe plus bars]

  ui --> stratAPI
  ui --> jobAPI
  jobAPI --> worker
  worker --> eval
  eval --> data
```

## 数据模型

### 策略删改

- `PATCH /strategies/{id}`：更新 `name`、`description`（仅 owner）。
- `DELETE /strategies/{id}`：删除 strategy 及其 versions（DB 级联或显式删除）。
  - 将仍引用这些 version 的 `jobs.strategy_version_id` **置空**（避免 FK 阻塞）。
  - Job 的 `input_json.strategy_version_ids` 历史字符串保留，便于审计；运行时不再解析已删版本。

### 多策略绑定（Job）

- 请求与 `input_json` 使用 `strategy_version_ids: UUID[]`。
- 兼容：若仅传旧字段 `strategy_version_id`，规范为单元素数组。
- 列 `jobs.strategy_version_id` **保留**：写入数组**首个** id（或空），供既有 FK/索引兼容；业务逻辑一律读 `input_json.strategy_version_ids`。
- 空数组 / 未传：行为与「未绑定策略」相同。

### 选股 Job

- `job_type = strategy_screen`
- `input_json`：

```json
{
  "strategy_version_ids": ["..."],
  "start": "2024-01-01",
  "end": "2024-03-31",
  "universe": "connect_sample",
  "tickers": null,
  "sample_size": 100
}
```

- `universe` 缺省或未传：视为 `connect_sample`。
- `universe=all_a` / `connect_sample` 时可不传 `tickers`（忽略若传入）。
- `result_json`：

```json
{
  "universe": "connect_sample",
  "universe_note": "未指定股票池：已从沪股通与深股通标的中随机抽取 100 只进行筛选，结果不代表全市场。",
  "sampled_tickers": ["600519", "000001"],
  "matches": [
    {
      "ticker": "600519",
      "hit_dates": ["2024-02-15"],
      "per_strategy": [{"strategy_version_id": "...", "notes": "..."}]
    }
  ],
  "scanned": 100,
  "errors": [{"ticker": "999999", "error": "no bars"}],
  "progress": {"done": 100, "total": 100}
}
```

- `universe_note`：凡 `connect_sample`（含默认）**必须**非空，Web/报告原文展示；`custom`/`all_a` 可为 null 或简短说明。
- 无需新表；`RunSnapshot` 报告开头同样写入该披露句。

## 评测语义

### 按日扫描

1. 解析全部所选 `StrategyRules`，取 entry 相关最大 lookback `L`（如 MA `window`）。
2. 对候选 ticker 拉取 bars：`[start - L calendar buffer, end]`（实现可用交易日不足时的 unknown 处理）。
3. 对 `[start, end]` 内每个有 bar 的交易日 `d`：
   - 用 `bars` 截断到 `d`（含）作为截面；
   - 对每个策略版本仅评估 **entry** 条款（复用/扩展现有 `evaluate`）；
   - 全部策略当日所有可计算 entry 均为 `passed` → `d` 记入 `hit_dates`。
4. `hit_dates` 非空 → 入选。

### 边界

- `unknown`（数据不足）：该日不构成命中。
- `always`：视为 passed。
- `unparsed_clauses`：不参与判定，结果 notes 标明。
- exit / risk：附带摘要，不参与入选 AND。
- 多策略：必须在**同一日**同时满足（不是「区间内分别满足」）。

## 股票池

| universe | 行为 |
|----------|------|
| `connect_sample`（**默认**） | 拉取沪股通 ∪ 深股通成分，**随机抽取** `sample_size`（默认 **100**，上限 500）只；写入 `sampled_tickers` + 强制 `universe_note` 披露「随机抽样、非全市场」 |
| `custom` | 必填非空 `tickers`；规范化为 6 位 A 股代码；单次上限 **500**；非法/无数据记入 `errors`，不中断整 job |
| `all_a` | `DataService.list_a_share_universe(exclude_st=...)`；`exclude_st` 取所选策略 `universe_hints` 的并集偏好（任一对 ST 排除则排除） |

解析规则：请求省略 `universe`、或传空 → `connect_sample`。Web 默认选中「未指定（沪深股通随机 100）」并在提交前提示。

Provider：

- BaoStock / AkShare：`list_a_share_universe`；另实现 `list_connect_universe()`（沪股通+深股通，去重）。抽样用可复现可选 `seed`（MVP 可不暴露 API，内部 `secrets.SystemRandom` 即可）。
- Fake：沪深股通与全市均返回固定演示列表；`connect_sample` 从演示列表抽 ≤100 只，保证无外网可测默认路径。

全市任务可能耗时长；worker 批处理；至少保证最终完整 `result_json`；MVP 写入最终 `progress`，轮询期可更新 `progress`（尽力而为）。

## API

### Strategies

| 方法 | 路径 | 说明 |
|------|------|------|
| PATCH | `/strategies/{id}` | `name?`, `description?` |
| DELETE | `/strategies/{id}` | 204，级联版本，清空 job FK |

其余 draft/create/versions/list/get 不变。

### Jobs

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/jobs/single-stock` | 增加 `strategy_version_ids?`；兼容 `strategy_version_id` |
| POST | `/jobs/strategy-screen` | 选股；校验归属、日期、宇宙 |
| GET | `/jobs/{id}` | 含 `result_json`（选股命中） |
| GET | `/jobs/{id}/report` | 单标报告或选股命中 markdown |

归属：每个 `strategy_version_id` 必须属于当前用户（或 admin）。

## Worker / 代码落点

- [`src/finance_agent/worker/`](src/finance_agent/worker/)：`run_job` 按 `job_type` 分支。
- [`src/finance_agent/strategies/evaluate.py`](src/finance_agent/strategies/evaluate.py)：新增 `evaluate_entries_as_of`、`scan_strategies_in_range`。
- [`src/finance_agent/data/`](src/finance_agent/data/)：协议与各 provider 增加 `list_a_share_universe`、`list_connect_universe`。
- 单标图：`apply_user_strategy` 改为加载多个版本，AND 汇总契合度章节。

## Web

- 策略列表：多选勾选、删除、改名、NL 解析后升版。
- 单标分析：策略多选 + AND 提示。
- 「策略选股」：多选策略、起止日期、宇宙三选一——**默认「未指定（沪深股通随机 100）」** / 自定义 textarea / 全市 A 股；结果区**置顶展示** `universe_note`；表格展示 ticker / hit_dates。

## 测试

- PATCH/DELETE 归属、级联、job FK 置空。
- 多策略 AND：两策略同日双过入选；仅一过不入选。
- 区间扫描：仅中间某日命中可断言。
- `custom` 选股 API + fake bars。
- 默认/`connect_sample`：结果含 `universe_note` 与长度 ≤100 的 `sampled_tickers`（fake）。
- `all_a` + fake 演示宇宙走通。
- 单标 `strategy_version_ids` 兼容旧单字段。

## 明确不做（本迭代）

- 同步阻塞全市扫描 HTTP。
- 独立 ScreenRun 分片编排表。
- 选股 OR 语义、按 exit 过滤持仓模拟。
- 公司名 → 代码解析。
