"""Bounded debate helpers (no LLM)."""

from __future__ import annotations

from typing import Any

MAX_BULL_ROUNDS = 2
MAX_BEAR_ROUNDS = 2
RISK_STANCES = ("aggressive", "neutral", "conservative")


def empty_investment_debate_state() -> dict[str, Any]:
    return {
        "rounds": [],
        "max_bull_rounds": MAX_BULL_ROUNDS,
        "max_bear_rounds": MAX_BEAR_ROUNDS,
    }


def append_debate_round(
    state: dict[str, Any],
    *,
    side: str,
    round_no: int,
    claims: list[str],
    rebuttals: list[str] | None = None,
    cites: list[str] | None = None,
) -> dict[str, Any]:
    if side not in ("bull", "bear"):
        raise ValueError(f"invalid debate side: {side}")
    max_rounds = (
        int(state.get("max_bull_rounds") or MAX_BULL_ROUNDS)
        if side == "bull"
        else int(state.get("max_bear_rounds") or MAX_BEAR_ROUNDS)
    )
    if round_no < 1 or round_no > max_rounds:
        raise ValueError(f"{side} round {round_no} exceeds bound {max_rounds}")
    existing = [
        r
        for r in (state.get("rounds") or [])
        if r.get("side") == side and int(r.get("round") or 0) == round_no
    ]
    if existing:
        raise ValueError(f"duplicate {side} round {round_no}")
    rounds = list(state.get("rounds") or [])
    rounds.append(
        {
            "side": side,
            "round": round_no,
            "claims": [str(c) for c in claims][:6],
            "rebuttals": [str(r) for r in (rebuttals or [])][:6],
            "cites": [str(c) for c in (cites or [])][:8],
        }
    )
    out = dict(state)
    out["rounds"] = rounds
    return out


def debate_round_count(state: dict[str, Any], side: str) -> int:
    return sum(1 for r in (state.get("rounds") or []) if r.get("side") == side)


def empty_risk_debate_state() -> dict[str, Any]:
    return {"entries": [], "max_per_stance": 1}


def append_risk_entry(
    state: dict[str, Any],
    *,
    stance: str,
    points: list[str],
    cites: list[str] | None = None,
) -> dict[str, Any]:
    if stance not in RISK_STANCES:
        raise ValueError(f"invalid risk stance: {stance}")
    max_per = int(state.get("max_per_stance") or 1)
    count = sum(1 for e in (state.get("entries") or []) if e.get("stance") == stance)
    if count >= max_per:
        raise ValueError(f"risk stance {stance} already at bound {max_per}")
    entries = list(state.get("entries") or [])
    entries.append(
        {
            "stance": stance,
            "points": [str(p) for p in points][:5],
            "cites": [str(c) for c in (cites or [])][:6],
        }
    )
    out = dict(state)
    out["entries"] = entries
    return out
