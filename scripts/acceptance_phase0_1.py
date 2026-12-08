"""Phase 0-1 acceptance: items 3-7 against a running API + worker (DATA_PROVIDER_MARKET=fake).

Usage: python scripts/acceptance_phase0_1.py [BASE_URL]
"""
import asyncio
import sys
import uuid

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from finance_agent.config import get_settings

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, evidence: str) -> None:
    results.append((name, ok, evidence))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {evidence}")


async def main() -> int:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from finance_agent.auth.passwords import hash_password
    from finance_agent.db.models import User
    from finance_agent.invites import create_invite

    pw = "password123"
    a, b = f"a-{uuid.uuid4().hex[:8]}", f"b-{uuid.uuid4().hex[:8]}"
    engine = create_async_engine(get_settings().database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    codes: list[str] = []
    async with factory() as session:
        host = User(username=f"host-{uuid.uuid4().hex[:8]}", password_hash=hash_password(pw))
        session.add(host)
        await session.flush()
        for _ in (a, b):
            invite = await create_invite(session, created_by=host.id)
            codes.append(invite.code)
        await session.commit()
    await engine.dispose()

    async with httpx.AsyncClient(base_url=BASE, timeout=30) as c:
        tokens = {}
        ok = True
        for username, code in zip((a, b), codes, strict=True):
            r = await c.post(
                "/auth/register",
                json={"username": username, "password": pw, "invite_code": code},
            )
            ok &= r.status_code == 201
            r = await c.post("/auth/login", json={"username": username, "password": pw})
            ok &= r.status_code == 200
            tokens[username] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        me = await c.get("/auth/me", headers=tokens[a])
        ok &= me.status_code == 200 and me.json()["username"] == a
        bad = await c.post("/auth/login", json={"username": a, "password": "wrong-password"})
        ok &= bad.status_code == 401
        check("3 register/login", ok, "register=201, login=200, /auth/me=200, bad password=401")

        r = await c.post(
            "/jobs/single-stock", json={"query": "分析 600000.SH as of 2024-01-31"}, headers=tokens[a]
        )
        job_id = r.json()["job_id"]
        status = "?"
        for _ in range(60):
            status = (await c.get(f"/jobs/{job_id}", headers=tokens[a])).json()["status"]
            if status in ("succeeded", "failed"):
                break
            await asyncio.sleep(0.5)
        check("4 job completes via worker", status == "succeeded", f"job={job_id} status={status}")

        rep = await c.get(f"/jobs/{job_id}/report", headers=tokens[a])
        body = rep.json() if rep.status_code == 200 else {}
        srcs = body.get("sources", [])
        ok5 = bool(srcs) and "[1]" in body.get("report_markdown", "") and all(s.get("tool_call_id") for s in srcs)
        check("5 report has [n] + tool_call_id", ok5, f"sources={[(s['index'], s['tool'], s['tool_call_id']) for s in srcs]}")

        engine = create_async_engine(get_settings().database_url)
        async with engine.connect() as conn:
            rows = (
                await conn.execute(
                    text("select id::text, tool_name from tool_call_logs where job_id = :j"), {"j": job_id}
                )
            ).all()
        await engine.dispose()
        ids = {r[0] for r in rows}
        ok6 = bool(rows) and all(s["tool_call_id"] in ids for s in srcs)
        check("6 tool_call_logs rows exist", ok6, f"rows={[(r[1]) for r in rows]}, all source ids found={ok6}")

        r_job = await c.get(f"/jobs/{job_id}", headers=tokens[b])
        r_rep = await c.get(f"/jobs/{job_id}/report", headers=tokens[b])
        check("7 other user gets 403", r_job.status_code == 403 and r_rep.status_code == 403,
              f"GET job={r_job.status_code}, GET report={r_rep.status_code}")
    return 0 if all(ok for _, ok, _ in results) else 1


sys.exit(asyncio.run(main()))
