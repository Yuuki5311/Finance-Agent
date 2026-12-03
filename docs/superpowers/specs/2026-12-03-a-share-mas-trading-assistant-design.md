# A 股交易策略与智能选股 MAS 系统设计规格

**日期：** 2026-12-03  
**状态：** Approved — implementation plan in progress  
**范围：** 云端 LLM + 本地/自托管确定性量化服务；不部署本地大模型

---

## 1. 目标与非目标

### 1.1 目标

建设一套面向 **A 股**、可自托管、支持小团队（≤10 人）的 **多 Agent（MAS）选股与策略研究系统**，交付路径递进为：

1. **智能选股助手** — 自然语言条件 → 候选池 + 有据可查的分析报告  
2. **策略研究工作台** — 用户策略版本 + Agent 分析 → 回测、归因与策略迭代  
3. **模拟盘助手** — 日频/盘后信号 → Paper Trading 与复盘（多设备可用）

核心原则：

- **职责隔离：** 云端 LLM 负责意图解析、多空辩论、研报/公告理解、策略补丁建议；确定性代码负责行情/财务拉取、因子与指标、回测统计、仓位与风控执行。  
- **防幻觉与可审计：** 价格、财务与回测数字必须来自工具返回，并附带来源、时间戳与口径；每次决策保留输入快照、工具调用与输出依据。  
- **默认风控护栏：** 先回测与模拟盘；实盘不在本期；策略升版与模拟调仓需人工确认。  
- **用户策略一等公民：** 策略以版本化对象进入流水线，可与 Agent 观点统一回测与迭代。

### 1.2 非目标（本期不做）

- 实盘券商通道与真实资金下单  
- 机构级严格 Point-in-Time 全量历史（免费源阶段仅做可披露的近似，并预留付费源替换）  
- 全量研报/社交媒体知识库作为硬依赖  
- 原生移动 App  
- 微服务拆分（行情/Agent/回测分服务部署）  
- 本地部署大模型推理

---

## 2. 已锁定决策

| 项 | 决策 |
|----|------|
| 市场 | A 股（沪深） |
| 产品递进 | 选股 → 回测研究 → 模拟盘 |
| 数据 | MVP 免费源（BaoStock 主 / AKShare 备）；**必须**可替换接口，后续切 Tushare 等付费源 |
| 交互 | 自托管 **FastAPI + Web**；预留飞书/企微 Bot |
| 编排 | **LangGraph** + **Strategy Registry** |
| LLM | 多厂商统一 **LLM Gateway**，按 `lite` / `reasoner` / `coder` 分层 |
| 用户 | 小团队 ≤10，策略按用户隔离 |
| 部署形态 | **方案 2：FastAPI 网关 + 异步 Worker（Redis 队列）+ Postgres** |
| 开源参照 | TradingAgents（分析/辩论图）+ ai-hedge-fund（Signal / advance / 账本）|

---

## 3. 系统架构

### 3.1 总体形态

```text
[Web 控制台] ──┐
[未来 Bot]   ──┼── HTTPS + Auth ──► FastAPI Gateway
               │                      · 用户 / 鉴权
               │                      · Strategy Registry CRUD
               │                      · 创建 Job / 查状态 / 拉报告
               │                      · 模拟盘 halt/resume
               │                            │ enqueue
               │                            ▼
               │                     Redis Queue
               │                            │
               │                            ▼
               │                     Worker(s)
               │                      · LangGraph 选股/研究图
               │                      · LLM Gateway
               │                      · DataService (Provider 适配)
               │                      · 回测引擎
               │                      · advance() 会话引擎（回测/模拟盘）
               │                            │
               │                            ▼
               └──────────────────► Postgres
                                    · users / jobs / snapshots
                                    · strategies / versions
                                    · tool_call_logs / llm_call_logs
                                    · backtest_results
                                    · paper ledgers
```

### 3.2 请求数据流（选股 + 可选回测）

1. 用户提交自然语言偏好，并可选绑定 `strategy_version_id`。  
2. FastAPI 鉴权 → 校验策略归属 → 写 `jobs` → 返回 `job_id`。  
3. Worker 初始化 LangGraph state（`user_id`、策略版本、审计上下文）。  
4. **硬规则初筛**（确定性）缩小宇宙。  
5. **应用用户策略**（确定性编译/过滤/打分；必要时 `coder` 仅生成受控 DSL 补丁草案）。  
6. 多视角 Analyst 子图产出**结构化报告**；数值仅来自工具。  
7. **有界**多空辩论 → Research Manager 裁决 → 聚合为 `Signal[]`。  
8. 可选风险辩论；随后 **确定性风控硬门禁**（Agent 不可覆盖）。  
9. 若需回测：同一套评估逻辑入库；迭代走「归因 → draft patch → human_gate → 新版本 → 再回测」。  
10. Web 按 `job_id` 展示报告；完整 state 写入 `run_snapshots`。

