from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from finance_agent.api.schemas import (
    StrategyCreateRequest,
    StrategyDetailOut,
    StrategyDraftOut,
    StrategyDraftRequest,
    StrategyListItemOut,
    StrategyOut,
    StrategyPatchRequest,
    StrategyVersionCreateRequest,
    StrategyVersionOut,
)
from finance_agent.auth.deps import get_current_user
from finance_agent.db.models import Job, Strategy, StrategyVersion, User
from finance_agent.db.session import get_session
from finance_agent.strategies.dsl import StrategyRules
from finance_agent.strategies.parse_nl import parse_strategy_nl

router = APIRouter(prefix="/strategies", tags=["strategies"])


async def _owned_strategy(strategy_id: UUID, user: User, session: AsyncSession) -> Strategy:
    strat = await session.get(Strategy, strategy_id)
    if strat is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Strategy not found")
    if strat.owner_user_id != user.id and user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not allowed to access this strategy")
    return strat


@router.post("/draft", response_model=StrategyDraftOut)
async def draft_strategy(
    body: StrategyDraftRequest,
    user: User = Depends(get_current_user),
):
    del user  # auth only
    rules = await parse_strategy_nl(body.text)
    return StrategyDraftOut(name=body.name, rules_json=rules.model_dump())


@router.post("", response_model=StrategyDetailOut, status_code=status.HTTP_201_CREATED)
async def create_strategy(
    body: StrategyCreateRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    rules = StrategyRules.model_validate(body.rules_json)
    strat = Strategy(
        owner_user_id=user.id,
        name=body.name.strip(),
        description=(body.description or "").strip(),
        visibility="private",
    )
    session.add(strat)
    await session.flush()
    ver = StrategyVersion(
        strategy_id=strat.id,
        version=1,
        rules_json=rules.model_dump(),
        changelog=body.changelog or "initial",
        created_by=user.id,
    )
    session.add(ver)
    await session.commit()
    await session.refresh(strat)
    await session.refresh(ver)
    return StrategyDetailOut(
        strategy=StrategyOut(
            id=strat.id,
            name=strat.name,
            description=strat.description,
            visibility=strat.visibility,
            created_at=strat.created_at,
        ),
        versions=[
            StrategyVersionOut(
                id=ver.id,
                strategy_id=ver.strategy_id,
                version=ver.version,
                rules_json=ver.rules_json,
                changelog=ver.changelog,
                created_at=ver.created_at,
            )
        ],
        latest_version_id=ver.id,
    )


@router.get("", response_model=list[StrategyListItemOut])
async def list_strategies(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    rows = (
        await session.execute(
            select(Strategy).where(Strategy.owner_user_id == user.id).order_by(Strategy.created_at.desc())
        )
    ).scalars().all()
    out: list[StrategyListItemOut] = []
    for strat in rows:
        versions = (
            await session.execute(
                select(StrategyVersion)
                .where(StrategyVersion.strategy_id == strat.id)
                .order_by(StrategyVersion.version.desc())
            )
        ).scalars().all()
        latest = versions[0] if versions else None
        out.append(
            StrategyListItemOut(
                id=strat.id,
                name=strat.name,
                description=strat.description,
                visibility=strat.visibility,
                created_at=strat.created_at,
                latest_version=StrategyVersionOut(
                    id=latest.id,
                    strategy_id=latest.strategy_id,
                    version=latest.version,
                    rules_json=latest.rules_json,
                    changelog=latest.changelog,
                    created_at=latest.created_at,
                )
                if latest
                else None,
            )
        )
    return out


@router.get("/{strategy_id}", response_model=StrategyDetailOut)
async def get_strategy(
    strategy_id: UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    strat = await _owned_strategy(strategy_id, user, session)
    versions = (
        await session.execute(
            select(StrategyVersion)
            .where(StrategyVersion.strategy_id == strat.id)
            .order_by(StrategyVersion.version.asc())
        )
    ).scalars().all()
    version_outs = [
        StrategyVersionOut(
            id=v.id,
            strategy_id=v.strategy_id,
            version=v.version,
            rules_json=v.rules_json,
            changelog=v.changelog,
            created_at=v.created_at,
        )
        for v in versions
    ]
    latest_id = version_outs[-1].id if version_outs else None
    return StrategyDetailOut(
        strategy=StrategyOut(
            id=strat.id,
            name=strat.name,
            description=strat.description,
            visibility=strat.visibility,
            created_at=strat.created_at,
        ),
        versions=version_outs,
        latest_version_id=latest_id,
    )


@router.patch("/{strategy_id}", response_model=StrategyOut)
async def patch_strategy(
    strategy_id: UUID,
    body: StrategyPatchRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    strat = await _owned_strategy(strategy_id, user, session)
    if strat.owner_user_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only owner can update strategy")
    if body.name is not None:
        strat.name = body.name.strip()
    if body.description is not None:
        strat.description = body.description.strip()
    await session.commit()
    await session.refresh(strat)
    return StrategyOut(
        id=strat.id,
        name=strat.name,
        description=strat.description,
        visibility=strat.visibility,
        created_at=strat.created_at,
    )


@router.delete("/{strategy_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_strategy(
    strategy_id: UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    strat = await _owned_strategy(strategy_id, user, session)
    if strat.owner_user_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only owner can delete strategy")
    version_ids = select(StrategyVersion.id).where(StrategyVersion.strategy_id == strat.id)
    await session.execute(
        update(Job).where(Job.strategy_version_id.in_(version_ids)).values(strategy_version_id=None)
    )
    await session.execute(delete(StrategyVersion).where(StrategyVersion.strategy_id == strat.id))
    await session.delete(strat)
    await session.commit()


@router.post("/{strategy_id}/versions", response_model=StrategyVersionOut, status_code=status.HTTP_201_CREATED)
async def create_strategy_version(
    strategy_id: UUID,
    body: StrategyVersionCreateRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    strat = await _owned_strategy(strategy_id, user, session)
    if strat.owner_user_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only owner can create versions")
    rules = StrategyRules.model_validate(body.rules_json)
    latest = (
        await session.execute(
            select(StrategyVersion)
            .where(StrategyVersion.strategy_id == strategy_id)
            .order_by(StrategyVersion.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    next_version = (latest.version + 1) if latest else 1
    ver = StrategyVersion(
        strategy_id=strategy_id,
        version=next_version,
        rules_json=rules.model_dump(),
        changelog=body.changelog or f"v{next_version}",
        created_by=user.id,
    )
    session.add(ver)
    await session.commit()
    await session.refresh(ver)
    return StrategyVersionOut(
        id=ver.id,
        strategy_id=ver.strategy_id,
        version=ver.version,
        rules_json=ver.rules_json,
        changelog=ver.changelog,
        created_at=ver.created_at,
    )
