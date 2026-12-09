# 策略完整准确解析（设计）

日期：2026-12-09  
状态：已实现  

## 原则

- 回测只执行 DSL；无法映射的可执行条款 → 拒绝保存（HTTP 400 + 未覆盖句）。  
- 区间高低倍数清仓禁开：`risk.range_extreme_ratio` + `range_extreme_block_reentry`；自回测 `start` 起用 bar 的 `high` / `low`。  
- LLM 只翻译/校验；启发式优先锁定金叉/网格/仓位/极值；覆盖门禁 `assert_parse_coverage`。  

## 验收原文

五日/十日向上金叉建仓两成 + 涨跌十点加减仓 + 最高/最低 1.75 倍清仓禁开。  

目标 DSL：

- `entry: ma_cross_up(short=5, long=10, require_rising=true)`
- `risk.max_position_pct=0.2`
- `grid.step/buy/sell=0.1`
- `risk.range_extreme_ratio=1.75` + `range_extreme_block_reentry=true`
- **禁止**主规则回退为 `close_above/below_ma(window=20)`

## 关键路径

- DSL：`src/finance_agent/strategies/dsl.py`
- 回测：`backtest_intent.py` / `backtest_multi.py`（`range_extreme_clear` + `reentry_blocked`）
- 解析：`parse_nl.py`（启发式 + 覆盖门禁）
- API：`POST /strategies/draft|` create/version 均校验覆盖
- UI：解析失败展示未覆盖项；预览展示「将执行的规则」
- 回归：`tests/test_user_strategy_regression.py`
