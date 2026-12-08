# 管理员 LLM API 开支监测（设计）

日期：2026-12-08  
状态：已评审待实现  
前置：管理员系统（数据总览 / 用户活跃 / 策略选股 / 操作日志）；LLM 网关 `complete_json` + `llm_call_logs`

## 目标

1. 管理员能在后台看到 **估算 API 开支**（按日、模型、功能、用户）与 **DeepSeek 账户余额**。
2. **精确估算**：使用响应中的缓存命中/未命中 token，并按 DeepSeek 官方高峰/非高峰美元单价计价。
3. **数据总览**展示今日费用摘要 + 余额与低余额告警；**独立模块「API 开支」**展示明细拆分。
4. 补全漏记：无 `job_id` 的调用（如策略自然语言解析）也必须入账。

## 非目标

- 短信 / 邮件 / 钉钉等外部告警渠道（仅页面红标）。
- 对接 DeepSeek 官方按调用账单明细 API（目前无公开接口；估算账本 + 余额对账即可）。
- 多供应商统一网关（One API / OpenRouter）；当前仅 DeepSeek。
- 中国法定节假日表驱动的非高峰判定（首版按「工作日高峰窗口」规则；周末全天非高峰；节假日细化可后续加）。
- 向普通用户展示其本人费用或做按用户配额硬限制（可后续加）。

## 决策摘要

| 项 | 选择 |
|----|------|
| 架构 | 调用时落库 token + 当时算出的 `cost_usd`；另建余额快照表 |
| 计价精度 | 精确：`prompt_cache_hit/miss` + peak/off-peak |
| 币种 | 费用与余额展示均为 **USD**（与 DeepSeek 定价页一致）；余额 API 若返回 CNY 则原样展示并标注币种 |
| 低余额阈值 | `total_balance < 5.00`（同币种数值比较；配置项可改） |
| 管理员 UI | 总览摘要 + 独立「API 开支」模块 |
| 外部告警 | 不做；仅页面提示 |
| 余额刷新 | Worker 每小时拉一次；管理员可手动 refresh |

## 方案对比（已选）

| 方案 | 说明 | 结论 |
|------|------|------|
| A. 仅 SUM token，读时乘单价 | 改动小 | 单价变更会改写历史观感 |
| **B. 落库 cost_usd + 余额快照** | 历史稳定、可对账 | **采用** |
| C. 上 LLM 网关 | 多厂商友好 | 过重，不做 |

## 现状与缺口

- `llm_call_logs` 已有 `route/provider/model/prompt_tokens/completion_tokens`，由 `complete_json(..., job_id=...)` 写入。
- `job_id` 为非空 FK；`api/routes/strategies.py` 调用 `parse_strategy_nl(body.text)` **未传 job_id** → 策略 NL 解析费用漏记。
- 未持久化 `prompt_cache_hit_tokens` / `prompt_cache_miss_tokens`，也无 `user_id` / `feature` / `cost_usd`。
- 管理员 API/UI 无任何 LLM 费用或余额能力。

## 数据模型

### Migration `0011_llm_cost_monitoring`

**`llm_call_logs` 变更**

| 列 | 类型 | 说明 |
|----|------|------|
| `job_id` | UUID FK nullable | 改为可空，支持无 job 调用 |
| `user_id` | UUID FK users nullable, indexed | 直接归属；有 job 时从 `jobs.owner_user_id` 填充 |
| `feature` | String(64) nullable | 如 `单标分析` / `策略选股` / `策略回溯` |
| `prompt_cache_hit_tokens` | Integer default 0 | 来自 API usage |
| `prompt_cache_miss_tokens` | Integer default 0 | 来自 API usage；若缺失则用 `prompt_tokens - hit` |
| `cost_usd` | Numeric(12, 6) default 0 | 写入时按当时单价算死 |

**新表 `llm_balance_snapshots`**