### 3.3 边界原则

- FastAPI 只做轻量同步 API；分析/回测/辩论一律进 Worker。  
- LLM **禁止**无工具依据输出具体价或财务数字；前端数字须关联 `tool_call_id` 或报告 `sources[]`。  
- 业务代码不得直接 `import akshare` / `baostock` / `tushare`；只依赖 `DataService` / Provider 接口。  
- 回测与模拟盘共用 **`advance` 会话语义**（见 §5），禁止另写一套「模拟盘脚本」。

---

## 4. 模块设计

### 4.1 Strategy Registry

- `strategies`：名称、描述、`owner_user_id`、`visibility`（MVP：`private`；预留 `shared`）。  
- `strategy_versions`：**不可变**版本；含参数 JSON、规则 DSL / 引用的 Alpha 组合、changelog、创建者。  
- Job 只绑定 `strategy_version_id`，保证复盘可复现。  
- Agent **不得改写已发布版本**；迭代只产生 `draft_patch`，人工确认后生成 `vN+1`。

### 4.2 LangGraph 选股/研究流水线（借鉴 TradingAgents）

| 节点 | 类型 | 职责 |
|------|------|------|
| `parse_intent` | lite LLM | NL → 结构化意图；可选 **Plan mode**（先出计划再跑） |
| `hard_screen` | 确定性 | 流动性、市值、上市时长、ST/停牌等 |
| `apply_user_strategy` | 确定性 | 应用绑定的策略版本 |
| `fundamental_view` / `news_view` / `technical_view` | reasoner + tools | 子图隔离工具历史；只回写报告字段；tool round 上限 |
| `bull_bear_debate` | reasoner | **有界轮次**（如各 1–2 轮）；状态写入 `investment_debate_state` |
| `research_manager` | reasoner | 裁决辩论 → 结构化投资计划 |
| `signal_aggregate` | 确定性 + 可选 LLM 叙述 | 输出统一 `Signal[]` |
| `risk_debate` | reasoner（可选） | 激进/中性/保守有界讨论 |
| `risk_hard_gates` | **确定性** | 单标/行业/总仓位等硬限制，不可被 LLM 覆盖 |
| `backtest` | 确定性 | 回测引擎 |
| `attribute_and_propose` | reasoner/coder | 归因 + draft patch |
| `human_gate` | interrupt | 策略升版 / 模拟调仓确认 |
| `persist_report` | 确定性 | 快照、引用列表、报告落库 |

**通信协议：** 节点之间以结构化报告字段为主；仅辩论阶段使用短自然语言，且辩论历史作为 state 中的结构化条目存储，避免长对话「传话筒效应」。

### 4.3 Signal / AlphaModel 契约（借鉴 ai-hedge-fund）

统一出口，使「用户量化策略」与「LLM 分析员」可组合、可回测：

```text
AlphaModel.predict(as_of, universe, context) -> list[Signal]

Signal:
  model_name: str
  ticker: str          # 规范：600000.SH / 000001.SZ（内部统一，展示可映射）
  date: str            # as-of YYYY-MM-DD
  value: float         # conviction ∈ [-1, 1]
  reasoning: str | None
  components: dict[str, float]
  metadata: dict
  horizon_days: int | None
  sources: list[SourceRef]  # 强制引用（相对原项目增强）
```

- Quant 策略与 LLM Agent 实现同一接口。  
- Portfolio construction 对 `Signal[]` 做确定性加权/约束，再经 `risk_hard_gates`。

### 4.4 交易引擎 `advance`（借鉴 ai-hedge-fund，Phase 3–4）

单一动词，三种模式只换时钟、经纪商与状态存储：

```text
BACKTEST = 历史时钟 + SimBroker + 内存/结果表
PAPER    = 实时钟   + PaperBroker + 追加写账本
LIVE     = 实时钟   + RealBroker  + 账本   （明确延期）
```

单会话步骤：

