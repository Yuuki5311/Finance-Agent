"""Fetch market/fundamental/news evidence and produce an investment research report.

Inspired by FinRobot (numbers from tools, narration from LLM),
stock-fundamental-analysis-tool (value / watch / pass style verdict),
and stock-analyst (markdown investment memo).
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, timedelta
from uuid import UUID

from finance_agent.agents.fundamental_risk import (
    analyze_fundamentals,
    format_fundamental_analysis_section,
    format_risk_banner,
)
from finance_agent.agents.investment_scorecard import (
    enrich_evidence,
    score_investment,
    template_narrative,
)
from finance_agent.agents.state import SingleStockState
from finance_agent.llm.gateway import LlmRoute, complete_json
from finance_agent.signals.models import SourceRef
from finance_agent.tools.market_tools import (
    get_announcements_tool,
    get_bars_tool,
    get_company_context_tool,
    get_fundamentals_tool,
)

logger = logging.getLogger(__name__)

LOOKBACK_DAYS = 180
_CITE_RE = re.compile(r"\[(\d+)\]")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_TICKER_RE = re.compile(r"\d{6}\.(?:SH|SZ)")
_DECIMAL_RE = re.compile(r"\d+\.\d+")

_FUND_PRIORITY = (
    "report_date",
    "摊薄每股收益(元)",
    "每股收益_调整后(元)",
    "每股净资产_调整后(元)",
    "净资产收益率(%)",
    "净资产收益率",
    "加权净资产收益率(%)",
    "销售净利率(%)",
    "销售毛利率(%)",
    "主营业务收入增长率(%)",
    "净利润增长率(%)",
    "资产负债率(%)",
    "流动比率",
    "速动比率",
    "每股经营性现金流(元)",
    "主营利润比重",
    "非主营比重",
)

# Narrative-only schema: suitability/horizon are locked by the scorecard.
_MEMO_NARRATIVE_SCHEMA = {
    "type": "object",
    "required": [
        "executive_summary",
        "horizon_rationale",
        "bull_points",
        "bear_points",
        "key_risks",
        "catalysts",
        "conclusion",
    ],
    "properties": {
        "executive_summary": {"type": "string"},
        "horizon_rationale": {"type": "string"},
        "bull_points": {"type": "array", "items": {"type": "string"}},
        "bear_points": {"type": "array", "items": {"type": "string"}},
        "key_risks": {"type": "array", "items": {"type": "string"}},
        "catalysts": {"type": "array", "items": {"type": "string"}},
        "conclusion": {"type": "string"},
    },
}

_SUITABILITY_LABEL = {
    "suitable": "相对适合关注/配置",
    "cautious": "需谨慎，宜小仓位或观望",
    "unsuitable": "现阶段不建议投资",
}
_HORIZON_LABEL = {
    "long_term": "偏长线（以基本面与持有期为主）",
    "short_term": "偏短线（以交易与事件驱动为主）",
    "mixed": "可长短结合，需分仓管理",
    "avoid": "暂不宜介入",
}


def assert_no_unsourced_numbers(report: str, sources: list[dict]) -> None:
    """Phase 1 check: every [n] must have a sources entry, and when sources exist,
    any line with a price-like decimal must carry a [n] citation."""
    known = {int(s["index"]) for s in sources}
    for n in (int(m) for m in _CITE_RE.findall(report)):
        if n not in known:
            raise ValueError(f"Report cites [{n}] but no matching source exists")
    if not sources:
        return
    # Qualitative investment memo may paraphrase without re-citing every figure.
    factual = report.split("## 投资判断")[0]
    for line in factual.splitlines():
        stripped = _TICKER_RE.sub("", _DATE_RE.sub("", line))
        if _DECIMAL_RE.search(_CITE_RE.sub("", stripped)) and not _CITE_RE.search(line):
            raise ValueError(f"Unsourced number in report line: {line!r}")


def _fmt(value: object) -> str:
    if isinstance(value, float):
        return f"{value:,.4f}".rstrip("0").rstrip(".")
    return str(value)


def _source_ref(index: int, tool: str, args: dict, payload: dict) -> SourceRef:
    return SourceRef(
        index=index,
        tool=tool,
        args_preview=json.dumps(args, ensure_ascii=False, sort_keys=True)[:200],
        source=str(payload["meta"].get("source", "")),
        as_of=str(payload["meta"].get("as_of", "")),
        tool_call_id=payload["tool_call_id"],
    )


def _pick_fund_rows(fields: dict) -> list[tuple[str, object]]:
    rows: list[tuple[str, object]] = []
    seen: set[str] = set()
    for key in _FUND_PRIORITY:
        if key in fields and fields[key] is not None:
            rows.append((key, fields[key]))
            seen.add(key)
    for key, value in fields.items():
        if key in seen or value is None:
            continue
        if len(rows) >= 14:
            break
        rows.append((str(key), value))
    return rows


def _profile_highlights(profile: dict[str, str]) -> list[tuple[str, str]]:
    preferred = (
        "行业",
        "所属行业",
        "股票简称",
        "公司名称",
        "所属市场",
        "总市值",
        "流通市值",
        "市盈率",
        "市盈率-动态",
        "市净率",
        "营业收入",
        "净利润",
        "毛利率",
        "资产负债率",
        "上市时间",
        "主营业务",
        "产品类型",
        "经营范围",
    )
    out: list[tuple[str, str]] = []
    for key in preferred:
        if key in profile and profile[key]:
            out.append((key, profile[key]))
    if not out:
        for key, value in list(profile.items())[:10]:
            out.append((key, value))
    return out[:12]


def _memo_from_scorecard(
    evidence: dict,
    verdict: dict,
    narrative: dict,
    *,
    source: str,
) -> dict:
    locked_high = [str(x) for x in (evidence.get("fundamental_high_risk_titles") or [])]
    key_risks = [str(x) for x in (narrative.get("key_risks") or [])]
    # Ensure locked high risks appear first and are not dropped by the model.
    merged_risks: list[str] = []
    for title in locked_high:
        tag = f"【高风险】{title}"
        if not any(title in r for r in merged_risks):
            merged_risks.append(tag if "高风险" not in title else title)
    for r in key_risks:
        if any(r == m or r in m or m in r for m in merged_risks):
            continue
        merged_risks.append(r)
    return {
        "executive_summary": str(narrative.get("executive_summary") or ""),
        "suitability": verdict["suitability"],
        "horizon": verdict["horizon"],
        "horizon_rationale": str(narrative.get("horizon_rationale") or ""),
        "bull_points": [str(x) for x in (narrative.get("bull_points") or [])],
        "bear_points": [str(x) for x in (narrative.get("bear_points") or [])],
        "key_risks": merged_risks[:8],
        "catalysts": [str(x) for x in (narrative.get("catalysts") or [])],
        "conclusion": str(narrative.get("conclusion") or ""),
        "score": verdict.get("score"),
        "drivers": list(verdict.get("drivers") or []),
        "data_completeness": verdict.get("data_completeness"),
        "fundamental_has_high_risk": bool(verdict.get("fundamental_has_high_risk")),
        "fundamental_high_risk_count": int(verdict.get("fundamental_high_risk_count") or 0),
        "fundamental_fingerprint": evidence.get("fundamental_fingerprint"),
        "fundamental_quality_label": evidence.get("fundamental_quality_label"),
        "fundamental_quality_score": evidence.get("fundamental_quality_score"),
        "source": source,
    }


async def _llm_investment_memo(job_id: UUID, ticker: str, as_of: str, evidence: dict) -> dict:
    ev = enrich_evidence(evidence)
    verdict = score_investment(ev)
    locked = {
        "suitability": verdict["suitability"],
        "horizon": verdict["horizon"],
        "score": verdict["score"],
        "drivers": verdict["drivers"],
        "data_completeness": verdict["data_completeness"],
    }
    locked_risks = list(ev.get("fundamental_high_risk_titles") or [])
    locked_strengths = list(ev.get("fundamental_strength_titles") or [])
    locked_weaknesses = list(ev.get("fundamental_weakness_titles") or [])
    user = (
        f"标的: {ticker}\n分析日: {as_of}\n"
        f"已锁定档位(不可更改): {json.dumps(locked, ensure_ascii=False)}\n"
        f"已锁定基本面总评: {ev.get('fundamental_quality_label')}\n"
        f"已锁定优势: {json.dumps(locked_strengths, ensure_ascii=False)}\n"
        f"已锁定不足: {json.dumps(locked_weaknesses, ensure_ascii=False)}\n"
        f"已锁定报表高风险(不可遗漏或否认): {json.dumps(locked_risks, ensure_ascii=False)}\n"
        f"证据摘要(JSON):\n{json.dumps(ev, ensure_ascii=False)}\n\n"
        "请只输出叙述性备忘录 JSON（不要输出 suitability/horizon）。"
        "文案必须与已锁定档位一致；**着重分析财报与基本面优劣**（优势与不足都要写到），"
        "不要写成只列风险；若存在已锁定高风险，必须在 key_risks 最前面重点提醒。"
        "bull_points 优先对应已锁定优势；bear_points 对应不足；"
        "bull_points/bear_points/key_risks/catalysts 各 2-5 条中文要点。"
        "热点证据优先使用近半年所属行业/板块涨跌；不要把上涨家数当核心依据。"
        "不要编造未在证据中出现的具体数字或未锁定的高风险；如需引用数字请保留 [n]。"
        "这不是投资建议承诺，措辞保持审慎。"
    )
    try:
        raw = await complete_json(
            LlmRoute.lite,
            (
                "你是 A 股投研助手，核心任务是解读财务报表与公司基本面优劣。"
                "数字只能来自用户提供的证据摘要；"
                "suitability/horizon、基本面总评、优势/不足/高风险清单已由规则锁定，"
                "只能解释不能改档；有高风险必须重点提醒且不得否认。"
                "禁止杜撰财报或新闻。"
            ),
            user,
            "single_stock_investment_memo",
            _MEMO_NARRATIVE_SCHEMA,
            job_id=job_id,
            feature="单标分析",
        )
        # Strip any accidental label fields the model might still emit.
        narrative = {
            "executive_summary": raw.get("executive_summary"),
            "horizon_rationale": raw.get("horizon_rationale"),
            "bull_points": raw.get("bull_points"),
            "bear_points": raw.get("bear_points"),
            "key_risks": raw.get("key_risks"),
            "catalysts": raw.get("catalysts"),
            "conclusion": raw.get("conclusion"),
        }
        return _memo_from_scorecard(ev, verdict, narrative, source="scorecard+llm")
    except Exception as exc:  # noqa: BLE001
        logger.info("LLM investment narrative unavailable (%s); using template", exc)
        return _memo_from_scorecard(
            ev,
            verdict,
            template_narrative(ev, verdict),
            source="scorecard+template",
        )


def _append_memo_section(lines: list[str], memo: dict) -> None:
    suit = _SUITABILITY_LABEL.get(memo.get("suitability", ""), memo.get("suitability", ""))
    horizon = _HORIZON_LABEL.get(memo.get("horizon", ""), memo.get("horizon", ""))
    drivers = memo.get("drivers") or []
    driver_line = "；".join(str(d) for d in drivers[:5]) if drivers else "（无）"
    score = memo.get("score")
    completeness = memo.get("data_completeness") or "—"
    score_bit = f"{score} 分" if score is not None else "—"
    high_n = memo.get("fundamental_high_risk_count")
    lines += [
        "## 投资判断",
        f"- **是否适合投资**：{suit}",
        f"- **建议视角**：{horizon}",
        f"- **规则评分**：{score_bit}（完整度 {completeness}）",
        f"- **评分依据**：{driver_line}",
        f"- **基本面总评**：{memo.get('fundamental_quality_label') or '—'}",
        (
            f"- **报表高风险项**：{high_n} 项（详见文首警示与基本面专章）"
            if high_n
            else "- **报表高风险项**：未触发规则高风险"
        ),
        f"- **理由**：{memo.get('horizon_rationale') or '（无）'}",
        "",
        "### 执行摘要",
        memo.get("executive_summary") or "（无）",
        "",
        "### 看多/支撑因素",
    ]
    for item in memo.get("bull_points") or []:
        lines.append(f"- {item}")
    lines += ["", "### 看空/制约因素"]
    for item in memo.get("bear_points") or []:
        lines.append(f"- {item}")
    lines += ["", "### 主要风险"]
    for item in memo.get("key_risks") or []:
        lines.append(f"- {item}")
    lines += ["", "### 潜在催化"]
    for item in memo.get("catalysts") or []:
        lines.append(f"- {item}")
    lines += [
        "",
        "### 结论",
        memo.get("conclusion") or "（无）",
        f"_判断来源：{memo.get('source', 'unknown')}_",
        "",
    ]


async def fetch_and_report(state: SingleStockState) -> dict:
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
        "并结合行情、公告与公开信息；若有高风险则重点提醒。"
        "同报表多次分析的基本面结论应基本一致。不构成投资承诺。",
        "",
    ]

    # --- Price ---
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

    # --- Fetch fundamentals + company context before writing sections ---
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

    # --- Fundamentals (财报指标) ---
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

    # Insert high-risk banner near the top (after title block) when triggered.
    if fund_risk.get("has_high_risk") and fidx is not None:
        banner = format_risk_banner(fund_risk, cite=f"[{fidx}]")
        # After intro quote (first 5 lines) insert banner.
        insert_at = 5
        lines[insert_at:insert_at] = banner + [""]

    # --- Company profile + headlines ---
    lines.append("## 三、公司画像与行业")
    if ctx_payload and isinstance(ctx_payload.get("data"), dict):
        payloads.append({"tool": "get_company_context", "args": ctx_args, **ctx_payload})
        cidx = len(sources) + 1
        sources.append(_source_ref(cidx, "get_company_context", ctx_args, ctx_payload))
        highlights = _profile_highlights(profile)
        ctx_note = (ctx_payload.get("meta") or {}).get("note")
        if highlights:
            for key, value in highlights:
                # Profile values may contain decimals (市盈率等) — always cite.
                lines.append(f"- {key}：{value} [{cidx}]")
        else:
            lines.append(f"- 公司画像字段为空 [{cidx}]")
            lines.append(
                "- 说明：行业/画像接口失败或被限流时，本段会留空；"
                "投资判断将更多依赖行情、财报与公告，并在结论中标注信息不足。"
            )
        if ctx_note:
            lines.append(f"- 数据备注：{ctx_note} [{cidx}]")
        lines.append("")
        lines.append("## 四、近期板块 / 行业热点")
        lines.append(
            "_优先展示近半年所属行业表现与涨幅居前行业；"
            "不含“上涨家数”等宽基统计噪音。_"
        )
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
        lines.append(
            "- 说明：缺少行业画像时仍会基于行情、财报、公告做审慎判断，但行业景气与同业对比可信度下降。"
        )
        lines.append("")
        lines.append("## 四、近期板块 / 行业热点")
        lines.append("- 板块/行业热点数据暂不可用。")
    lines.append("")

    # --- Announcements ---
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

    # --- User context ---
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

    memo = await _llm_investment_memo(job_id, ticker, as_of, evidence)
    _append_memo_section(lines, memo)
    # Persist locked fundamental risk analysis for snapshots / evals.
    memo["fundamental_analysis"] = {
        "fingerprint": fund_risk.get("fingerprint"),
        "report_date": fund_risk.get("report_date"),
        "quality": fund_risk.get("quality"),
        "quality_label": fund_risk.get("quality_label"),
        "quality_score": fund_risk.get("quality_score"),
        "strength_codes": [f.get("code") for f in (fund_risk.get("strengths") or [])],
        "weakness_codes": [f.get("code") for f in (fund_risk.get("weaknesses") or [])],
        "high_risk_codes": [f.get("code") for f in (fund_risk.get("high_risks") or [])],
        "has_high_risk": bool(fund_risk.get("has_high_risk")),
    }

    lines.append(
        "_All figures are taken directly from the cited tool results; "
        "bracketed numbers refer to the sources list. "
        "投资判断为基于公开信息的研究备忘，请独立核实。_"
    )
    report = "\n".join(lines)
    source_dicts = [s.model_dump() for s in sources]
    assert_no_unsourced_numbers(report, source_dicts)
    return {
        "tool_payloads": payloads,
        "report_markdown": report,
        "sources": source_dicts,
        "investment_memo": memo,
    }
