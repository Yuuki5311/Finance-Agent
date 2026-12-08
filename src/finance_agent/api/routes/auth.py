from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from finance_agent.api.schemas import (
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserOut,
)
from finance_agent.auth.deps import get_current_user
from finance_agent.auth.passwords import hash_password, verify_password
from finance_agent.auth.tokens import create_access_token
from finance_agent.db.models import User
from finance_agent.db.session import get_session
from finance_agent.invites import InviteError, redeem_invite

router = APIRouter(prefix="/auth", tags=["auth"])


def _normalize_username(raw: str) -> str:
    return raw.strip().lower()


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def register(body: RegisterRequest, session: AsyncSession = Depends(get_session)):
    username = _normalize_username(body.username)
    existing = await session.scalar(select(User).where(User.username == username))
    if existing is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Username already registered")
    user = User(username=username, password_hash=hash_password(body.password), role="member")
    session.add(user)
    try:
        await session.flush()
        await redeem_invite(session, raw_code=body.invite_code, user_id=user.id)
        out = UserOut(id=user.id, username=user.username, role=user.role)
        await session.commit()
    except InviteError as exc:
        await session.rollback()
        raise HTTPException(exc.status_code, exc.message) from exc
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Username already registered")
    return out


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, session: AsyncSession = Depends(get_session)):
    username = _normalize_username(body.username)
    user = await session.scalar(select(User).where(User.username == username))
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid username or password")
    return TokenResponse(access_token=create_access_token(user.id, user.role))


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)):
    return UserOut(id=user.id, username=user.username, role=user.role)
