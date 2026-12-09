"""Compose final markdown + investment_memo from research state."""

from __future__ import annotations

from finance_agent.agents.nodes.fetch_and_report import (
    _HORIZON_LABEL,
    _SUITABILITY_LABEL,
    _append_memo_section,
    assert_no_unsourced_numbers,
)
from finance_agent.agents.research.state import ResearchState


def _view_section(view_reports: dict) -> list[str]:
    lines = ["## 多视角分析", ""]
    labels = {
        "fundamental": "基本面视角",
        "news": "事件/舆情视角",
        "technical": "技术/价格视角",
    }
    for key, title in labels.items():
        report = dict(view_reports.get(key) or {})
        lines.append(f"### {title}")
        lines.append(report.get("summary") or "（无）")
        lines.append("")
        lines.append("**支撑**")
        for item in report.get("bullish_factors") or []:
            lines.append(f"- {item}")
        lines.append("")
        lines.append("**制约**")
        for item in report.get("bearish_factors") or []:
            lines.append(f"- {item}")
        lines.append("")
        lines.append("**不确定性**")
        for item in report.get("key_uncertainties") or []:
            lines.append(f"- {item}")
        lines.append("")
    return lines


def _debate_section(debate: dict) -> list[str]:
    lines = [
        "## 有界多空辩论",
        (
            f"_多空各最多 {debate.get('max_bull_rounds')} / "
            f"{debate.get('max_bear_rounds')} 轮_"
        ),
        "",
    ]
    for item in debate.get("rounds") or []:
        side = "多头" if item.get("side") == "bull" else "空头"
        lines.append(f"### {side} · 第 {item.get('round')} 轮")
        lines.append("主张：")
        for c in item.get("claims") or []:
            lines.append(f"- {c}")
        if item.get("rebuttals"):
            lines.append("反驳：")
            for r in item.get("rebuttals") or []:
                lines.append(f"- {r}")
        lines.append("")
    return lines


def _plan_signal_section(plan: dict, signal: dict) -> list[str]:
    lines = [
        "## 研究裁决与 Signal",
        f"- **立场**：{plan.get('stance') or '—'}",
        f"- **conviction**：{plan.get('conviction')}",
        f"- **摘要**：{plan.get('summary') or '—'}",
        (
            f"- **Signal.value**：{signal.get('value')} "
            f"（model={signal.get('model_name')}, date={signal.get('date')}）"
        ),
        "",
    ]
    if signal.get("reasoning"):
        lines.append(f"_Signal 叙述：{signal.get('reasoning')}_")
        lines.append("")
    return lines


def _risk_sections(risk_debate: dict, risk_gate: dict) -> list[str]:
    stance_label = {
        "aggressive": "激进",
        "neutral": "中性",
        "conservative": "保守",
    }
    lines = ["## 风险辩论", ""]
    for entry in risk_debate.get("entries") or []:
        title = stance_label.get(entry.get("stance"), entry.get("stance"))
        lines.append(f"### {title}")
        for p in entry.get("points") or []:
            lines.append(f"- {p}")
        lines.append("")
    allowed = risk_gate.get("allowed")
    lines.append("## 风险硬门禁")
    if not allowed:
        lines.append("> **硬门禁已生效**：模型辩论结论不得覆盖本门禁。")
        lines.append("")
    lines += [
        f"- **是否放行**：{'是' if allowed else '否（硬阻断）'}",
        f"- **阻断原因**：{', '.join(risk_gate.get('blocked_reasons') or []) or '无'}",
        f"- **额度限制**：{', '.join(risk_gate.get('caps_applied') or []) or '无'}",
        (
            f"- **Signal 调整**："
            f"{(risk_gate.get('signal_before') or {}).get('value')} → "
            f"{(risk_gate.get('signal_after') or {}).get('value')}"
        ),
        "",
    ]
    return lines


def build_investment_memo(state: ResearchState) -> dict:
    plan = dict(state.get("investment_plan") or {})
    scorecard = dict(state.get("scorecard") or {})
    evidence = dict(state.get("evidence") or {})
    fund_risk = dict(state.get("fund_risk") or {})
    signal = dict(state.get("signal") or {})
    return {
        "executive_summary": str(plan.get("summary") or ""),
        "suitability": scorecard.get("suitability"),
        "horizon": scorecard.get("horizon"),
        "horizon_rationale": str(plan.get("horizon_note") or ""),
        "bull_points": list(plan.get("bull_points") or []),
        "bear_points": list(plan.get("bear_points") or []),
        "key_risks": list(plan.get("key_risks") or []),
        "catalysts": list(plan.get("catalysts") or []),
        "conclusion": (
            f"Signal={signal.get('value')}；门禁="
            f"{'放行' if (state.get('risk_gate') or {}).get('allowed', True) else '阻断'}。"
            f"{plan.get('summary') or ''}"
        ),
        "score": scorecard.get("score"),
        "drivers": list(scorecard.get("drivers") or []),
        "data_completeness": scorecard.get("data_completeness"),
        "fundamental_has_high_risk": bool(evidence.get("fundamental_has_high_risk")),
        "fundamental_high_risk_count": int(evidence.get("fundamental_high_risk_count") or 0),
        "fundamental_fingerprint": evidence.get("fundamental_fingerprint"),
        "fundamental_quality_label": evidence.get("fundamental_quality_label"),
        "fundamental_quality_score": evidence.get("fundamental_quality_score"),
        "source": f"research+{plan.get('source') or 'unknown'}",
        "fundamental_analysis": fund_risk,
        "signal_value": signal.get("value"),
        "risk_gate_allowed": (state.get("risk_gate") or {}).get("allowed"),
    }


async def compose_report(state: ResearchState) -> dict:
    # Keep tool-backed factual chapters before "## 投资判断" so number
    # guardrails still apply; qualitative research chapters come after.
    factual = state.get("factual_markdown") or ""
    lines: list[str] = [factual.rstrip(), ""]
    memo = build_investment_memo(state)
    _append_memo_section(lines, memo)
    _ = _SUITABILITY_LABEL, _HORIZON_LABEL
    lines.extend(_view_section(dict(state.get("view_reports") or {})))
    lines.extend(_debate_section(dict(state.get("investment_debate_state") or {})))
    lines.extend(
        _plan_signal_section(
            dict(state.get("investment_plan") or {}),
            dict(state.get("signal") or {}),
        )
    )
    lines.extend(
        _risk_sections(
            dict(state.get("risk_debate_state") or {}),
            dict(state.get("risk_gate") or {}),
        )
    )
    lines.append(
        "_All figures are taken directly from the cited tool results; "
        "bracketed numbers refer to the sources list. "
        "投资判断为基于公开信息的研究备忘，请独立核实。_"
    )
    report = "\n".join(lines)
    sources = list(state.get("sources") or [])
    assert_no_unsourced_numbers(report, sources)
    return {"report_markdown": report, "investment_memo": memo}
