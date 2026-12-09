"""Single-strategy day intent without mutating portfolio state."""

from __future__ import annotations

from typing import Any, Literal, TypedDict

from finance_agent.strategies.dsl import StrategyRules
from finance_agent.strategies.evaluate import entries_passed, exits_passed

IntentKind = Literal[
    "hold",
    "entry",
    "scale_in",
    "scale_out",
    "exit",
    "stop_loss",
    "take_profit",
    "range_extreme_clear",
]
IntentSide = Literal["buy", "sell", "none"]

BUY_LIKE = frozenset({"entry", "scale_in"})
SELL_LIKE = frozenset(
    {"scale_out", "exit", "stop_loss", "take_profit", "liquidate", "range_extreme_clear"}
)


class Intent(TypedDict):
    kind: IntentKind
    side: IntentSide
    budget_pct: float | None
    qty_fraction_of_shares: float | None  # 1.0 = all shares
    details: list[dict[str, Any]]


def _hold(details: list[dict[str, Any]] | None = None) -> Intent:
    return {
        "kind": "hold",
        "side": "none",
        "budget_pct": None,
        "qty_fraction_of_shares": None,
        "details": details or [],
    }


def compute_intent(
    rules: StrategyRules,
    bars_through_today: list[dict],
    *,
    shares: float,
    avg_cost: float | None,
    anchor_price: float | None,
    initial_cash: float,
    reentry_blocked: bool = False,
    range_low: float | None = None,
    range_high: float | None = None,
    range_extreme_just_hit: bool = False,
) -> Intent:
    """Return the action this strategy would take at today's close."""
    if not bars_through_today:
        return _hold([{"note": "no bars"}])
    close = float(bars_through_today[-1]["close"])
    initial_pct = rules.risk.max_position_pct if rules.risk.max_position_pct is not None else 1.0
    initial_pct = min(max(initial_pct, 0.01), 1.0)

    # Range extreme clear has priority over grid/exit when just triggered.
    if (
        range_extreme_just_hit
        and rules.risk.range_extreme_ratio is not None
        and shares > 0
    ):
        return {
            "kind": "range_extreme_clear",
            "side": "sell",
            "budget_pct": None,
            "qty_fraction_of_shares": 1.0,
            "details": [
                {
                    "note": (
                        f"range_extreme high/low>="
                        f"{rules.risk.range_extreme_ratio} "
                        f"(high={range_high}, low={range_low})"
                    )
                }
            ],
        }

    if reentry_blocked:
        return _hold([{"note": "reentry_blocked after range_extreme_clear"}])

    if shares <= 0:
        ok, details = entries_passed(rules, bars_through_today)
        if ok:
            return {
                "kind": "entry",
                "side": "buy",
                "budget_pct": initial_pct,
                "qty_fraction_of_shares": None,
                "details": details,
            }
        return _hold(details)

    move = (close / avg_cost - 1.0) if avg_cost and avg_cost > 0 else 0.0
    if rules.risk.stop_loss_pct is not None and move <= -rules.risk.stop_loss_pct:
        return {
            "kind": "stop_loss",
            "side": "sell",
            "budget_pct": None,
            "qty_fraction_of_shares": 1.0,
            "details": [{"note": f"stop_loss hit move={move:.2%}"}],
        }
    if rules.risk.take_profit_pct is not None and move >= rules.risk.take_profit_pct:
        return {
            "kind": "take_profit",
            "side": "sell",
            "budget_pct": None,
            "qty_fraction_of_shares": 1.0,
            "details": [{"note": f"take_profit hit move={move:.2%} vs avg_cost"}],
        }
    exit_ok, exit_details = exits_passed(rules, bars_through_today)
    if exit_ok:
        return {
            "kind": "exit",
            "side": "sell",
            "budget_pct": None,
            "qty_fraction_of_shares": 1.0,
            "details": exit_details,
        }

    grid = rules.grid
    if grid.enabled and anchor_price and anchor_price > 0 and close > 0:
        step = float(grid.step_pct or 0.0)
        eps = 1e-12
        up_move = close / anchor_price - 1.0
        down_move = 1.0 - close / anchor_price
        if up_move + eps >= step:
            sell_pct = float(grid.sell_pct or 0.0)
            # Encode as budget_pct of initial cash to sell (caller converts to qty).
            return {
                "kind": "scale_out",
                "side": "sell",
                "budget_pct": sell_pct,
                "qty_fraction_of_shares": None,
                "details": [{"note": f"grid +{up_move:.2%} from anchor={anchor_price:.4f}"}],
            }
        if down_move + eps >= step:
            return {
                "kind": "scale_in",
                "side": "buy",
                "budget_pct": float(grid.buy_pct or 0.0),
                "qty_fraction_of_shares": None,
                "details": [{"note": f"grid -{down_move:.2%} from anchor={anchor_price:.4f}"}],
            }

    return _hold()