1. `reconcile` — 账本与经纪商持仓一致，不一致则报错并 halt，不自动修补  
2. `execute` — 执行**上一会话**挂起的目标仓位（**T 决策、T+1 成交**）  
3. `mark` — 按当日收盘估值 NAV  
4. `assess`（调仓日）— PIT/近似数据 → Signals → 组合 → 风控 → 新目标权重  
5. `record` — 追加 `SessionRecord`（建议 hash-chain）

配套：`kill_switch`（halt/resume）；回测与模拟盘共用交易成本模型（佣金 + 滑点假设）。

### 4.5 数据与工具层

#### 4.5.1 Provider 可替换接口（硬性要求）

```text
DataService
  ├─ MarketDataProvider    # K 线、复权、停牌
  ├─ FundamentalProvider   # 财报、估值
  ├─ ReferenceProvider     # 股票列表、ST、退市、行业、上市日
  └─ AnnouncementProvider  # 公告（MVP）；新闻为可选插件
```

配置示例：`DATA_PROVIDER=baostock|akshare|tushare`（可按域拆分，如行情 BaoStock、财务后续 Tushare）。

统一返回元数据：`as_of`、`source`、`adjust`（`qfq`/`hfq`/`none`）、`fetched_at`、`pit_compliant`、`pit_approx`。

#### 4.5.2 MVP 免费源策略

| 数据 | 源 | 说明 |
|------|-----|------|
| 日 K / 复权 | BaoStock 主，AKShare 备 | 缓存按 symbol+trade_date+adjust |
| 股票池 / 状态 | BaoStock + AKShare | 每日同步参考表 |
| 财务 / 估值 | AKShare | 口径杂，必须标 source |
| 公告 | AKShare（可用则用） | 失败则报告标注源不可用 |
| 分钟/实时 | 不做 | 日频 + 盘后 |

共享行情缓存；按用户隔离的是策略与 Job，不是全市场行情副本。

#### 4.5.3 PIT 务实近似（免费源）

1. 行情仅用 `trade_date <= as_of`。  
2. 财报优先披露日；缺失则报告期 + 保守滞后（如季报 +45 天），并标 `pit_approx=true`。  
3. ST/退市尽量用状态历史；无历史则回测警告前视偏差。  
4. 切换 Tushare 后优先改善财务与披露日；**上层接口不变**。

#### 4.5.4 标准工具

`get_bars`、`get_fundamentals`、`search_announcements`、`run_factors`、`run_backtest` 等；全部写入 `tool_call_logs`。

### 4.6 LLM Gateway

- 路由：`lite`（意图/抽取）、`reasoner`（辩论/归因）、`coder`（DSL/补丁翻译）。  
- 统一重试、超时、Token/费用按 `user_id`/`job_id` 记账、JSON Schema 校验。  
- 降级不得跳过工具去编造数字。  
- 多厂商 Key 存服务端环境/密钥管理，不进客户端。

### 4.7 报告与引用（借鉴 TradingAgents Sources）

- 正文关键数字标记 `[n]`。  
- 文末 `sources[]`：`tool`、参数摘要、`source`、`as_of`、`tool_call_id`。  
- 导出 Markdown/PDF 时保留引用（Web 优先；CLI 导出可二期）。

---

## 5. 数据模型与鉴权（摘要）

**用户：** `users`（`admin`/`member`）、Session 或 API Token（Web 与未来 Bot 共用）。  
**策略：** `strategies`、`strategy_versions`（不可变）。  
**任务审计：** `jobs`、`run_snapshots`、`tool_call_logs`、`llm_call_logs`、`backtest_results`。  
**模拟盘：** paper fund 元数据、append-only `session_records`（建议 prev_hash）、`kill_switch` 状态。  

鉴权：写操作需登录；策略默认仅 owner 可读写；admin 可只读全局 Job 排障。跨用户策略内容不得注入其他用户的 LLM 上下文。

---

## 6. 分阶段交付与验收

> 按里程碑验收，不按「第 N 周必须做完」卡死。一人全职可粗估每 Phase 约 2–3 周。

### Phase 0 — 骨架与契约

- 单仓、配置、Postgres/Redis、FastAPI 健康检查、Worker 空任务、LLM Gateway 打通。  
- `DataProvider` 抽象 + BaoStock/AKShare 日线 + 缓存。  
- **验收：** 切换 Provider 配置不改业务代码；工具调用写入 `tool_call_logs`。

### Phase 1 — 单标分析闭环

- 单票 Graph：意图 → 拉数 → 带引用的结构化报告。  
- Web 登录、提交 Job、查看报告；用户表与鉴权。  
- **验收：** 报告数字可追溯到 `tool_call_id`；无工具结果不得出现具体价/财务数。

