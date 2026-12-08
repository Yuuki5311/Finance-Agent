# 策略选股补充说明（设计）

日期：2026-12-08  
状态：已评审待实现  

## 目标

策略选股增加「补充说明」输入；能量化条件经 LLM 编译为结构化规则后与勾选策略 AND 硬筛；主观叙述与无法映射句不参与入选，并在结果中披露。

## 决策

- 模型只编译，不按只股票写评语判入选。
- 首版硬滤：`exclude_st`、`min_close`、`max_close`。
- 额外进场：复用现有 DSL `RuleWhen` entry 条款。
- 空 notes：行为不变。

## 数据流

notes → compile_screen_notes → {extra_entry, hard_filters, narrative, unparsed}  
→ scan：策略 AND + extra_entry AND hard_filters  
→ 报告披露采纳/未纳入项
