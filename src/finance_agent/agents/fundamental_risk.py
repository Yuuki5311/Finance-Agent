"""Deterministic fundamental / financial-statement analysis.

Produces locked strengths, weaknesses, and high-risk flags from the same report
fields. Same report (+ industry class) => same fingerprint and conclusions.
LLM may narrate but must not invent or drop locked high risks.
"""

from __future__ import annotations

from typing import Any, Literal

Severity = Literal["high", "medium", "watch", "strength"]
Quality = Literal["strong", "balanced", "weak", "stressed"]

_FINANCIAL_INDUSTRY_RE = ("银行", "保险", "证券", "多元金融", "货币金融", "资本市场")

_QUALITY_LABEL = {
    "strong": "基本面偏强",
    "balanced": "基本面中性偏稳",
    "weak": "基本面偏弱",
    "stressed": "基本面承压（含高风险）",
}


def _is_financial_industry(industry: str) -> bool:
    text = industry or ""
    return any(tok in text for tok in _FINANCIAL_INDUSTRY_RE)


def _num(fields: dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        if key not in fields or fields[key] is None:
            continue
        try:
            return float(fields[key])
        except (TypeError, ValueError):
            continue
    for stem in keys:
        for key, value in fields.items():
            if stem in str(key) and value is not None:
                try:
                    return float(value)
                except (TypeError, ValueError):
                    continue
    return None


def _item(
    *,
    code: str,
    severity: Severity,
    metric: str,
    value: float,
    threshold: str,
    title: str,
    detail: str,
    dimension: str,
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "metric": metric,
        "value": round(value, 4),
        "threshold": threshold,
        "title": title,
        "detail": detail,
        "dimension": dimension,
    }


def analyze_fundamentals(
    fields: dict[str, Any] | None,
    *,
    industry: str = "",
) -> dict[str, Any]:
    """Return locked strengths / weaknesses / risks from one report-period map."""
    fields = dict(fields or {})
    financial = _is_financial_industry(industry)
    empty = {
        "report_date": None,
        "industry": industry or None,
        "is_financial": financial,
        "findings": [],
        "strengths": [],
        "weaknesses": [],
        "high_risks": [],
        "medium_risks": [],
        "watch_items": [],
        "has_high_risk": False,
        "high_risk_count": 0,
        "quality": "weak",
        "quality_label": _QUALITY_LABEL["weak"],
        "quality_score": 0,
        "available": False,
        "fingerprint": "empty",
        "snapshot": {},
    }
    if not fields:
        return empty

    debt = _num(fields, "资产负债率(%)", "资产负债率")
    current = _num(fields, "流动比率")
    quick = _num(fields, "速动比率")
    roe = _num(fields, "净资产收益率(%)", "净资产收益率", "加权净资产收益率(%)")
    npm = _num(fields, "销售净利率(%)", "销售净利率")
    gpm = _num(fields, "销售毛利率(%)", "销售毛利率")
    ni_growth = _num(fields, "净利润增长率(%)", "净利润增长率")
    rev_growth = _num(fields, "主营业务收入增长率(%)", "主营业务收入增长率")
    ocf_ps = _num(fields, "每股经营性现金流(元)", "每股经营性现金流")
    eps = _num(fields, "摊薄每股收益(元)", "加权每股收益(元)", "每股收益_调整后(元)")
    main_profit_share = _num(fields, "主营利润比重")
    non_main_share = _num(fields, "非主营比重")

    strengths: list[dict[str, Any]] = []
    weaknesses: list[dict[str, Any]] = []  # medium + structural cons
    highs: list[dict[str, Any]] = []
    watch: list[dict[str, Any]] = []

    # ----- Strengths (pros) -----
    if roe is not None and roe >= 15:
        strengths.append(
            _item(
                code="ROE_STRONG",
                severity="strength",
                metric="净资产收益率(%)",
                value=roe,
                threshold=">=15",
                title="盈利能力较强",
                detail=f"ROE {roe:.2f}% ≥ 15%，股东回报水平较好。",
                dimension="盈利",
            )
        )
    elif roe is not None and roe >= 8:
        strengths.append(
            _item(
                code="ROE_OK",
                severity="strength",
                metric="净资产收益率(%)",
                value=roe,
                threshold=">=8",
                title="盈利能力尚可",
                detail=f"ROE {roe:.2f}% ≥ 8%，具备基本回报能力。",
                dimension="盈利",
            )
        )

    if npm is not None and npm >= 10:
        strengths.append(
            _item(
                code="NPM_STRONG",
                severity="strength",
                metric="销售净利率(%)",
                value=npm,
                threshold=">=10",
                title="净利率表现较好",
                detail=f"销售净利率 {npm:.2f}% ≥ 10%，盈利质量相对扎实。",
                dimension="盈利",
            )
        )
    elif npm is not None and npm >= 5:
        strengths.append(
            _item(
                code="NPM_OK",
                severity="strength",
                metric="销售净利率(%)",
                value=npm,
                threshold=">=5",
                title="净利率尚可",
                detail=f"销售净利率 {npm:.2f}% ≥ 5%。",
                dimension="盈利",
            )
        )

    if not financial and debt is not None and debt < 40:
        strengths.append(
            _item(
                code="DEBT_LOW",
                severity="strength",
                metric="资产负债率(%)",
                value=debt,
                threshold="<40",
                title="杠杆水平稳健",
                detail=f"资产负债率 {debt:.2f}% < 40%，财务结构相对稳健。",
                dimension="偿债",
            )
        )
    if not financial and current is not None and current >= 2:
        strengths.append(
            _item(
                code="CURRENT_STRONG",
                severity="strength",
                metric="流动比率",
                value=current,
                threshold=">=2",
                title="短期偿债能力较好",
                detail=f"流动比率 {current:.2f} ≥ 2，流动性缓冲较充足。",
                dimension="偿债",
            )
        )
    elif not financial and current is not None and current >= 1.5:
        strengths.append(
            _item(
                code="CURRENT_OK",
                severity="strength",
                metric="流动比率",
                value=current,
                threshold=">=1.5",
                title="短期偿债能力尚可",
                detail=f"流动比率 {current:.2f} ≥ 1.5。",
                dimension="偿债",
            )
        )

    if ni_growth is not None and ni_growth >= 20:
        strengths.append(
            _item(
                code="NI_GROW_STRONG",
                severity="strength",
                metric="净利润增长率(%)",
                value=ni_growth,
                threshold=">=20",
                title="利润增长强劲",
                detail=f"净利润增长 {ni_growth:.2f}% ≥ 20%，成长性突出。",
                dimension="成长",
            )
        )
    elif ni_growth is not None and ni_growth >= 5:
        strengths.append(
            _item(
                code="NI_GROW_OK",
                severity="strength",
                metric="净利润增长率(%)",
                value=ni_growth,
                threshold=">=5",
                title="利润温和增长",
                detail=f"净利润增长 {ni_growth:.2f}% ≥ 5%。",
                dimension="成长",
            )
        )

    if rev_growth is not None and rev_growth >= 15:
        strengths.append(
            _item(
                code="REV_GROW_STRONG",
                severity="strength",
                metric="主营业务收入增长率(%)",
                value=rev_growth,
                threshold=">=15",
                title="营收增长较好",
                detail=f"营收增长 {rev_growth:.2f}% ≥ 15%，需求扩张较明显。",
                dimension="成长",
            )
        )
    elif rev_growth is not None and rev_growth >= 5:
        strengths.append(
            _item(
                code="REV_GROW_OK",
                severity="strength",
                metric="主营业务收入增长率(%)",
                value=rev_growth,
                threshold=">=5",
                title="营收温和增长",
                detail=f"营收增长 {rev_growth:.2f}% ≥ 5%。",
                dimension="成长",
            )
        )

    if not financial and ocf_ps is not None and ocf_ps > 0:
        strengths.append(
            _item(
                code="OCF_POS",
                severity="strength",
                metric="每股经营性现金流(元)",
                value=ocf_ps,
                threshold=">0",
                title="经营现金流为正",
                detail=f"每股经营性现金流 {ocf_ps:.4f} > 0，经营造血能力尚可。",
                dimension="现金流",
            )
        )
    if eps is not None and eps > 0:
        strengths.append(
            _item(
                code="EPS_POS",
                severity="strength",
                metric="摊薄每股收益(元)",
                value=eps,
                threshold=">0",
                title="每股收益为正",
                detail=f"摊薄每股收益 {eps:.4f} > 0。",
                dimension="盈利",
            )
        )

    # ----- Risks & weaknesses (cons) -----
    if debt is not None:
        if financial:
            if debt >= 95:
                highs.append(
                    _item(
                        code="DEBT_EXTREME_FI",
                        severity="high",
                        metric="资产负债率(%)",
                        value=debt,
                        threshold=">=95（金融业）",
                        title="金融业杠杆极端偏高",
                        detail=f"资产负债率 {debt:.2f}% 达金融业极端阈值，需核对资本充足与监管指标。",
                        dimension="偿债",
                    )
                )
            elif debt >= 92:
                weaknesses.append(
                    _item(
                        code="DEBT_HIGH_FI",
                        severity="medium",
                        metric="资产负债率(%)",
                        value=debt,
                        threshold=">=92（金融业）",
                        title="金融业杠杆偏高",
                        detail=f"资产负债率 {debt:.2f}% 偏高，需关注资本与资产质量。",
                        dimension="偿债",
                    )
                )
            else:
                watch.append(
                    _item(
                        code="DEBT_NOTE_FI",
                        severity="watch",
                        metric="资产负债率(%)",
                        value=debt,
                        threshold="金融业参考",
                        title="金融业高杠杆属常见结构",
                        detail=f"资产负债率 {debt:.2f}%；金融业杠杆与实体企业不可直接横向对比。",
                        dimension="偿债",
                    )
                )
        else:
            if debt >= 70:
                highs.append(
                    _item(
                        code="DEBT_HIGH",
                        severity="high",
                        metric="资产负债率(%)",
                        value=debt,
                        threshold=">=70",
                        title="资产负债率过高",
                        detail=f"资产负债率 {debt:.2f}% ≥ 70%，偿债与再融资压力显著。",
                        dimension="偿债",
                    )
                )
            elif debt >= 60:
                weaknesses.append(
                    _item(
                        code="DEBT_ELEVATED",
                        severity="medium",
                        metric="资产负债率(%)",
                        value=debt,
                        threshold=">=60",
                        title="资产负债率偏高",
                        detail=f"资产负债率 {debt:.2f}% ≥ 60%，财务弹性一般。",
                        dimension="偿债",
                    )
                )

    if not financial:
        if current is not None and current < 1.0:
            highs.append(
                _item(
                    code="CURRENT_LOW",
                    severity="high",
                    metric="流动比率",
                    value=current,
                    threshold="<1.0",
                    title="流动比率过低",
                    detail=f"流动比率 {current:.2f} < 1.0，短期偿债能力不足风险高。",
                    dimension="偿债",
                )
            )
        elif current is not None and current < 1.2:
            weaknesses.append(
                _item(
                    code="CURRENT_WEAK",
                    severity="medium",
                    metric="流动比率",
                    value=current,
                    threshold="<1.2",
                    title="流动比率偏弱",
                    detail=f"流动比率 {current:.2f} < 1.2，短期流动性一般。",
                    dimension="偿债",
                )
            )
        if quick is not None and quick < 0.5:
            highs.append(
                _item(
                    code="QUICK_LOW",
                    severity="high",
                    metric="速动比率",
                    value=quick,
                    threshold="<0.5",
                    title="速动比率过低",
                    detail=f"速动比率 {quick:.2f} < 0.5，剔除存货后偿债能力很弱。",
                    dimension="偿债",
                )
            )
        elif quick is not None and quick < 0.8:
            weaknesses.append(
                _item(
                    code="QUICK_WEAK",
                    severity="medium",
                    metric="速动比率",
                    value=quick,
                    threshold="<0.8",
                    title="速动比率偏弱",
                    detail=f"速动比率 {quick:.2f} < 0.8。",
                    dimension="偿债",
                )
            )

    if roe is not None and roe < 0:
        highs.append(
            _item(
                code="ROE_NEG",
                severity="high",
                metric="净资产收益率(%)",
                value=roe,
                threshold="<0",
                title="净资产收益率为负",
                detail=f"ROE {roe:.2f}% < 0，股东回报为负。",
                dimension="盈利",
            )
        )
    elif roe is not None and roe < 3:
        weaknesses.append(
            _item(
                code="ROE_LOW",
                severity="medium",
                metric="净资产收益率(%)",
                value=roe,
                threshold="<3",
                title="净资产收益率偏低",
                detail=f"ROE {roe:.2f}% < 3%，盈利能力偏弱。",
                dimension="盈利",
            )
        )

    if npm is not None and npm < 0:
        highs.append(
            _item(
                code="NPM_NEG",
                severity="high",
                metric="销售净利率(%)",
                value=npm,
                threshold="<0",
                title="销售净利率为负",
                detail=f"销售净利率 {npm:.2f}% < 0，主业盈利承压。",
                dimension="盈利",
            )
        )
    if gpm is not None and not financial and gpm < 5:
        weaknesses.append(
            _item(
                code="GPM_LOW",
                severity="medium",
                metric="销售毛利率(%)",
                value=gpm,
                threshold="<5",
                title="毛利率过低",
                detail=f"销售毛利率 {gpm:.2f}% < 5%，成本或定价压力大。",
                dimension="盈利",
            )
        )

    if ni_growth is not None and ni_growth <= -50:
        highs.append(
            _item(
                code="NI_CRASH",
                severity="high",
                metric="净利润增长率(%)",
                value=ni_growth,
                threshold="<=-50",
                title="净利润大幅下滑",
                detail=f"净利润增长 {ni_growth:.2f}% ≤ -50%，盈利急剧恶化。",
                dimension="成长",
            )
        )
    elif ni_growth is not None and ni_growth <= -20:
        weaknesses.append(
            _item(
                code="NI_DOWN",
                severity="medium",
                metric="净利润增长率(%)",
                value=ni_growth,
                threshold="<=-20",
                title="净利润明显下滑",
                detail=f"净利润增长 {ni_growth:.2f}% ≤ -20%。",
                dimension="成长",
            )
        )

    if rev_growth is not None and rev_growth <= -30:
        highs.append(
            _item(
                code="REV_CRASH",
                severity="high",
                metric="主营业务收入增长率(%)",
                value=rev_growth,
                threshold="<=-30",
                title="营收大幅萎缩",
                detail=f"营收增长 {rev_growth:.2f}% ≤ -30%。",
                dimension="成长",
            )
        )
    elif rev_growth is not None and rev_growth <= -10:
        weaknesses.append(
            _item(
                code="REV_DOWN",
                severity="medium",
                metric="主营业务收入增长率(%)",
                value=rev_growth,
                threshold="<=-10",
                title="营收下滑",
                detail=f"营收增长 {rev_growth:.2f}% ≤ -10%，增长动能转弱。",
                dimension="成长",
            )
        )

    if ocf_ps is not None and not financial and ocf_ps < 0:
        highs.append(
            _item(
                code="OCF_NEG",
                severity="high",
                metric="每股经营性现金流(元)",
                value=ocf_ps,
                threshold="<0",
                title="经营现金流为负",
                detail=f"每股经营性现金流 {ocf_ps:.4f} < 0，造血能力不足。",
                dimension="现金流",
            )
        )
    elif ocf_ps is not None and financial and ocf_ps < -20:
        weaknesses.append(
            _item(
                code="OCF_NEG_FI",
                severity="medium",
                metric="每股经营性现金流(元)",
                value=ocf_ps,
                threshold="<-20（金融业）",
                title="金融业经营现金流波动大",
                detail=f"每股经营性现金流 {ocf_ps:.4f}；金融业波动常见，仍建议对照监管口径。",
                dimension="现金流",
            )
        )

    if not financial:
        if main_profit_share is not None and main_profit_share < 0:
            highs.append(
                _item(
                    code="MAIN_PROFIT_NEG",
                    severity="high",
                    metric="主营利润比重",
                    value=main_profit_share,
                    threshold="<0",
                    title="主营利润比重为负",
                    detail=f"主营利润比重 {main_profit_share:.2f} < 0，盈利质量存疑。",
                    dimension="盈利质量",
                )
            )
        if non_main_share is not None and non_main_share >= 50:
            weaknesses.append(
                _item(
                    code="NON_MAIN_HIGH",
                    severity="medium",
                    metric="非主营比重",
                    value=non_main_share,
                    threshold=">=50",
                    title="非主营业务占比过高",
                    detail=f"非主营比重 {non_main_share:.2f}% ≥ 50%，利润或依赖非经常项目。",
                    dimension="盈利质量",
                )
            )

    def _sort_key(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return sorted(items, key=lambda f: (f["dimension"], f["code"]))

    strengths = _sort_key(strengths)
    weaknesses = _sort_key(weaknesses)
    highs = _sort_key(highs)
    watch = _sort_key(watch)

    # Quality score: deterministic blend of pros/cons.
    q = 50
    q += 8 * len(strengths)
    q -= 18 * len(highs)
    q -= 8 * len(weaknesses)
    if financial:
        q += 2  # slight offset: FI leverage notes shouldn't dominate
    q = max(0, min(100, q))
    if highs:
        quality: Quality = "stressed"
    elif q >= 70:
        quality = "strong"
    elif q >= 45:
        quality = "balanced"
    else:
        quality = "weak"

    findings = highs + weaknesses + watch + strengths
    report_date = fields.get("report_date")
    fingerprint = "|".join(
        [str(report_date or ""), f"Q:{quality}:{q}"]
        + [f"{f['code']}:{f['severity']}:{f['value']}" for f in findings]
    )
    snapshot = {
        k: v
        for k, v in {
            "资产负债率(%)": debt,
            "流动比率": current,
            "速动比率": quick,
            "净资产收益率(%)": roe,
            "销售净利率(%)": npm,
            "销售毛利率(%)": gpm,
            "净利润增长率(%)": ni_growth,
            "主营业务收入增长率(%)": rev_growth,
            "每股经营性现金流(元)": ocf_ps,
            "摊薄每股收益(元)": eps,
        }.items()
        if v is not None
    }

    return {
        "report_date": report_date,
        "industry": industry or None,
        "is_financial": financial,
        "findings": findings,
        "strengths": strengths,
        "weaknesses": weaknesses,
        "high_risks": highs,
        "medium_risks": weaknesses,  # alias for scorecard compatibility
        "watch_items": watch,
        "has_high_risk": bool(highs),
        "high_risk_count": len(highs),
        "quality": quality,
        "quality_label": _QUALITY_LABEL[quality],
        "quality_score": int(q),
        "available": True,
        "fingerprint": fingerprint,
        "snapshot": snapshot,
    }


def format_risk_banner(analysis: dict[str, Any], *, cite: str = "") -> list[str]:
    """Prominent markdown lines for high risks only (empty if none)."""
    highs = list(analysis.get("high_risks") or [])
    if not highs:
        return []
    suffix = f" {cite}" if cite else ""
    lines = [
        "> ## ⚠️ 高风险警示（规则锁定，同报表结果一致）",
        (
            f"> **共 {len(highs)} 项高风险**，来自报表期 "
            f"`{analysis.get('report_date') or '—'}`："
            f"基本面总评 **{analysis.get('quality_label') or '—'}**{suffix}"
        ),
    ]
    for item in highs:
        lines.append(
            f"> - **【高风险·{item['code']}】** {item['title']}："
            f"{item['detail']}{suffix}"
        )
    lines.append(">")
    return lines


def format_fundamental_analysis_section(
    analysis: dict[str, Any],
    *,
    cite: str,
) -> list[str]:
    """Markdown: full fundamental pros/cons + risks (locked rules)."""
    lines: list[str] = [
        "### 基本面优劣解读（规则引擎）",
        "_从盈利、偿债、成长、现金流等维度解读同一份报表；"
        "优劣与高风险均由固定阈值锁定，同报表多次分析应基本一致。_",
    ]
    if not analysis.get("available"):
        lines.append(f"- 无可用报表字段，无法做基本面解读。 {cite}")
        return lines

    lines.append(
        f"- 报表期：`{analysis.get('report_date') or '—'}`；"
        f"行业口径：{'金融业差异化' if analysis.get('is_financial') else '一般企业'}；"
        f"**总评：{analysis.get('quality_label')}**"
        f"（评分 {analysis.get('quality_score')}） {cite}"
    )

    snap = analysis.get("snapshot") or {}
    if snap:
        lines.append("")
        lines.append("#### 核心读数摘要")
        for key, value in snap.items():
            if isinstance(value, float):
                lines.append(f"- {key}：{_fmt_num(value)} {cite}")
            else:
                lines.append(f"- {key}：{value} {cite}")

    lines.append("")
    lines.append("#### 优势（基本面亮点）")
    if analysis.get("strengths"):
        for item in analysis["strengths"]:
            lines.append(
                f"- **【优势·{item['dimension']}】** {item['title']}："
                f"{item['detail']} {cite}"
            )
    else:
        lines.append(f"- 按现行阈值未识别出显著优势项。 {cite}")

    lines.append("")
    lines.append("#### 不足与制约")
    if analysis.get("weaknesses"):
        for item in analysis["weaknesses"]:
            lines.append(
                f"- **【不足·{item['dimension']}】** {item['title']}："
                f"{item['detail']} {cite}"
            )
    else:
        lines.append(f"- 按现行阈值未识别出中等强度的不足项。 {cite}")

    if analysis.get("has_high_risk"):
        lines.append("")
        lines.append("#### 🚨 高风险（必须重点提醒）")
        for item in analysis["high_risks"]:
            lines.append(
                f"- **【高风险·{item['dimension']}】** `{item['metric']}`="
                f"{item['value']}（阈值 {item['threshold']}）— {item['detail']} {cite}"
            )

    if analysis.get("watch_items"):
        lines.append("")
        lines.append("#### 口径提示")
        for item in analysis["watch_items"]:
            lines.append(f"- 【提示】{item['detail']} {cite}")

    lines.append("")
    lines.append("#### 注意事项")
    lines.extend(
        [
            f"- 以上为单期报表的结构化解读，优劣并列；有高风险时必须优先处理。 {cite}",
            f"- 指标存在披露滞后与行业差异；金融业杠杆等指标勿与实体企业简单对比。 {cite}",
            f"- 同报表字段下优势/不足/高风险清单应保持一致，叙述不得否认已锁定高风险。 {cite}",
        ]
    )
    return lines


def format_fundamental_risk_section(
    analysis: dict[str, Any],
    *,
    cite: str,
) -> list[str]:
    """Backward-compatible alias."""
    return format_fundamental_analysis_section(analysis, cite=cite)


def _fmt_num(value: float) -> str:
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return text