### Phase 2 — 漏斗选股 + 用户策略

- 硬过滤 → 用户策略版本 → 多视角 + 有界多空 → 风控列表。  
- Strategy Registry CRUD；成员策略隔离。  
- **验收：** NL 选股出候选池；Job 复现绑定的 `strategy_version_id`；跨用户不可见私有策略。

### Phase 3 — 回测与归因迭代

- 回测（佣金/滑点/ST 近似）、`Signal` 聚合、归因、`draft_patch` → `human_gate` → 新版本 → 再回测。  
- 固定评测集。  
- **验收：** 评测集跑通；报告披露 `pit_approx`；补丁不覆盖旧版本。

### Phase 4 — 模拟盘 + 可观测 + 多设备

- `advance` + PaperBroker；日频/盘后调度；kill switch；Token/工具成功率监控。  
- VPS/NAS 部署文档；飞书/企微 Bot 适配器可后置。  
- **验收：** 多设备经同一 API 使用；模拟调仓需确认；仍无实盘。

---

## 7. 开源项目对照与取舍

### 7.1 TradingAgents（TauricResearch）

**借鉴：** Analyst 并行结构化报告；Bull/Bear 有界辩论；Research Manager；风险多视角；LangGraph 子图隔离；quick/deep 模型；Sources 引用；Plan mode；Markdown agents/skills 扩展（二期）。  

**不照搬：** 默认美股/Tauric 数据栈；把成交完全交给叙事链路而不经确定性风控；开放式无限轮辩论。

### 7.2 ai-hedge-fund（virattt）

**借鉴：** `AlphaModel → Signal`；Strategy/Mandate 组合；`advance` 单路径回测/模拟盘；T 决策 T+1 成交；追加写账本；kill switch；LLM 不碰下单；可插拔 DataClient；策略自研需验证门 + 人工晋升。  

**不照搬：** Financial Datasets 美股源；名人投资者人设作为核心产品；LIVE 经纪商（延期）。

### 7.3 相对用户初稿的主要纠正

1. 时间表改为里程碑，并把 **Provider 接口 + 审计表** 前移到 Phase 0。  
2. 用户策略必须版本化进 Registry，不能只塞进 Prompt。  
3. 多空辩论必须有界且结构化落库。  
4. 模拟盘与回测必须共码（`advance`），禁止分叉实现。  
5. 免费源诚实标注 `pit_approx`，同时预留付费源替换接口。  
6. 新闻/研报不作 MVP 硬依赖；先公告。  
7. 多设备 = 自托管 API 优先，而非先做 App。

---

## 8. 风险清单与缓解

| 风险 | 缓解 |
|------|------|
| 数据幻觉 | 强制工具返回 + sources；无依据禁止报数 |
| 回测失真 / 未来函数 | as_of 约束、费用模型、`pit_approx` 披露、分时段验证 |
| 免费源不稳定 | 缓存、限流、双源 fallback、接口可切 Tushare |
| API 限流与成本 | 多厂商 Gateway、先硬过滤再 LLM、结果缓存、Plan mode |
| 过拟合与策略自嗨 | 评测集、人工门禁、后续可加 CPCV/PBO 类验证门 |
| 小团队数据串扰 | owner 隔离、LLM 上下文不注入他户策略 |
| 合规与误用 | 产品声明「研究/教育、非投资建议」；实盘默认关闭 |

---

## 9. 建议技术栈（实现期可微调）

| 层 | 建议 |
|----|------|
| API | Python 3.11+、FastAPI |
| Worker | Redis + ARQ 或 Celery/Dramatiq |
| 编排 | LangGraph |
| DB | PostgreSQL |
| 前端 | React + Vite（Web 控制台）；Bot 后期薄客户端 |
| 数据 | BaoStock、AKShare → Tushare Provider |
| 回测 | 自研薄引擎或成熟库（如 vectorbt / 自研事件驱动），须支持费用与 T+1 语义 |
| 部署 | Docker Compose（API + Worker + Postgres + Redis）；单机 VPS/NAS |

---

## 10. 成功标准（全局）

给定选股偏好或策略调整指令，系统能稳定完成工具调用，生成**带引用**的分析结论，在需要时跑出完整回测指标，并将决策快照与策略版本绑定以便复盘；小团队用户在自托管部署下可通过 Web（及后续 Bot）多设备使用；全程无实盘、无本地大模型。
