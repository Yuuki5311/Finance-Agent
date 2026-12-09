"""Multi-perspective analyst nodes (serial)."""

from __future__ import annotations

import json
import logging
from uuid import UUID

from finance_agent.agents.research.state import ResearchState
from finance_agent.llm.gateway import LlmRoute, complete_json

logger = logging.getLogger(__name__)

_VIEW_SCHEMA = {
    "type": "object",
    "required": ["summary", "bullish_factors", "bearish_factors", "key_uncertainties"],
    "properties": {
        "summary": {"type": "string"},
        "bullish_factors": {"type": "array", "items": {"type": "string"}},
        "bearish_factors": {"type": "array", "items": {"type": "string"}},
        "key_uncertainties": {"type": "array", "items": {"type": "string"}},
    },
}


def _template_view(name: str, evidence: dict) -> dict:
    if name == "fundamental":
        bulls = list(evidence.get("fundamental_strength_titles") or [])[:4] or [
            "基本面数据有限，暂无明确优势锁定"
        ]
        bears = list(evidence.get("fundamental_weakness_titles") or [])[:4]
        bears += [
            f"【高风险】{t}"
            for t in (evidence.get("fundamental_high_risk_titles") or [])[:3]
        ]
        if not bears:
            bears = ["公开财报信息不足或质量一般"]
        return {
            "summary": f"基本面总评：{evidence.get('fundamental_quality_label') or '未知'}",
            "bullish_factors": [str(x) for x in bulls],
            "bearish_factors": [str(x) for x in bears],
            "key_uncertainties": ["财报滞后与口径差异"],
            "source": "template",
        }
    if name == "news":
        titles = list(evidence.get("announcement_titles") or [])[:3]
        heads = list(evidence.get("headlines") or [])[:3]
        return {
            "summary": "基于公告与板块热点的事件视角（模板）",
            "bullish_factors": [f"热点/公告：{t}" for t in (heads or titles)[:3]]
            or ["暂无明确事件催化"],
            "bearish_factors": ["公告解读存在滞后与选择性披露风险"],
            "key_uncertainties": ["舆情与政策扰动"],
            "source": "template",
        }
    # technical — avoid unsourced decimals in narrative (guardrail)
    chg = evidence.get("window_change_pct")
    cite = str(evidence.get("bars_source") or "").strip()
    if chg is not None and cite:
        summary = f"窗口涨跌方向可参考行情序列 {cite}（模板）"
    elif chg is not None:
        summary = "窗口价格可追溯，具体涨跌幅见行情章节（模板）"
    else:
        summary = "技术面信息有限（模板）"
    up = chg is not None and float(chg) >= 0
    strong = chg is not None and float(chg) >= 5
    return {
        "summary": summary,
        "bullish_factors": ["价格序列可追溯"] if up else ["波动中仍有交易线索"],
        "bearish_factors": ["短窗统计不足以判断趋势"] if not strong else ["涨幅过后回撤风险"],
        "key_uncertainties": ["流动性与缺口"],
        "source": "template",
    }


async def _llm_view(
    *,
    job_id: UUID,
    view_name: str,
    system: str,
    evidence_slice: dict,
) -> dict:
    try:
        raw = await complete_json(
            LlmRoute.reasoner,
            system,
            (
                f"视角={view_name}\n证据切片 JSON：\n"
                f"{json.dumps(evidence_slice, ensure_ascii=False)}\n\n"
                "只输出结构化 JSON；不要编造未出现的具体数字；可引用证据中的 [n]。"
            ),
            f"research_view_{view_name}",
            _VIEW_SCHEMA,
            job_id=job_id,
            feature="多视角分析",
        )
        return {
            "summary": str(raw.get("summary") or ""),
            "bullish_factors": [str(x) for x in (raw.get("bullish_factors") or [])][:5],
            "bearish_factors": [str(x) for x in (raw.get("bearish_factors") or [])][:5],
            "key_uncertainties": [str(x) for x in (raw.get("key_uncertainties") or [])][:5],
            "source": "llm",
        }
    except Exception as exc:  # noqa: BLE001
        logger.info("View %s LLM unavailable (%s); template", view_name, exc)
        return _template_view(view_name, evidence_slice)


async def fundamental_view(state: ResearchState) -> dict:
    evidence = dict(state.get("evidence") or {})
    slice_ = {
        k: evidence.get(k)
        for k in (
            "ticker",
            "as_of",
            "has_fundamentals",
            "fundamentals_sample",
            "fundamental_quality_label",
            "fundamental_strength_titles",
            "fundamental_weakness_titles",
            "fundamental_high_risk_titles",
            "industry_profile",
        )
    }
    report = await _llm_view(
        job_id=UUID(state["job_id"]),
        view_name="fundamental",
        system="你是 A 股基本面分析员，只根据证据切片写结构化观点，禁止改写已锁定高风险。",
        evidence_slice=slice_,
    )
    views = dict(state.get("view_reports") or {})
    views["fundamental"] = report
    return {"view_reports": views}


async def news_view(state: ResearchState) -> dict:
    evidence = dict(state.get("evidence") or {})
    slice_ = {
        k: evidence.get(k)
        for k in (
            "ticker",
            "as_of",
            "has_announcements",
            "announcement_titles",
            "has_headlines",
            "headlines",
            "headline_items",
            "industry_profile",
        )
    }
    report = await _llm_view(
        job_id=UUID(state["job_id"]),
        view_name="news",
        system="你是 A 股事件/舆情分析员，基于公告与板块热点给结构化观点，不编造新闻。",
        evidence_slice=slice_,
    )
    views = dict(state.get("view_reports") or {})
    views["news"] = report
    return {"view_reports": views}


async def technical_view(state: ResearchState) -> dict:
    evidence = dict(state.get("evidence") or {})
    slice_ = {
        k: evidence.get(k)
        for k in (
            "ticker",
            "as_of",
            "latest_close",
            "latest_trade_date",
            "window_change_pct",
            "window_high",
            "window_low",
            "bars_source",
        )
    }
    report = await _llm_view(
        job_id=UUID(state["job_id"]),
        view_name="technical",
        system="你是 A 股技术/价格行为分析员，只根据价格窗口证据写结构化观点。",
        evidence_slice=slice_,
    )
    views = dict(state.get("view_reports") or {})
    views["technical"] = report
    return {"view_reports": views}