| 列 | 类型 | 说明 |
|----|------|------|
| `id` | UUID PK | |
| `provider` | String(64) | 如 `api.deepseek.com` |
| `currency` | String(8) | `USD` / `CNY` |
| `total_balance` | Numeric(14, 4) | |
| `granted_balance` | Numeric(14, 4) | |
| `topped_up_balance` | Numeric(14, 4) | |
| `is_available` | Boolean | DeepSeek `is_available` |
| `raw_json` | JSONB | 原始响应，便于排障 |
| `created_at` | timestamptz | 快照时间 |

不回填历史 `cost_usd`（旧行保持 0）；UI 注明「精确费用自本功能上线后起计」。

## 计价规则

### 单价配置（Settings / 环境变量可覆盖）

以 DeepSeek 官方定价页（2026-12 核对，美元 / 1M tokens）为默认值：

| 模型 | 输入 cache hit peak / off-peak | 输入 cache miss peak / off-peak | 输出 peak / off-peak |
|------|--------------------------------|----------------------------------|---------------------|
| `deepseek-flash` | 0.006 / 0.003 | 0.30 / 0.15 | 1.20 / 0.60 |
| `deepseek-v4-pro` | 0.044 / 0.022 | 1.32 / 0.66 | 3.96 / 1.98 |

未知模型名：回退到 `deepseek-flash` 单价，并在日志打 warning。

### 高峰判定

- Peak：UTC 周一至周五 `01:00–04:00` 与 `06:00–10:00`（半开区间 `[start, end)`）。
- 其余时间（含周末全天）为 off-peak。
- 判定时刻：该次 API 响应落库时的 UTC `now`（与扣费时段近似一致即可）。

### 计算公式

```
cost_usd =
  hit   * input_hit_rate_per_1M   / 1e6
+ miss  * input_miss_rate_per_1M  / 1e6
+ out   * output_rate_per_1M      / 1e6
```

其中 `hit` / `miss` / `out` 为整数 token；结果写入 `Numeric(12,6)`。

## 网关与调用点改动

### `ChatCompletion` / `_parse`

增加 `prompt_cache_hit_tokens`、`prompt_cache_miss_tokens`（缺失时 miss=`prompt_tokens-hit`，hit 默认 0）。

### `complete_json`

签名扩展：

```python
async def complete_json(
    ...,
    job_id: UUID | None = None,
    user_id: UUID | None = None,
    feature: str | None = None,
)
```

- 有 `job_id` 时：查 job 补全 `user_id`（若调用方未传）。
- **只要 `job_id` 或 `user_id` 其一非空即写 `LlmCallLog`**（含校验失败的响应，与现行为一致）。
- 写入前调用 `estimate_cost_usd(model, hit, miss, completion, at=utc_now)`。

### 调用点

| 位置 | feature | 传参 |
|------|---------|------|
| `parse_intent` | `单标分析` | 现有 `job_id` |
| `fetch_and_report` | `单标分析` | 现有 `job_id` |
| `strategy_backtest` 评审 | `策略回溯` | 现有 `job_id` |
| `parse_strategy_nl` | `策略选股` | 路由传入 `user_id=current_user.id`；`job_id` 可空 |
| `strategies.py` draft 解析 | `策略选股` | **修复**：传 `user_id` |

`feature` 字符串与管理员活跃统计中的功能名对齐，便于对照。

## 余额拉取

### 客户端

`GET https://api.deepseek.com/user/balance`  
`Authorization: Bearer <llm_*_api_key>`（优先 `llm_lite_api_key`，否则 coder/reasoner 任一非空 key）。

成功则插入一条 `llm_balance_snapshots`。失败记 worker/API 日志，不抛垮任务。

### 调度

- ARQ cron：每小时整点（`timezone=Asia/Shanghai`），`timeout=60`。
- `POST /admin/stats/llm-balance/refresh`：同步拉一次并返回最新快照。

### 低余额

- 配置 `llm_balance_alert_usd: float = 5.0`。
- 当最新快照 `currency=="USD"` 且 `total_balance < threshold`，或 `is_available==false` 时，`low_balance=true`。
- 若最新快照为 CNY：仍展示余额与币种；`low_balance` 仅在 `is_available==false` 或（若未来配置了 CNY 阈值）时触发；首版 CNY 下只用 `is_available`，避免汇率误判。文档与 UI 说明优先使用 USD 余额账户。

