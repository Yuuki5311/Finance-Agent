"""Deterministic risk hard gates — LLM cannot override."""

from __future__ import annotations

from typing import Any

CAUTIOUS_ABS_CAP = 0.35


def _is_st_ticker(ticker: str, evidence: dict[str, Any] | None = None) -> bool:
    text = ticker.upper()
    if "ST" in text:
        return True
    profile = (evidence or {}).get("industry_profile") or {}
    for key in ("股票简称", "公司名称"):
        name = str(profile.get(key) or "")
        if "ST" in name.upper():
            return True
    return False


def apply_risk_hard_gates(
    signal: dict[str, Any],
    *,
    suitability: str | None,
    fundamental_has_high_risk: bool,
    ticker: str,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Apply hard gates. Returns risk_gate dict with signal_before/after."""
    before = dict(signal)
    value = float(signal.get("value") or 0.0)
    value = max(-1.0, min(1.0, value))
    blocked: list[str] = []
    caps: list[str] = []
    allowed = True

    if fundamental_has_high_risk:
        allowed = False
        blocked.append("fundamental_high_risk")
        value = 0.0

    if suitability == "unsuitable":
        allowed = False
        blocked.append("suitability_unsuitable")
        value = 0.0

    if _is_st_ticker(ticker, evidence):
        allowed = False
        blocked.append("st_name")
        value = 0.0

    if suitability == "cautious" and allowed:
        if abs(value) > CAUTIOUS_ABS_CAP:
            value = CAUTIOUS_ABS_CAP if value > 0 else -CAUTIOUS_ABS_CAP
            caps.append(f"cautious_abs_cap_{CAUTIOUS_ABS_CAP}")

    after = dict(before)
    after["value"] = value
    meta = dict(after.get("metadata") or {})
    meta["risk_gate_allowed"] = allowed
    meta["risk_gate_blocked"] = list(blocked)
    after["metadata"] = meta

    return {
        "allowed": allowed,
        "blocked_reasons": blocked,
        "caps_applied": caps,
        "signal_before": before,
        "signal_after": after,
    }
