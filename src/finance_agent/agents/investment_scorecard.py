"""Deterministic investment suitability / horizon scorecard.

Labels are decided by pure rules from an evidence snapshot; the LLM may only
narrate. Same evidence => same suitability and horizon.
"""

from __future__ import annotations

from typing import Any, Literal

Completeness = Literal["full", "partial", "thin"]
Suitability = Literal["suitable", "cautious", "unsuitable"]
Horizon = Literal["long_term", "short_term", "mixed", "avoid"]


def compute_completeness(evidence: dict[str, Any]) -> Completeness:
    flags = [
        bool(evidence.get("has_fundamentals")),
        bool(evidence.get("industry_profile")),
        bool(evidence.get("has_headlines")),
        bool(evidence.get("has_announcements")),
    ]
    n = sum(1 for f in flags if f)
    if n >= 3:
        return "full"
    if n >= 2:
        return "partial"
    return "thin"


def enrich_evidence(evidence: dict[str, Any]) -> dict[str, Any]:
    """Copy evidence and attach completeness + industry half-year metrics."""
    ev = dict(evidence)
    if ev.get("industry_half_year_pct") is None:
        for item in ev.get("headline_items") or []:
            if not isinstance(item, dict):
                continue
            if item.get("kind") != "related_industry":
                continue
            pct = item.get("half_year_pct")
            if pct is not None:
                try:
                    ev["industry_half_year_pct"] = float(pct)
                except (TypeError, ValueError):
                    pass
            rank = item.get("half_year_rank")
            universe = item.get("half_year_universe")
            if rank is not None:
                try:
                    ev["industry_half_year_rank"] = int(rank)
                except (TypeError, ValueError):
                    pass
            if universe is not None:
                try:
                    ev["industry_half_year_universe"] = int(universe)
                except (TypeError, ValueError):
                    pass
            break
    ev["data_completeness"] = compute_completeness(ev)
    return ev


