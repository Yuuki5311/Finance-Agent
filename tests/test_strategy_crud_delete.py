# ruff: noqa: F811

import uuid

from sqlalchemy import select
from test_strategies_api import _headers, client, factory  # noqa: F401

from finance_agent.db.models import Job, StrategyVersion

_RULES = {
    "entry": [],
    "exit": [],
    "risk": {"stop_loss_pct": 0.08},
}


async def _create_strategy(client, headers, name="original", description="keep me"):
    response = await client.post(
        "/strategies",
        headers=headers,
        json={"name": name, "description": description, "rules_json": _RULES},
    )
    assert response.status_code == 201
    return response.json()


async def test_patch_and_delete_strategy_clears_job_version_fk(client, factory):
    identity = await _headers(factory)
    auth = {"Authorization": identity["Authorization"]}
    created = await _create_strategy(client, auth)
    strategy_id = created["strategy"]["id"]
    version_id = created["latest_version_id"]

    patched = await client.patch(
        f"/strategies/{strategy_id}",
        headers=auth,
        json={"name": "新名"},
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "新名"
    assert patched.json()["description"] == "keep me"

    job_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            Job(
                id=job_id,
                owner_user_id=uuid.UUID(identity["user_id"]),
                job_type="single_stock_analysis",
                status="queued",
                input_json={},
                strategy_version_id=uuid.UUID(version_id),
            )
        )
        await session.commit()

    deleted = await client.delete(f"/strategies/{strategy_id}", headers=auth)
    assert deleted.status_code == 204
    assert not deleted.content
    assert (await client.get(f"/strategies/{strategy_id}", headers=auth)).status_code == 404

    async with factory() as session:
        job = await session.get(Job, job_id)
        assert job is not None
        assert job.strategy_version_id is None
        versions = (
            await session.execute(
                select(StrategyVersion).where(StrategyVersion.strategy_id == uuid.UUID(strategy_id))
            )
        ).scalars().all()
        assert versions == []


async def test_member_and_admin_cannot_patch_or_delete_others_strategy(client, factory):
    owner = await _headers(factory)
    other = await _headers(factory)
    admin = await _headers(factory, role="admin")
    created = await _create_strategy(client, {"Authorization": owner["Authorization"]})
    strategy_id = created["strategy"]["id"]

    for identity in (other, admin):
        auth = {"Authorization": identity["Authorization"]}
        patched = await client.patch(
            f"/strategies/{strategy_id}",
            headers=auth,
            json={"name": "stolen"},
        )
        assert patched.status_code == 403

        deleted = await client.delete(f"/strategies/{strategy_id}", headers=auth)
        assert deleted.status_code == 403
    assert (
        await client.get(
            f"/strategies/{strategy_id}",
            headers={"Authorization": owner["Authorization"]},
        )
    ).status_code == 200
