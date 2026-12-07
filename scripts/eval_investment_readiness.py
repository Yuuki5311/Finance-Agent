#!/usr/bin/env python3
"""Fixed test-set evaluation for investment-judgment readiness.

Suites:
  A) Scorecard fixture cases (expected label constraints)
  B) Related pytest regression
  C) Dual-run pipeline stability (fake market + mocked narrative LLM)
  D) Live evidence freeze: build evidence once, score twice (optional network)

Exit 0 if overall score >= PASS_THRESHOLD and all critical checks pass.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

PASS_THRESHOLD = 85.0


@dataclass
class CaseResult:
    suite: str
    case_id: str
    passed: bool
    critical: bool
    detail: str = ""
    weight: float = 1.0


@dataclass
class EvalReport:
    results: list[CaseResult] = field(default_factory=list)

    def add(self, r: CaseResult) -> None:
        self.results.append(r)

    @property
    def critical_ok(self) -> bool:
        return all(r.passed for r in self.results if r.critical)

    @property
    def score(self) -> float:
        total_w = sum(r.weight for r in self.results) or 1.0
        earned = sum(r.weight for r in self.results if r.passed)
        return 100.0 * earned / total_w

    def print_report(self) -> None:
        print("\n=== Investment Judgment Readiness Eval ===\n")
        by_suite: dict[str, list[CaseResult]] = {}
        for r in self.results:
            by_suite.setdefault(r.suite, []).append(r)
        for suite, rows in by_suite.items():
            ok = sum(1 for r in rows if r.passed)
            print(f"[{suite}] {ok}/{len(rows)} passed")
            for r in rows:
                mark = "PASS" if r.passed else "FAIL"
                crit = " CRITICAL" if r.critical else ""
                print(f"  {mark}{crit}  {r.case_id}: {r.detail or ('ok' if r.passed else 'failed')}")
        print(f"\nOverall score: {self.score:.1f} / 100")
        print(f"Critical checks: {'PASS' if self.critical_ok else 'FAIL'}")
        ready = self.score >= PASS_THRESHOLD and self.critical_ok
        print(f"Verdict: {'READY for limited use' if ready else 'NOT READY'}")
        print(f"(threshold={PASS_THRESHOLD}, require all critical)\n")


# ---------------------------------------------------------------------------
# Suite A — fixed scorecard test set
# ---------------------------------------------------------------------------

ScorePred = Callable[[dict[str, Any]], bool]

SCORECARD_CASES: list[dict[str, Any]] = [
    {
        "id": "A1_full_mild_vol",
        "critical": True,
        "evidence": {
            "has_fundamentals": True,
            "industry_profile": {"行业": "银行"},
            "has_headlines": True,
            "has_announcements": True,
            "window_change_pct": 5.0,
            "headline_items": [
                {
                    "kind": "related_industry",
                    "half_year_pct": 10.0,
                    "half_year_rank": 3,
                    "half_year_universe": 90,
                }
            ],
        },
        "expect": lambda v: v["suitability"] in {"suitable", "cautious"}
        and v["horizon"] in {"long_term", "mixed"},
    },
    {
        "id": "A2_no_industry_never_suitable",
        "critical": True,
        "evidence": {
            "has_fundamentals": True,
            "industry_profile": {},
            "has_headlines": True,
            "has_announcements": True,
            "window_change_pct": 3.0,
        },
        "expect": lambda v: v["suitability"] != "suitable",
    },
    {
        "id": "A3_high_vol_not_long_term",
        "critical": True,
        "evidence": {
            "has_fundamentals": True,
            "industry_profile": {"行业": "电子"},
            "has_headlines": True,
            "has_announcements": False,
            "window_change_pct": 28.5,
        },
        "expect": lambda v: v["horizon"] == "short_term",
    },
    {
        "id": "A4_thin_not_suitable",
        "critical": True,
        "evidence": {
            "has_fundamentals": False,
            "industry_profile": {},
            "has_headlines": False,
            "has_announcements": False,
            "window_change_pct": 2.0,
        },
        "expect": lambda v: v["suitability"] != "suitable"
        and v["data_completeness"] == "thin"
        and v["horizon"] != "long_term",
    },
    {
        "id": "A5_determinism_repeat",
        "critical": True,
        "evidence": {
            "has_fundamentals": True,
            "industry_profile": {"行业": "白酒"},
            "has_headlines": True,
            "has_announcements": True,
            "window_change_pct": -8.0,
            "headline_items": [
                {
                    "kind": "related_industry",
                    "half_year_pct": -5.0,
                    "half_year_rank": 40,
                    "half_year_universe": 90,
                }
            ],
        },
        "expect": None,  # special: compare two runs
    },
    {
        "id": "A6_weak_industry_rank_lowers_score",
        "critical": False,
        "evidence": None,  # special pairwise
        "expect": None,
    },
]


def run_suite_a(report: EvalReport) -> None:
    from finance_agent.agents.investment_scorecard import score_investment

    for case in SCORECARD_CASES:
        cid = case["id"]
        if cid == "A5_determinism_repeat":
            v1 = score_investment(case["evidence"])
            v2 = score_investment(case["evidence"])
            ok = (
                v1["suitability"] == v2["suitability"]
                and v1["horizon"] == v2["horizon"]
                and v1["score"] == v2["score"]
            )
            report.add(
                CaseResult(
                    "A_scorecard",
                    cid,
                    ok,
                    True,
                    detail=f"{v1['suitability']}/{v1['horizon']}/{v1['score']}",
                    weight=2.0,
                )
            )
            continue
        if cid == "A6_weak_industry_rank_lowers_score":
            strong = score_investment(
                {
                    "has_fundamentals": True,
                    "industry_profile": {"行业": "银行"},
                    "has_headlines": True,
                    "has_announcements": True,
                    "window_change_pct": 5.0,
                    "headline_items": [
                        {
                            "kind": "related_industry",
                            "half_year_pct": 12.0,
                            "half_year_rank": 2,
                            "half_year_universe": 90,
                        }
                    ],
                }
            )
            weak = score_investment(
                {
                    "has_fundamentals": True,
                    "industry_profile": {"行业": "银行"},
                    "has_headlines": True,
                    "has_announcements": True,
                    "window_change_pct": 5.0,
                    "headline_items": [
                        {
                            "kind": "related_industry",
                            "half_year_pct": -30.0,
                            "half_year_rank": 80,
                            "half_year_universe": 90,
                        }
                    ],
                }
            )
            ok = weak["score"] < strong["score"]
            report.add(
                CaseResult(
                    "A_scorecard",
                    cid,
                    ok,
                    False,
                    detail=f"strong={strong['score']} weak={weak['score']}",
                )
            )
            continue

        verdict = score_investment(case["evidence"])
        ok = bool(case["expect"](verdict))
        report.add(
            CaseResult(
                "A_scorecard",
                cid,
                ok,
                bool(case["critical"]),
                detail=f"{verdict['suitability']}/{verdict['horizon']}/score={verdict['score']}",
                weight=1.5 if case["critical"] else 1.0,
            )
        )


# ---------------------------------------------------------------------------
# Suite B — pytest regression
# ---------------------------------------------------------------------------

PYTEST_TARGETS = [
    "tests/test_investment_scorecard.py",
    "tests/test_single_stock_graph.py",
]


def run_suite_b(report: EvalReport) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", *PYTEST_TARGETS, "-q", "--tb=line"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    ok = proc.returncode == 0
    # Parse "N passed"
    detail = out.strip().splitlines()[-1] if out.strip() else f"exit={proc.returncode}"
    report.add(
        CaseResult(
            "B_pytest",
            "investment_scorecard+single_stock",
            ok,
            True,
            detail=detail[:200],
            weight=3.0,
        )
    )


# ---------------------------------------------------------------------------
# Suite C — dual-run pipeline stability (fake + mock LLM)
# ---------------------------------------------------------------------------

PIPELINE_TICKERS = [
    ("600000.SH", "分析 600000.SH as of 2024-01-31"),
    ("000001.SZ", "分析 000001.SZ as of 2024-01-31"),
    ("003010.SZ", "分析 003010 as of 2024-01-31"),
]


async def _run_one_pipeline(query: str) -> dict[str, Any]:
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    from finance_agent.agents.nodes import fetch_and_report as far
    from finance_agent.agents.nodes import parse_intent as pi
    from finance_agent.agents.single_stock_graph import run_single_stock_job
    from finance_agent.config import get_settings
    from finance_agent.data.providers.fake import FakeMarketDataProvider
    from finance_agent.data.service import DataService
    from finance_agent.db import session as db_session
    from finance_agent.db.models import Job, RunSnapshot, User
    from finance_agent.tools import audit, registry
    from sqlalchemy import select

    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    audit.async_session_factory = factory
    db_session.async_session_factory = factory
    registry.set_data_service(
        DataService(
            market=FakeMarketDataProvider(),
            fundamentals=None,
            announcements=None,
            market_provider_name="fake",
        )
    )

    async def fake_complete_json(route, system, user, schema_name, schema, job_id=None, **kw):
        if schema_name == "single_stock_investment_memo":
            return {
                "executive_summary": "eval stub",
                "suitability": "suitable",  # must be ignored
                "horizon": "long_term",
                "horizon_rationale": "eval",
                "bull_points": ["a", "b"],
                "bear_points": ["c", "d"],
                "key_risks": ["r"],
                "catalysts": ["k"],
                "conclusion": "观察",
            }
        return {"ticker": "600000.SH", "as_of": "2024-01-31", "focus": "price"}

    pi.complete_json = fake_complete_json  # type: ignore[assignment]
    far.complete_json = fake_complete_json  # type: ignore[assignment]

    async with factory() as s:
        user = User(username=f"{uuid.uuid4().hex}@eval.local", password_hash="x")
        s.add(user)
        await s.flush()
        job = Job(
            owner_user_id=user.id,
            job_type="single_stock_analysis",
            status="queued",
            input_json={"query": query},
        )
        s.add(job)
        await s.commit()
        await s.refresh(job)
        job_id = job.id

    await run_single_stock_job(job_id)

    async with factory() as s:
        snap = (
            await s.execute(select(RunSnapshot).where(RunSnapshot.job_id == job_id))
        ).scalar_one_or_none()
        job = (await s.execute(select(Job).where(Job.id == job_id))).scalar_one()

    registry.set_data_service(None)
    await engine.dispose()

    memo = ((snap.state_json if snap else {}) or {}).get("investment_memo") or {}
    return {
        "status": job.status,
        "suitability": memo.get("suitability"),
        "horizon": memo.get("horizon"),
        "score": memo.get("score"),
        "source": memo.get("source"),
        "error": job.error_text,
    }


async def run_suite_c(report: EvalReport) -> None:
    for ticker, query in PIPELINE_TICKERS:
        try:
            r1 = await _run_one_pipeline(query)
            r2 = await _run_one_pipeline(query)
        except Exception as exc:  # noqa: BLE001
            report.add(
                CaseResult(
                    "C_pipeline_stability",
                    f"{ticker}_dual_run",
                    False,
                    True,
                    detail=f"exception: {type(exc).__name__}: {exc}",
                    weight=2.0,
                )
            )
            continue

        ok_status = r1["status"] == "succeeded" and r2["status"] == "succeeded"
        ok_labels = (
            r1["suitability"] == r2["suitability"]
            and r1["horizon"] == r2["horizon"]
            and r1["score"] == r2["score"]
        )
        # Mock tried to force suitable; fake market has no industry → must not be suitable
        ok_lock = r1["suitability"] != "suitable" and r1["source"] == "scorecard+llm"
        ok = ok_status and ok_labels and ok_lock
        report.add(
            CaseResult(
                "C_pipeline_stability",
                f"{ticker}_dual_run",
                ok,
                True,
                detail=(
                    f"r1={r1['suitability']}/{r1['horizon']}/{r1['score']} "
                    f"r2={r2['suitability']}/{r2['horizon']}/{r2['score']} "
                    f"src={r1['source']} status={r1['status']}"
                ),
                weight=2.0,
            )
        )


# ---------------------------------------------------------------------------
# Suite D — live evidence freeze (optional)
# ---------------------------------------------------------------------------

LIVE_TICKERS = ["600000.SH", "000001.SZ", "300750.SZ"]


async def run_suite_d(report: EvalReport) -> None:
    from datetime import date

    from finance_agent.agents.investment_scorecard import score_investment
    from finance_agent.config import get_settings
    from finance_agent.data.service import build_data_service
    from finance_agent.db.models import Job, User
    from finance_agent.db.session import async_session_factory
    from finance_agent.tools.market_tools import get_company_context_tool
    from finance_agent.tools.registry import set_data_service
    from sqlalchemy import select

    get_settings.cache_clear()
    settings = get_settings()
    # Live suite only needs market/AkShare data; always attempt.
    set_data_service(build_data_service(settings))
    as_of = date.today().isoformat()

    for ticker in LIVE_TICKERS:
        try:
            async with async_session_factory() as s:
                u = (await s.execute(select(User).limit(1))).scalar_one()
                job = Job(
                    owner_user_id=u.id,
                    job_type="single_stock_analysis",
                    status="running",
                    input_json={"query": ticker},
                )
                s.add(job)
                await s.commit()
                await s.refresh(job)
                jid = job.id

            ctx = await get_company_context_tool(jid, ticker)
            profile = (ctx.get("data") or {}).get("profile") or {}
            headlines = (ctx.get("data") or {}).get("headlines") or []
            evidence = {
                "has_fundamentals": True,
                "industry_profile": {k: profile[k] for k in list(profile)[:6]}
                if profile
                else {},
                "has_headlines": bool(headlines),
                "has_announcements": True,
                "window_change_pct": 4.0,
                "headline_items": headlines[:8],
                "as_of": as_of,
                "ticker": ticker,
            }
            v1 = score_investment(evidence)
            v2 = score_investment(evidence)
            ok = (
                v1["suitability"] == v2["suitability"]
                and v1["horizon"] == v2["horizon"]
                and v1["score"] == v2["score"]
            )
            if not evidence["industry_profile"]:
                ok = ok and v1["suitability"] != "suitable"
            report.add(
                CaseResult(
                    "D_live_freeze",
                    f"{ticker}_frozen_evidence",
                    ok,
                    False,
                    detail=(
                        f"{v1['suitability']}/{v1['horizon']}/{v1['score']} "
                        f"industry={'yes' if evidence['industry_profile'] else 'no'} "
                        f"headlines={len(headlines)}"
                    ),
                    weight=1.5,
                )
            )
        except Exception as exc:  # noqa: BLE001
            report.add(
                CaseResult(
                    "D_live_freeze",
                    f"{ticker}_frozen_evidence",
                    False,
                    False,
                    detail=f"{type(exc).__name__}: {exc}",
                    weight=1.5,
                )
            )


async def main() -> int:
    report = EvalReport()
    print("Running Suite A (scorecard fixtures)...")
    run_suite_a(report)
    print("Running Suite B (pytest)...")
    run_suite_b(report)
    print("Running Suite C (pipeline dual-run)...")
    await run_suite_c(report)
    print("Running Suite D (live evidence freeze)...")
    try:
        await run_suite_d(report)
    except Exception as exc:  # noqa: BLE001
        report.add(
            CaseResult(
                "D_live_freeze",
                "suite_error",
                False,
                False,
                detail=f"{type(exc).__name__}: {exc}",
                weight=1.0,
            )
        )

    report.print_report()
    out_path = ROOT / "scripts" / "eval_investment_readiness_last.json"
    payload = {
        "score": report.score,
        "critical_ok": report.critical_ok,
        "ready": report.score >= PASS_THRESHOLD and report.critical_ok,
        "threshold": PASS_THRESHOLD,
        "results": [
            {
                "suite": r.suite,
                "case_id": r.case_id,
                "passed": r.passed,
                "critical": r.critical,
                "detail": r.detail,
                "weight": r.weight,
            }
            for r in report.results
        ],
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {out_path}")
    return 0 if payload["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
