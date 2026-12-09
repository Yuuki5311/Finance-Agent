# 多视角分析 / 有界多空辩论 / 风险门禁（设计）

日期：2026-12-08  
状态：已确认  

## 目标

在单票分析落地完整研究链路：多视角结构化报告 → 有界多空辩论 → Research Manager 裁决 → Signal → 风险辩论 → 确定性风险硬门禁。  
策略选股默认保持现状；用户可开关对 Top-N 入选票跑同一研究子图。

## 决策

- **接入：** 单票始终跑完整研究子图；选股 `enable_research_debate` 默认 `false`。
- **深度：** 多空各最多 2 轮；激进/中性/保守风险辩论各 1 轮；硬门禁确定性且 LLM 不可覆盖。
- **选股：** 开启后仅对命中票按质量排序取 Top-N（默认 5，上限 10）；单票失败记 `match.research.error`，不拖垮整 job。
- **视角执行：** 三视角节点串行（fundamental → news → technical），避免 2C2G / 限流打满。
- **数值：** 具体价/财务数字只来自 tools；辩论与视角只产出结构化字段 + 短中文要点。

## 数据流

### 单票

`parse_intent` → `gather_evidence` → `fundamental_view` → `news_view` → `technical_view`  
→ `bull_bear_debate` → `research_manager` → `signal_aggregate`  
→ `risk_debate` → `risk_hard_gates` → `apply_user_strategy` → `compose_and_persist`

### 选股

现有硬滤 + DSL 扫描 →（可选）对 Top-N matches 调用 `run_ticker_research` → `match.research`  
含：`view_reports`、`investment_debate_state`、`risk_debate_state`、`signal`、`risk_gate`、摘要 markdown。

## 状态字段

| 字段 | 含义 |
|------|------|
| `evidence` | 工具证据摘要（含 fundamental_risk / scorecard 输入） |
| `view_reports` | `{fundamental, news, technical}` 结构化视角 |
| `investment_debate_state` | `{rounds: [{side, round, claims, rebuttals, cites}], max_rounds}` |
| `investment_plan` | Research Manager 裁决 JSON |
| `signal` | `Signal` 序列化 |
| `risk_debate_state` | `{entries: [{stance, points, cites}]}` |
| `risk_gate` | `{allowed, blocked_reasons, caps_applied, signal_before, signal_after}` |
| `investment_memo` | 兼容旧报告展示的综合 memo |

## 硬门禁规则（确定性）

1. 报表高风险 / scorecard `unsuitable` / 名称含 ST → `allowed=false`，`signal.value` 置 `0`（或 `min(value,0)` 再清零），记录原因。  
2. `cautious` → `|value|` 上限 `0.35`。  
3. LLM / 风险辩论结论**不能**撤销硬门禁。

## 报告与 UI

- Markdown 固定章节：多视角、多空辩论纪要、裁决、Signal、风险辩论、门禁。  
- `result_json` / `RunSnapshot` 持久化上述结构化字段。  
- 选股表单：勾选「对入选票启动多空辩论与风险门禁」+ Top-N；结果展示 signal/门禁摘要。

## 非目标

- 并行 Analyst 子进程、无限轮辩论  
- 组合级仓位/行业暴露门禁  
- 实盘下单拦截  
