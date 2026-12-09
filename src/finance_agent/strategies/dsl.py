"""Trading strategy DSL (immutable version payload)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

RuleWhen = Literal[
    "close_above_ma",
    "close_below_ma",
    "close_up_pct_from_low",
    "close_down_pct_from_high",
    "ma_cross_up",
    "ma_cross_down",
    "always",
]


class RuleClause(BaseModel):
    id: str
    when: RuleWhen
    params: dict[str, Any] = Field(default_factory=dict)

    @field_validator("params")
    @classmethod
    def _normalize_params(cls, v: dict[str, Any], info) -> dict[str, Any]:
        when = info.data.get("when")
        out = dict(v or {})
        if when in ("close_above_ma", "close_below_ma"):
            window = int(out.get("window", 20))
            if window < 2 or window > 250:
                raise ValueError("ma window must be between 2 and 250")
            out["window"] = window
        if when in ("close_up_pct_from_low", "close_down_pct_from_high"):
            window = int(out.get("window", 20))
            pct = float(out.get("pct", 0.05))
            if window < 2 or window > 250:
                raise ValueError("lookback window must be between 2 and 250")
            if pct <= 0 or pct > 1:
                raise ValueError("pct must be in (0, 1]")
            out["window"] = window
            out["pct"] = pct
        if when in ("ma_cross_up", "ma_cross_down"):
            short_window = int(out.get("short_window", 5))
            long_window = int(out.get("long_window", 10))
            if short_window < 2 or short_window > 250:
                raise ValueError("short_window must be between 2 and 250")
            if long_window < 2 or long_window > 250:
                raise ValueError("long_window must be between 2 and 250")
            if short_window >= long_window:
                raise ValueError("short_window must be < long_window")
            out["short_window"] = short_window
            out["long_window"] = long_window
            out["require_rising"] = bool(out.get("require_rising", False))
        return out


class RiskRules(BaseModel):
    stop_loss_pct: float | None = None
    take_profit_pct: float | None = None
    max_position_pct: float | None = None
    # In-range high/low extreme: liquidate when high/low >= ratio (from backtest start).
    range_extreme_ratio: float | None = None
    range_extreme_block_reentry: bool = False

    @field_validator("stop_loss_pct", "take_profit_pct", "max_position_pct")
    @classmethod
    def _pct_range(cls, v: float | None) -> float | None:
        if v is None:
            return v
        if v <= 0 or v > 1:
            raise ValueError("risk percentages must be in (0, 1]")
        return float(v)

    @field_validator("range_extreme_ratio")
    @classmethod
    def _extreme_ratio(cls, v: float | None) -> float | None:
        if v is None:
            return v
        if v <= 1.0 or v > 20.0:
            raise ValueError("range_extreme_ratio must be in (1, 20]")
        return float(v)


class GridRules(BaseModel):
    """Pyramid / grid sizing relative to initial cash.

    After an entry, each ``step_pct`` move from the last anchor triggers a
    partial ``buy_pct`` (down) or ``sell_pct`` (up) trade sized as a fraction
    of initial cash.
    """

    step_pct: float | None = None
    buy_pct: float | None = None
    sell_pct: float | None = None

    @field_validator("step_pct", "buy_pct", "sell_pct")
    @classmethod
    def _pct_range(cls, v: float | None) -> float | None:
        if v is None:
            return v
        if v <= 0 or v > 1:
            raise ValueError("grid percentages must be in (0, 1]")
        return float(v)

    @property
    def enabled(self) -> bool:
        return (
            self.step_pct is not None
            and self.buy_pct is not None
            and self.sell_pct is not None
        )


class UniverseHints(BaseModel):
    exclude_st: bool = True


class ReservedSignals(BaseModel):
    """Reserved for future buy/sell / target-weight advice. MVP leaves null."""

    target_action: Literal["buy", "sell", "hold"] | None = None
    target_weight: float | None = None


class StrategyRules(BaseModel):
    schema_version: Literal[1] = 1
    horizon_days: int = Field(default=20, ge=1, le=365)
    entry: list[RuleClause] = Field(default_factory=list)
    exit: list[RuleClause] = Field(default_factory=list)
    risk: RiskRules = Field(default_factory=RiskRules)
    grid: GridRules = Field(default_factory=GridRules)
    universe_hints: UniverseHints = Field(default_factory=UniverseHints)
    source_text: str = ""
    unparsed_clauses: list[str] = Field(default_factory=list)
    reserved: ReservedSignals = Field(default_factory=ReservedSignals)

    @model_validator(mode="after")
    def _validate_and_defaults(self) -> StrategyRules:
        if (
            self.risk.range_extreme_ratio is not None
            and not self.risk.range_extreme_block_reentry
        ):
            self.risk = self.risk.model_copy(
                update={"range_extreme_block_reentry": True}
            )
        if not self.entry and not self.exit and not any(
            [
                self.risk.stop_loss_pct,
                self.risk.take_profit_pct,
                self.risk.max_position_pct,
                self.risk.range_extreme_ratio,
            ]
        ) and not self.grid.enabled:
            if not self.unparsed_clauses:
                raise ValueError("strategy must contain at least one entry/exit/risk rule")
        return self
