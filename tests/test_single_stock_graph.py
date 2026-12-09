import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from finance_agent.agents.nodes import fetch_and_report as far
from finance_agent.agents.nodes import parse_intent as pi
from finance_agent.agents.nodes.apply_user_strategy import (
    _insert_fit_before_disclaimer,
    apply_user_strategy,
)
from finance_agent.agents.research import debate as research_debate
from finance_agent.agents.research import risk as research_risk
from finance_agent.agents.research import views as research_views
from finance_agent.agents.single_stock_graph import (
    build_single_stock_graph,
    run_single_stock_job,
)
from finance_agent.config import get_settings
from finance_agent.data.providers.fake import FakeMarketDataProvider
from finance_agent.data.service import DataService
from finance_agent.db import session as db_session
from finance_agent.db.models import (
    Job,
    RunSnapshot,
    Strategy,
    StrategyVersion,
    ToolCallLog,
    User,
)
from finance_agent.tools import audit, registry


@pytest.fixture
async def factory(monkeypatch):
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    f = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(audit, "async_session_factory", f)
    monkeypatch.setattr(db_session, "async_session_factory", f)
    registry.set_data_service(
        DataService(
            market=FakeMarketDataProvider(),
            fundamentals=None,
            announcements=None,
            market_provider_name="fake",
        )
    )
    yield f
    registry.set_data_service(None)
    await engine.dispose()


def _patch_llm(monkeypatch, fn):
    monkeypatch.setattr(pi, "complete_json", fn)
    monkeypatch.setattr(research_views, "complete_json", fn)
    monkeypatch.setattr(research_debate, "complete_json", fn)
    monkeypatch.setattr(research_risk, "complete_json", fn)


async def _make_job(factory, query: str) -> uuid.UUID:
    async with factory() as s:
        user = User(username=f"{uuid.uuid4().hex}@example.com", password_hash="x")
        s.add(user)
        await s.flush()
        job = Job(owner_user_id=user.id, job_type="single_stock_analysis", input_json={"query": query})
        s.add(job)
        await s.commit()
        return job.id


async def _snapshot_and_job(factory, job_id):
    async with factory() as s:
        snap = (await s.execute(select(RunSnapshot).where(RunSnapshot.job_id == job_id))).scalar_one_or_none()
        job = (await s.execute(select(Job).where(Job.id == job_id))).scalar_one()
        return snap, job


async def _research_fake_complete_json(route, system, user, schema_name, schema, job_id=None, **kw):
    if schema_name.startswith("research_view_"):
        return {
            "summary": f"视角摘要 {schema_name}",
            "bullish_factors": ["支撑A"],
            "bearish_factors": ["制约B"],
            "key_uncertainties": ["不确定C"],
        }
    if schema_name.startswith("bull_bear_"):
        return {"claims": ["主张1", "主张2"], "rebuttals": ["反驳1"], "cites": ["[1]"]}
    if schema_name == "research_manager_plan":
        return {
            "stance": "neutral",
            "conviction": 0.1,
            "summary": "测试裁决摘要",
            "bull_points": ["多头要点"],
            "bear_points": ["空头要点"],
            "key_risks": ["风险要点"],
            "catalysts": ["催化"],
            "horizon_note": "mixed",
        }
    if schema_name.startswith("risk_debate_"):
        return {"points": ["风险意见"], "cites": []}
    if schema_name == "single_stock_investment_memo":
        return {
            "executive_summary": "测试摘要",
            "horizon_rationale": "宜谨慎",
            "bull_points": ["价格数据可追溯"],
            "bear_points": ["公开数据滞后"],
            "key_risks": ["业绩不及预期"],
            "catalysts": ["后续财报"],
            "conclusion": "暂作观察。",
        }
    return {"ticker": "600000.SH", "as_of": "2024-01-31", "focus": "price"}


async def test_graph_with_mocked_llm_succeeds(factory, monkeypatch):
    _patch_llm(monkeypatch, _research_fake_complete_json)
    job_id = await _make_job(factory, "帮我分析一下浦发银行")

    await run_single_stock_job(job_id)

    snap, job = await _snapshot_and_job(factory, job_id)
    assert job.status == "succeeded", job.error_text
    assert snap is not None
    assert snap.sources_json and snap.sources_json[0]["tool"] == "get_bars"
    assert snap.sources_json[0]["source"] == "fake"
    assert "[1]" in snap.report_markdown and "10.6" in snap.report_markdown
    assert "投资判断" in snap.report_markdown
    assert "是否适合投资" in snap.report_markdown
    assert "多视角分析" in snap.report_markdown
    assert "有界多空辩论" in snap.report_markdown
    assert "风险硬门禁" in snap.report_markdown
    assert "Signal" in snap.report_markdown
    state = snap.state_json or {}
    assert state.get("view_reports")
    assert state.get("investment_debate_state", {}).get("rounds")
    assert len(state["investment_debate_state"]["rounds"]) == 4  # 2 bull + 2 bear
    assert state.get("signal") is not None
    assert "value" in state["signal"]
    assert state.get("risk_gate") is not None
    assert "allowed" in state["risk_gate"]
    memo = state.get("investment_memo") or {}
    assert memo.get("suitability") in {"suitable", "cautious", "unsuitable"}
    assert job.result_json["signal"] == state["signal"]
    assert job.result_json["sources"] == snap.sources_json
    async with factory() as s:
        logs = (await s.execute(select(ToolCallLog).where(ToolCallLog.job_id == job_id))).scalars().all()
    assert {str(r.id) for r in logs} >= {snap.sources_json[0]["tool_call_id"]}


