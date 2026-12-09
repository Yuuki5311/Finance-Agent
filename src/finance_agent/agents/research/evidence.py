"""Deterministic evidence gather for research pipeline."""

from __future__ import annotations

import logging
from datetime import date, timedelta
from uuid import UUID

from finance_agent.agents.fundamental_risk import (
    analyze_fundamentals,
    format_fundamental_analysis_section,
    format_risk_banner,
)
from finance_agent.agents.investment_scorecard import enrich_evidence, score_investment
from finance_agent.agents.nodes.fetch_and_report import (
    LOOKBACK_DAYS,
    _fmt,
    _pick_fund_rows,
    _profile_highlights,
    _source_ref,
)
from finance_agent.agents.research.state import ResearchState
from finance_agent.signals.models import SourceRef
from finance_agent.tools.market_tools import (
    get_announcements_tool,
    get_bars_tool,
    get_company_context_tool,
    get_fundamentals_tool,
)

logger = logging.getLogger(__name__)


async def gather_evidence(state: ResearchState) -> dict:
    job_id = UUID(state["job_id"])
    ticker = state["ticker"]
    as_of = state["as_of"]
    start = (date.fromisoformat(as_of) - timedelta(days=LOOKBACK_DAYS)).isoformat()

    payloads: list[dict] = []
    sources: list[SourceRef] = []
    lines: list[str] = [
        f"# {ticker} 单标投研报告",
        f"_分析基准日：{as_of}；价格回看约 {LOOKBACK_DAYS} 个自然日_",
        "",
        "> 本报告**着重分析财务报表与公司基本面优劣**（优势与不足），"
        "并结合行情、公告与公开信息；含多视角、有界多空辩论与风险门禁。"
        "同报表多次分析的基本面结论应基本一致。不构成投资承诺。",
        "",
    ]

    bars_args = {"ticker": ticker, "start": start, "end": as_of, "adjust": "qfq"}
    bars_payload = await get_bars_tool(job_id, ticker, start, as_of, "qfq")
    bars = bars_payload["data"]
    if not bars:
        raise ValueError(f"No price bars returned for {ticker} between {start} and {as_of}")
    payloads.append({"tool": "get_bars", "args": bars_args, **bars_payload})
    bars_idx = len(sources) + 1
    sources.append(_source_ref(bars_idx, "get_bars", bars_args, bars_payload))

    first, last = bars[0], bars[-1]
    ref = f"[{bars_idx}]"
    window_high = max(b["high"] for b in bars)
    window_low = min(b["low"] for b in bars)
    change_pct: float | None = None
    if first["close"]:
        change_pct = (last["close"] / first["close"] - 1) * 100

    lines += [
        "## 一、行情与价格行为",
        f"- 最新收盘（{last['trade_date']}）：{_fmt(last['close'])} {ref}",
        f"- 窗口高点（{first['trade_date']} ~ {last['trade_date']}）：{_fmt(window_high)} {ref}",
        f"- 窗口低点：{_fmt(window_low)} {ref}",
    ]
    if change_pct is not None:
        lines.append(f"- 窗口涨跌幅（收盘对收盘）：{change_pct:.2f}% {ref}")
    lines.append(f"- 最新成交量：{_fmt(last['volume'])} {ref}")
    if last.get("amount") is not None:
        lines.append(f"- 最新成交额：{_fmt(last['amount'])} {ref}")
    turn = last.get("turnover_rate")
    if turn is not None:
        lines.append(f"- 最新换手率：{float(turn):.2f}% {ref}")
    lines.append("")

    fund_args = {"ticker": ticker, "as_of": as_of}
    fund_fields: dict = {}
    fund_payload = None
    try:
        fund_payload = await get_fundamentals_tool(job_id, ticker, as_of)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Fundamentals unavailable for %s: %s", ticker, exc)

    ctx_args = {"ticker": ticker}
    profile: dict[str, str] = {}
    headlines: list[dict] = []
    ctx_payload = None
    try:
        ctx_payload = await get_company_context_tool(job_id, ticker)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Company context unavailable for %s: %s", ticker, exc)

    if ctx_payload and isinstance(ctx_payload.get("data"), dict):
        profile = dict(ctx_payload["data"].get("profile") or {})
        headlines = list(ctx_payload["data"].get("headlines") or [])

    industry_label = profile.get("行业") or profile.get("所属行业") or ""
    if fund_payload and fund_payload.get("data"):
        fund_fields = dict(fund_payload["data"])
    fund_risk = analyze_fundamentals(fund_fields, industry=industry_label)

    lines.append("## 二、财报与基本面优劣分析（重点）")
    lines.append(
        "_着重解读财务报表与公司基本面的优势与不足；"
        "若存在高风险则重点提醒。同报表多次分析的优劣与高风险结论应基本一致。_"
    )
    fidx: int | None = None
    if fund_payload and fund_fields:
        payloads.append({"tool": "get_fundamentals", "args": fund_args, **fund_payload})
        fidx = len(sources) + 1
        sources.append(_source_ref(fidx, "get_fundamentals", fund_args, fund_payload))
        cite = f"[{fidx}]"
        lines.append(
            f"- 报表期：{fund_fields.get('report_date') or '—'}；"
            f"基本面总评：**{fund_risk.get('quality_label') or '—'}** {cite}"
        )
        lines.append("")
        lines.append("### 关键财务指标")
        for key, value in _pick_fund_rows(fund_fields):
            lines.append(f"- {key}：{_fmt(value)} {cite}")
        lines.append("")
        lines.extend(format_fundamental_analysis_section(fund_risk, cite=cite))
    else:
        lines.append("- 财报/基本面数据暂不可用（可能未配置 fundamentals 或上游接口失败）。")
        lines.extend(format_fundamental_analysis_section(fund_risk, cite=""))
    lines.append("")

    if fund_risk.get("has_high_risk") and fidx is not None:
        banner = format_risk_banner(fund_risk, cite=f"[{fidx}]")
        lines[5:5] = banner + [""]

    lines.append("## 三、公司画像与行业")
    if ctx_payload and isinstance(ctx_payload.get("data"), dict):
        payloads.append({"tool": "get_company_context", "args": ctx_args, **ctx_payload})
        cidx = len(sources) + 1
        sources.append(_source_ref(cidx, "get_company_context", ctx_args, ctx_payload))
        highlights = _profile_highlights(profile)
        ctx_note = (ctx_payload.get("meta") or {}).get("note")
        if highlights:
            for key, value in highlights:
                lines.append(f"- {key}：{value} [{cidx}]")
        else:
            lines.append(f"- 公司画像字段为空 [{cidx}]")
        if ctx_note:
            lines.append(f"- 数据备注：{ctx_note} [{cidx}]")
        lines.append("")
        lines.append("## 四、近期板块 / 行业热点")
        if headlines:
            for item in headlines:
                title = item.get("title") or ""
                kind = item.get("kind") or ""
                published = item.get("published_at") or ""
                prefix = {
                    "related_industry": "所属行业·近半年",
                    "industry_rank": "近半年涨幅居前",
                    "related_concept": "关联概念",
                }.get(kind, "热点")
                suffix = f"（{published}）" if published else ""
                lines.append(f"- 【{prefix}】{title}{suffix} [{cidx}]")
        else:
            lines.append(f"- 未检索到可用板块/行业热点 [{cidx}]")
    else:
        lines.append("- 公司画像/行业信息暂不可用。")
        lines.append("")
        lines.append("## 四、近期板块 / 行业热点")
        lines.append("- 板块/行业热点数据暂不可用。")
    lines.append("")

    ann_args = {"ticker": ticker, "limit": 8}
    ann_items: list[dict] = []
    try:
        ann_payload = await get_announcements_tool(job_id, ticker, limit=8)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Announcements unavailable for %s: %s", ticker, exc)
        ann_payload = None

    lines.append("## 五、公司公告")
    if ann_payload and ann_payload["data"]:
        payloads.append({"tool": "search_announcements", "args": ann_args, **ann_payload})
        aidx = len(sources) + 1
        sources.append(_source_ref(aidx, "search_announcements", ann_args, ann_payload))
        ann_items = list(ann_payload["data"])
        for item in ann_items[:8]:
            title = item.get("title") or "(无标题)"
            published = item.get("published_at") or ""
            suffix = f"（{published}）" if published else ""
            lines.append(f"- {title}{suffix} [{aidx}]")
    else:
        lines.append("- 公告数据暂不可用。")
    lines.append("")

    context_text = (state.get("context_text") or "").strip()
    attachments = list(state.get("attachments") or [])
    if context_text or attachments:
        lines.append("## 六、用户补充上下文")
        if context_text:
            ctx_idx = len(sources) + 1
            sources.append(
                SourceRef(
                    index=ctx_idx,
                    tool="user_context",
                    args_preview="context_text",
                    source="user",
                    as_of=as_of,
                    tool_call_id=f"user-context-{job_id}",
                )
            )
            lines.append(f"- 补充说明 [{ctx_idx}]：")
            for paragraph in context_text.splitlines() or [context_text]:
                lines.append(f"  {paragraph} [{ctx_idx}]")
        for attachment in attachments:
            name = str(attachment.get("filename") or "attachment")
            body = str(attachment.get("text") or "").strip()
            att_idx = len(sources) + 1
            sources.append(
                SourceRef(
                    index=att_idx,
                    tool="user_attachment",
                    args_preview=name[:200],
                    source="user",
                    as_of=as_of,
                    tool_call_id=f"user-file-{job_id}-{att_idx}",
                )
            )
            lines.append(f"- 附件 `{name}` [{att_idx}]：")
            if body:
                for paragraph in body.splitlines()[:80]:
                    lines.append(f"  {paragraph} [{att_idx}]")
            else:
                lines.append(f"  （空）[{att_idx}]")
        lines.append("")

    evidence = enrich_evidence(
        {
            "ticker": ticker,
            "as_of": as_of,
            "latest_close": last["close"],
            "latest_trade_date": last["trade_date"],
            "window_change_pct": round(change_pct, 4) if change_pct is not None else None,
            "window_high": window_high,
            "window_low": window_low,
            "bars_source": f"[{bars_idx}]",
            "has_fundamentals": bool(fund_fields),
            "fundamentals_sample": {
                k: fund_fields[k] for k, _ in _pick_fund_rows(fund_fields)[:8]
            }
            if fund_fields
            else {},
            "fundamental_report_date": fund_risk.get("report_date"),
            "fundamental_fingerprint": fund_risk.get("fingerprint"),
            "fundamental_quality": fund_risk.get("quality"),
            "fundamental_quality_label": fund_risk.get("quality_label"),
            "fundamental_quality_score": fund_risk.get("quality_score"),
            "fundamental_has_high_risk": bool(fund_risk.get("has_high_risk")),
            "fundamental_high_risk_count": int(fund_risk.get("high_risk_count") or 0),
            "fundamental_medium_risk_count": len(fund_risk.get("medium_risks") or []),
            "fundamental_high_risk_titles": [
                str(item.get("title") or "")
                for item in (fund_risk.get("high_risks") or [])
            ],
            "fundamental_high_risk_codes": [
                str(item.get("code") or "")
                for item in (fund_risk.get("high_risks") or [])
            ],
            "fundamental_strength_titles": [
                str(item.get("title") or "")
                for item in (fund_risk.get("strengths") or [])
            ],
            "fundamental_weakness_titles": [
                str(item.get("title") or "")
                for item in (fund_risk.get("weaknesses") or [])
            ],
            "fundamental_snapshot": fund_risk.get("snapshot") or {},
            "industry_profile": dict(_profile_highlights(profile)[:8]),
            "has_headlines": bool(headlines),
            "headlines": [h.get("title") for h in headlines[:5]],
            "headline_items": [
                {
                    "kind": h.get("kind"),
                    "title": h.get("title"),
                    "half_year_pct": h.get("half_year_pct"),
                    "half_year_rank": h.get("half_year_rank"),
                    "half_year_universe": h.get("half_year_universe"),
                }
                for h in headlines[:8]
            ],
            "has_announcements": bool(ann_items),
            "announcement_titles": [a.get("title") for a in ann_items[:5]],
            "user_context_present": bool(context_text or attachments),
        }
    )
    scorecard = score_investment(evidence)

    return {
        "tool_payloads": payloads,
        "sources": [s.model_dump() for s in sources],
        "evidence": evidence,
        "factual_markdown": "\n".join(lines),
        "fund_risk": {
            "fingerprint": fund_risk.get("fingerprint"),
            "report_date": fund_risk.get("report_date"),
            "quality": fund_risk.get("quality"),
            "quality_label": fund_risk.get("quality_label"),
            "quality_score": fund_risk.get("quality_score"),
            "has_high_risk": bool(fund_risk.get("has_high_risk")),
            "high_risk_count": int(fund_risk.get("high_risk_count") or 0),
            "high_risk_codes": [f.get("code") for f in (fund_risk.get("high_risks") or [])],
            "strength_codes": [f.get("code") for f in (fund_risk.get("strengths") or [])],
            "weakness_codes": [f.get("code") for f in (fund_risk.get("weaknesses") or [])],
        },
        "scorecard": scorecard,
        "view_reports": {},
    }
