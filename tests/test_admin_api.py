"""Admin console: visibility across users + audit log."""

import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from finance_agent.api.main import app
from finance_agent.api.routes.jobs import get_enqueue
from finance_agent.auth.passwords import hash_password
from finance_agent.auth.tokens import create_access_token
from finance_agent.config import get_settings
from finance_agent.data.providers.fake import FakeMarketDataProvider
from finance_agent.data.service import DataService
from finance_agent.db import session as db_session
from finance_agent.db.models import ActivityLog, User
from finance_agent.tools import registry
from finance_agent.worker.tasks import run_job

ALWAYS_RULES = {
    "schema_version": 1,
    "entry": [{"id": "always", "when": "always", "params": {}}],
}


@pytest.fixture
async def factory(monkeypatch):
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(db_session, "async_session_factory", factory)

    async def _session():
        async with factory() as session:
            yield session

    registry.set_data_service(DataService(FakeMarketDataProvider(), None, None, "fake"))

    async def inline_enqueue_dep():
        async def _enqueue(job_id: str) -> None:
            await run_job({}, job_id)

        return _enqueue

    app.dependency_overrides[db_session.get_session] = _session
    app.dependency_overrides[get_enqueue] = inline_enqueue_dep
    created: list[uuid.UUID] = []
    yield factory, created
    async with factory() as session:  # keep the shared dev DB tidy
        if created:
            await session.execute(delete(ActivityLog).where(ActivityLog.user_id.in_(created)))
            await session.commit()
    app.dependency_overrides.clear()
    registry.set_data_service(None)
    await engine.dispose()