async def test_regex_fallback_when_llm_unavailable(factory, monkeypatch):
    async def boom(*a, **kw):
        raise RuntimeError("no llm")

    _patch_llm(monkeypatch, boom)
    job_id = await _make_job(factory, "analyze 000001.SZ as of 2024-01-31")
    await run_single_stock_job(job_id)
    snap, job = await _snapshot_and_job(factory, job_id)
    assert job.status == "succeeded", job.error_text
    assert snap.state_json["ticker"] == "000001.SZ"
    assert snap.state_json["as_of"] == "2024-01-31"
    assert snap.sources_json
    assert snap.state_json.get("risk_gate") is not None
    assert "多视角分析" in snap.report_markdown


async def test_regex_accepts_bare_six_digit_code(factory, monkeypatch):
    async def boom(*a, **kw):
        raise RuntimeError("no llm")

    _patch_llm(monkeypatch, boom)
    job_id = await _make_job(factory, "分析一下003010的情况")
    await run_single_stock_job(job_id)
    snap, job = await _snapshot_and_job(factory, job_id)
    assert job.status == "succeeded", job.error_text
    assert snap.state_json["ticker"] == "003010.SZ"


def test_normalize_intent_ticker_bare_and_suffixed():
    assert pi.normalize_intent_ticker("003010") == "003010.SZ"
    assert pi.normalize_intent_ticker("600000.SH") == "600000.SH"
    assert pi.normalize_intent_ticker("002351.SH") == "002351.SZ"
    assert pi.normalize_intent_ticker("nope") == ""


async def test_job_fails_without_ticker(factory, monkeypatch):
    async def boom(*a, **kw):
        raise RuntimeError("no llm")

    _patch_llm(monkeypatch, boom)
    job_id = await _make_job(factory, "how is the market today")
    await run_single_stock_job(job_id)
    snap, job = await _snapshot_and_job(factory, job_id)
    assert job.status == "failed"
    assert "无法识别" in job.error_text or "ticker" in job.error_text.lower()
    assert snap is None


async def test_empty_strategy_version_ids_skips_legacy_strategy_fit(factory):
    async with factory() as s:
        user = User(username=f"{uuid.uuid4().hex}@example.com", password_hash="x")
        s.add(user)
        await s.flush()
        strategy = Strategy(owner_user_id=user.id, name="legacy-only")
        s.add(strategy)
        await s.flush()
        version = StrategyVersion(
            strategy_id=strategy.id,
            version=1,
            rules_json={
                "schema_version": 1,
                "entry": [{"id": "always-entry", "when": "always", "params": {}}],
            },
            created_by=user.id,
        )
        s.add(version)
        await s.flush()
        job = Job(
            owner_user_id=user.id,
            job_type="single_stock_analysis",
            input_json={"query": "分析 600000.SH", "strategy_version_ids": []},
            strategy_version_id=version.id,
        )
        s.add(job)
        await s.commit()

    result = await apply_user_strategy(
        {
            "job_id": str(job.id),
            "ticker": "600000.SH",
            "as_of": "2024-01-31",
            "report_markdown": "# Report",
            "sources": [],
            "tool_payloads": [],
        }
    )

    assert result == {"strategy_fit": None}


def test_build_graph_compiles():
    assert build_single_stock_graph() is not None


def test_fit_insertion_preserves_single_underscore_disclaimer():
    report = "# Report\n\n_All figures are taken directly from sources._"

    updated = _insert_fit_before_disclaimer(report, "## Strategy fit")

    assert updated.endswith("_All figures are taken directly from sources._")
    assert "__All figures" not in updated


def test_guardrail():
    srcs = [{"index": 1}]
    far.assert_no_unsourced_numbers("# 600000.SH (2024-01-31)\n- close: 10.60 [1]", srcs)
    with pytest.raises(ValueError, match="no matching source"):
        far.assert_no_unsourced_numbers("close 10.60 [2]", srcs)
    with pytest.raises(ValueError, match="Unsourced"):
        far.assert_no_unsourced_numbers("close 10.60", srcs)