def score_investment(evidence: dict[str, Any]) -> dict[str, Any]:
    """Return locked suitability/horizon plus numeric score and Chinese drivers."""
    ev = enrich_evidence(evidence)
    completeness: Completeness = ev["data_completeness"]
    has_fund = bool(ev.get("has_fundamentals"))
    has_industry = bool(ev.get("industry_profile"))
    has_headlines = bool(ev.get("has_headlines"))
    has_announcements = bool(ev.get("has_announcements"))
    user_ctx = bool(ev.get("user_context_present"))
    change = ev.get("window_change_pct")
    try:
        change_f = float(change) if change is not None else None
    except (TypeError, ValueError):
        change_f = None

    score = 50
    drivers: list[str] = []

    if has_fund:
        score += 15
        drivers.append("财报指标可得，支撑基本面评估")
    else:
        score -= 10
        drivers.append("财报指标不足，基本面判断受限")

    if has_industry:
        score += 10
        drivers.append("公司画像/行业字段可用")
    else:
        score -= 15
        drivers.append("公司画像/行业缺失，强制偏谨慎")

    if has_headlines:
        score += 5
        drivers.append("板块/行业热点证据可用")
    if has_announcements:
        score += 5
        drivers.append("近期公告可核对")
    if user_ctx:
        score += 5
        drivers.append("用户补充上下文已纳入")

    if change_f is not None:
        abs_chg = abs(change_f)
        if abs_chg >= 25:
            score -= 20
            drivers.append(f"窗口涨跌幅较大（{change_f:+.2f}%），偏交易风险")
        elif abs_chg < 15 and has_fund:
            score += 10
            drivers.append(f"窗口波动相对温和（{change_f:+.2f}%）")
        else:
            drivers.append(f"窗口涨跌幅 {change_f:+.2f}%")

    industry_pct = ev.get("industry_half_year_pct")
    rank = ev.get("industry_half_year_rank")
    universe = ev.get("industry_half_year_universe")
    try:
        industry_pct_f = float(industry_pct) if industry_pct is not None else None
    except (TypeError, ValueError):
        industry_pct_f = None
    try:
        rank_i = int(rank) if rank is not None else None
        universe_i = int(universe) if universe is not None else None
    except (TypeError, ValueError):
        rank_i, universe_i = None, None

    if rank_i is not None and universe_i and universe_i > 0:
        # rank 1 = best; bottom tercile is weak
        if rank_i > (universe_i * 2) // 3:
            score -= 15
            drivers.append(
                f"所属行业近半年排名靠后（{rank_i}/{universe_i}）"
            )
        elif rank_i <= max(1, universe_i // 3):
            score += 8
            drivers.append(
                f"所属行业近半年排名靠前（{rank_i}/{universe_i}）"
            )
        elif industry_pct_f is not None:
            drivers.append(f"所属行业近半年涨跌 {industry_pct_f:+.2f}%")
    elif industry_pct_f is not None:
        if industry_pct_f <= -20:
            score -= 12
            drivers.append(f"所属行业近半年明显走弱（{industry_pct_f:+.2f}%）")
        elif industry_pct_f >= 10:
            score += 6
            drivers.append(f"所属行业近半年相对较强（{industry_pct_f:+.2f}%）")
        else:
            drivers.append(f"所属行业近半年涨跌 {industry_pct_f:+.2f}%")

    if completeness == "thin":
        score = min(score, 45)
        drivers.append("证据完整度偏低（thin），档位封顶谨慎")
    elif completeness == "partial":
        drivers.append("证据完整度中等（partial）")
    else:
        drivers.append("证据完整度较好（full）")

    # Locked fundamental risks from the same report fingerprint.
    high_risk_count = int(ev.get("fundamental_high_risk_count") or 0)
    has_high_fund_risk = bool(ev.get("fundamental_has_high_risk") or high_risk_count > 0)
    fund_risk_titles = [
        str(x) for x in (ev.get("fundamental_high_risk_titles") or []) if str(x).strip()
    ]
    if has_high_fund_risk:
        score -= 15 + 10 * max(high_risk_count - 1, 0)
        drivers.append(
            "报表高风险×"
            + str(high_risk_count)
            + ("：" + "；".join(fund_risk_titles[:2]) if fund_risk_titles else "")
        )
    elif ev.get("fundamental_medium_risk_count"):
        med = int(ev.get("fundamental_medium_risk_count") or 0)
        if med > 0:
            score -= 5 * min(med, 3)
            drivers.append(f"报表中等风险×{med}")

    # Cap: never suitable without industry profile
    if not has_industry:
        score = min(score, 55)
    # Cap: any high fundamental risk blocks "suitable"
    if has_high_fund_risk:
        score = min(score, 55)

    if score >= 70 and has_industry and completeness != "thin" and not has_high_fund_risk:
        suitability: Suitability = "suitable"
    elif score < 40 or high_risk_count >= 2:
        suitability = "unsuitable"
    else:
        suitability = "cautious"

    # Horizon
    if suitability == "unsuitable":
        horizon: Horizon = "avoid"
    elif change_f is not None and abs(change_f) >= 25:
        horizon = "short_term"
    elif has_fund and (change_f is None or abs(change_f) < 15) and completeness != "thin":
        horizon = "long_term"
    elif completeness == "thin" or not has_fund:
        horizon = "mixed"
    else:
        horizon = "mixed"

    # Thin / no industry: never present as strong long-term suitable path
    if not has_industry and horizon == "long_term":
        horizon = "mixed"
    if completeness == "thin" and horizon == "long_term":
        horizon = "mixed"

    return {
        "suitability": suitability,
        "horizon": horizon,
        "score": int(round(score)),
        "drivers": drivers,
        "data_completeness": completeness,
        "fundamental_has_high_risk": has_high_fund_risk,
        "fundamental_high_risk_count": high_risk_count,
    }


def template_narrative(evidence: dict[str, Any], verdict: dict[str, Any]) -> dict[str, str | list[str]]:
    """Deterministic Chinese narrative when LLM is unavailable."""
    has_industry = bool(evidence.get("industry_profile"))
    has_fund = bool(evidence.get("has_fundamentals"))
    drivers = list(verdict.get("drivers") or [])
    driver_text = "；".join(drivers[:4]) if drivers else "基于已获取公开证据"

    return {
        "executive_summary": (
            f"规则评分 {verdict.get('score')} 分（完整度 {verdict.get('data_completeness')}）。"
            f"{driver_text}。"
            + (
                "公司画像/行业暂缺，结论偏谨慎。"
                if not has_industry
                else "档位由规则锁定，以下为结构化摘要。"
            )
        ),
        "horizon_rationale": driver_text + "。",
        "bull_points": [
            *[
                f"【优势】{t}"
                for t in (evidence.get("fundamental_strength_titles") or [])[:3]
            ],
            "价格窗口与成交量数据可追溯，便于核对近期走势。",
            *(
                ["行业与画像字段可用于同业对比。"]
                if has_industry
                else ["若后续补齐行业与画像，可再评估估值与景气。"]
            ),
        ],
        "bear_points": [
            *[
                f"【不足】{t}"
                for t in (evidence.get("fundamental_weakness_titles") or [])[:3]
            ],
            "公开数据存在披露滞后与口径差异。",
            (
                "公司画像/行业信息缺失，行业风险与竞争格局判断受限。"
                if not has_industry
                else "热点与公告可能带来短期噪声，不宜单独作为买入依据。"
            ),
        ],
        "key_risks": [
            *[
                f"【高风险】{t}"
                for t in (evidence.get("fundamental_high_risk_titles") or [])
            ],
            "宏观与行业景气变化",
            "公司业绩不及预期或大额减值",
            "流动性与估值波动",
            *(["行业归属与业务画像不确定"] if not has_industry else []),
        ],
        "catalysts": [
            "后续财报披露",
            "行业政策或订单进展",
            "重要股东/管理层公告",
        ],
        "conclusion": (
            "建议先核对证据段与引用来源，再决定是否纳入观察池；"
            + (
                "在行业画像补齐前，不宜因单一价格波动做出强配置结论。"
                if not has_industry
                else (
                    "财报与价格证据已纳入规则评分；叙述仅作解释，不改变档位。"
                    if has_fund
                    else "基本面偏弱证据下保持审慎，档位由规则给出。"
                )
            )
        ),
    }