@pytest.fixture
async def client(factory):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def _make_user(factory, created, role="member") -> tuple[User, dict]:
    async with factory() as session:
        user = User(
            username=f"{role}-{uuid.uuid4().hex[:10]}",
            password_hash=hash_password("password123"),
            role=role,
        )
        session.add(user)
        await session.commit()
    created.append(user.id)
    return user, {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


async def test_admin_endpoints_require_admin_role(client, factory):
    fac, created = factory
    _, member = await _make_user(fac, created)
    # Anonymous, regular users and garbage tokens are indistinguishable from a
    # path that does not exist: the admin API must not be discoverable.
    missing = await client.get("/definitely-not-a-route")
    assert missing.status_code == 404
    garbage = {"Authorization": "Bearer not-a-token"}
    for path in ("/admin/users", "/admin/jobs", "/admin/activity"):
        for headers in (None, member, garbage):
            res = await client.get(path, headers=headers)
            assert res.status_code == 404, (path, headers)
            assert res.json() == missing.json()
    spec = (await client.get("/openapi.json")).json()
    assert not any(p.startswith("/admin") for p in spec["paths"])


async def test_admin_sees_all_users_screens_and_operations(client, factory):
    fac, created = factory
    member, mh = await _make_user(fac, created)
    admin, ah = await _make_user(fac, created, role="admin")

    strategy = await client.post(
        "/strategies",
        headers=mh,
        json={"name": "总是命中", "category": "测试", "rules_json": ALWAYS_RULES},
    )
    assert strategy.status_code == 201, strategy.text
    version_id = strategy.json()["latest_version_id"]
    group = await client.post(
        "/stock-groups", headers=mh, json={"name": "银行组", "tickers": ["600000"]}
    )
    assert group.status_code == 201
    group_id = group.json()["id"]
    screen = await client.post(
        "/jobs/strategy-screen",
        headers=mh,
        json={
            "strategy_version_ids": [version_id],
            "start": "2024-01-02",
            "end": "2024-01-03",
            "universe": "custom",
            "stock_group_ids": [group_id],
        },
    )
    assert screen.status_code == 202, screen.text
    job_id = screen.json()["job_id"]

    # a failed login attempt is audited too, and the password never is
    bad = await client.post(
        "/auth/login", json={"username": member.username, "password": "wrong-password"}
    )
    assert bad.status_code == 401

    users = (await client.get("/admin/users", headers=ah)).json()
    row = next(u for u in users if u["id"] == str(member.id))
    assert row["strategy_count"] == 1 and row["job_count"] == 1 and row["group_count"] == 1
    assert row["last_active_at"] is not None
    assert any(u["id"] == str(admin.id) and u["role"] == "admin" for u in users)

    jobs = (
        await client.get(
            "/admin/jobs",
            headers=ah,
            params={"user_id": str(member.id), "job_type": "strategy_screen"},
        )
    ).json()
    assert jobs["total"] == 1
    item = jobs["items"][0]
    assert item["id"] == job_id and item["owner_username"] == member.username
    assert item["summary"]["strategies"] == ["总是命中"]
    assert item["summary"]["stock_groups"] == ["银行组"]
    assert item["summary"]["match_count"] == 1
    assert item["status"] == "succeeded"

    # admin can open another user's job + report through the regular endpoints
    assert (await client.get(f"/jobs/{job_id}", headers=ah)).status_code == 200
    assert (await client.get(f"/jobs/{job_id}/report", headers=ah)).status_code == 200
    assert (await client.get(f"/jobs/{job_id}", headers=mh)).status_code == 200

    activity = (
        await client.get("/admin/activity", headers=ah, params={"user_id": str(member.id)})
    ).json()
    labels = [a["label"] for a in activity["items"]]
    assert {"创建策略", "新建股票组", "提交策略选股", "登录失败"} <= set(labels)
    submit = next(a for a in activity["items"] if a["label"] == "提交策略选股")
    assert submit["detail"]["job_id"] == job_id
    assert submit["feature"] == "策略选股"
    created_row = next(a for a in activity["items"] if a["label"] == "新建股票组")
    assert created_row["summary"] == "银行组（1 只）" and created_row["feature"] == "股票组"
    assert submit["detail"]["request"]["universe"] == "custom"
    failed = next(a for a in activity["items"] if a["label"] == "登录失败")
    assert failed["detail"]["request"]["password"] == "***"
    assert failed["status_code"] == 401
    assert all(a["username"] == member.username for a in activity["items"])

    keyword = (
        await client.get("/admin/activity", headers=ah, params={"q": "选股"})
    ).json()
    assert any(a["label"] == "提交策略选股" for a in keyword["items"])

    strategies = (await client.get(f"/admin/users/{member.id}/strategies", headers=ah)).json()
    assert [s["name"] for s in strategies] == ["总是命中"]
    groups = (await client.get(f"/admin/users/{member.id}/stock-groups", headers=ah)).json()
    assert [g["name"] for g in groups] == ["银行组"]
    assert (
        await client.get(f"/admin/users/{uuid.uuid4()}/strategies", headers=ah)
    ).status_code == 404

    # Admin reading other users' data is not itself written to the audit log
    mine = (
        await client.get("/admin/activity", headers=ah, params={"user_id": str(admin.id)})
    ).json()
    # (only the admin's own report view, if any, may appear — no /admin/* reads)
    assert all(not a["path"].startswith("/admin") for a in mine["items"])


def test_sanitize_masks_secrets_and_truncates():
    from finance_agent.api.activity import describe, sanitize

    out = sanitize(
        {"username": "a", "password": "x", "nested": {"api_key": "k", "t": "y" * 500}, "l": list(range(30))}
    )
    assert out["password"] == "***" and out["nested"]["api_key"] == "***"
    assert len(out["nested"]["t"]) == 301
    assert len(out["l"]) == 21
    assert describe("DELETE", "/strategies/" + str(uuid.uuid4())) == "删除策略"
    assert describe("POST", "/something/else") == "POST /something/else"


async def test_admin_stats_overview_users_and_strategies(client, factory):
    fac, created = factory
    member, mh = await _make_user(fac, created)
    other, oh = await _make_user(fac, created)
    admin, ah = await _make_user(fac, created, role="admin")

    created_strategy = await client.post(
        "/strategies",
        headers=mh,
        json={"name": "统计用策略", "category": "测试", "rules_json": ALWAYS_RULES},
    )
    assert created_strategy.status_code == 201
    version_id = created_strategy.json()["latest_version_id"]
    await client.post("/stock-groups", headers=mh, json={"name": "统计组", "tickers": ["600000"]})
    await client.post(
        "/jobs/strategy-screen",
        headers=mh,
        json={
            "strategy_version_ids": [version_id],
            "start": "2024-01-02",
            "end": "2024-01-03",
            "universe": "custom",
            "tickers": ["600000"],
        },
    )
    await client.post(
        "/stock-groups", headers=oh, json={"name": "别人的组", "tickers": ["000001"]}
    )

    # regular users and anonymous callers cannot reach the new endpoints either
    for path in ("/admin/stats/overview", "/admin/stats/users", "/admin/strategies"):
        assert (await client.get(path, headers=mh)).status_code == 404
        assert (await client.get(path)).status_code == 404

    overview = (await client.get("/admin/stats/overview", headers=ah)).json()
    assert overview["days"] == 14 and len(overview["daily"]) == 14
    assert overview["user_count"] >= 2
    assert overview["active_today"] >= 2
    assert overview["daily"][-1]["ops"] >= 4
    feats = {f["name"]: f["count"] for f in overview["features"]}
    assert feats["我的策略"] >= 1 and feats["策略选股"] >= 1 and feats["股票组"] >= 2
    assert any(t["name"] == "strategy_screen" for t in overview["job_types"])

    stats = (await client.get("/admin/stats/users", headers=ah, params={"days": 7})).json()
    assert len(stats["dates"]) == 7
    by_id = {i["user_id"]: i for i in stats["items"]}
    assert str(admin.id) not in by_id  # admins are not part of the user statistics
    mine = by_id[str(member.id)]
    assert mine["strategy_count"] == 1 and mine["group_count"] == 1 and mine["job_count"] == 1
    assert mine["ops_range"] == sum(mine["daily"]) >= 3
    assert mine["active_days"] == 1
    assert {f["name"] for f in mine["features"]} >= {"我的策略", "策略选股", "股票组"}
    assert by_id[str(other.id)]["features"][0]["name"] == "股票组"

    grouped = (await client.get("/admin/strategies", headers=ah)).json()
    owner = next(g for g in grouped if g["user_id"] == str(member.id))
    assert owner["username"] == member.username
    assert [s["name"] for s in owner["strategies"]] == ["统计用策略"]
    assert owner["strategies"][0]["latest_version"]["version"] == 1
    assert owner["screen_job_count"] == 1 and owner["last_screen_at"] is not None
    other_row = next(g for g in grouped if g["user_id"] == str(other.id))
    assert other_row["strategies"] == []
    assert all(g["user_id"] != str(admin.id) for g in grouped)


async def test_admin_hides_system_lianban_group(client, factory):
    fac, created = factory
    member, mh = await _make_user(fac, created)
    _, ah = await _make_user(fac, created, role="admin")
    await client.post("/stock-groups", headers=mh, json={"name": "我的组", "tickers": ["600000"]})
    # 连板股 is maintained by 涨停聚焦; the admin view must not present it as a user group
    await client.post("/stock-groups", headers=mh, json={"name": "连板股", "tickers": ["000001"]})

    groups = (await client.get(f"/admin/users/{member.id}/stock-groups", headers=ah)).json()
    assert [g["name"] for g in groups] == ["我的组"]
    users = (await client.get("/admin/users", headers=ah)).json()
    row = next(u for u in users if u["id"] == str(member.id))
    assert row["group_count"] == 1
    stats = (await client.get("/admin/stats/users", headers=ah)).json()
    mine = next(i for i in stats["items"] if i["user_id"] == str(member.id))
    assert mine["group_count"] == 1
