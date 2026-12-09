# 归因升版闭环（设计）

日期：2026-12-09  
状态：已确认  

## 目标

回测完成后：结构化归因 → 受控 `draft_patch` → 人工预览/编辑/拒绝/采纳 → 不可变新 `strategy_version` → 内置评测集对比新旧版。

## 决策

- 不做模拟盘 / `advance`。
- 主策略 = `strategy_version_ids[0]`。
- 评测集：内置 `default_v1`（JSON）。
- 补丁经 DSL 校验；旧版本永不覆盖。

## 数据流

backtest job → attribution + draft_patch(pending)  
→ human_gate（GET/PATCH/reject/accept）  
→ accept 创建 version + enqueue `strategy_eval_compare`  
→ eval 结果写入 compare job。

## 非目标

模拟盘、多策略各自升版、用户自定义评测集 UI、CPCV/PBO。