## 管理员 API

均需 `require_admin`，`include_in_schema=False`。

### `GET /admin/stats/llm-cost?days=7|14|30`

返回：

- `currency: "USD"`
- `today_cost_usd` / `period_cost_usd`
- `today_prompt_tokens` / `today_completion_tokens` / `period_*`
- `daily: [{date, cost_usd, calls, prompt_tokens, completion_tokens}]`（上海日历日）
- `by_model: [{name, cost_usd, calls, ...}]`
- `by_feature: [...]`
- `by_user: [{user_id, username, cost_usd, calls}]`（排除 admin 账号，与活跃统计一致；top N 或全量分页首版 top 20）
- `pricing_note: str`（说明估算口径与上线起计）

### `GET /admin/stats/llm-balance?days=7`

返回：

- `latest: snapshot | null`
- `low_balance: bool`
- `alert_threshold_usd: float`
- `history: [{created_at, currency, total_balance, ...}]`（近 N 天快照）

### `POST /admin/stats/llm-balance/refresh`

拉 DeepSeek → 写快照 → 返回同 `latest` 结构。

### 数据总览扩展

`GET /admin/stats/overview` 增加可选嵌套字段 `llm_summary`：

- `today_cost_usd`
- `period_cost_usd`（与 overview 的 `days` 一致）
- `balance_total` / `balance_currency` / `low_balance`

避免前端多打一次请求；开支模块仍用专用接口拿全量拆分。

## 管理员 UI

### 数据总览

- 卡片：今日估算费用（USD）、近 N 日费用、当前余额。
- `low_balance` 时红色横幅：「DeepSeek 余额不足（低于 $5 或账户不可用），请及时充值。」

### 新导航「API 开支」

- 时间范围 7 / 14 / 30。
- 顶部 KPI：期间费用、调用次数、输入/输出 token、余额 + 刷新按钮。
- 图：每日费用折线/柱；余额历史折线（有数据时）。
- 表：按模型、按功能、按用户（费用降序）。
- 页脚说明：精确费用自本功能上线后；高峰/缓存规则；非官方账单。

样式延续现有 `admin.css` / `ad-*` 约定，不引入新设计语言。

## 错误处理

| 场景 | 行为 |
|------|------|
| DeepSeek balance 4xx/5xx / 超时 | refresh 返回 502 + 可读信息；cron 记日志跳过 |
| 无 API key | refresh 返回 503「未配置 LLM API key」；cron 跳过 |
| usage 缺 cache 字段 | hit=0，miss=prompt_tokens |
| 旧日志 cost_usd=0 | 聚合仍计入 calls/tokens；费用侧自然偏低，用 pricing_note 说明 |

## 测试

- 单价：给定 hit/miss/out + peak/off-peak 时刻 → 期望 `cost_usd`。
- 高峰判定：UTC 边界用例（含周末）。
- 网关：mock 响应带 cache 字段 → 日志行含 hit/miss/cost/user/feature；无 job 仅有 user_id 也能写入。
- strategies draft：传 user_id 后产生日志。
- 管理员 cost/balance API：种子日志 + 快照 → JSON 形状与排除 admin。
- balance client：httpx mock 200 / 402 / 超时。
- 前端：不强制 E2E；构建通过即可（与现有管理员改动一致）。

## 部署

- alembic `upgrade head`（0011）。
- rsync → web build → restart `finance-api` + `finance-worker`。
- 验证：管理员登录 → 总览见摘要；API 开支模块可打开；手动刷新余额（需服务器已配置有效 DeepSeek key）。

## 成功标准

1. 策略 NL 解析产生带 `user_id`/`feature`/`cost_usd` 的日志。
2. 管理员总览可见今日费用与余额告警态。
3. API 开支模块可按模型/功能/用户查看期间估算费用。
4. 手动刷新能写入余额快照；余额 &lt; $5（USD）或 `is_available=false` 时红标。
5. 现有测试套件 + 新增测试全部通过。
