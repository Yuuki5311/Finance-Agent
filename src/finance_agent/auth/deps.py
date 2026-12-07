from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError
from sqlalchemy.ext.asyncio import AsyncSession

from finance_agent.auth.tokens import decode_access_token
from finance_agent.db.models import User
from finance_agent.db.session import get_session

_bearer = HTTPBearer(auto_error=False)


async def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    session: AsyncSession = Depends(get_session),
) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if creds is None:
        raise unauthorized
    try:
        payload = decode_access_token(creds.credentials)
        user_id = UUID(payload["sub"])
    except (JWTError, KeyError, ValueError):
        raise unauthorized
    user = await session.get(User, user_id)
    if user is None or not user.is_active:
        raise unauthorized
    return user


async def require_admin(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    session: AsyncSession = Depends(get_session),
) -> User:
    """Admin-only gate that is invisible to everyone else.

    Anonymous callers, regular users and bad tokens all get the same 404 a
    non-existent path would, so the admin API cannot be discovered by probing.
    """
    not_found = HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    if creds is None:
        raise not_found
    try:
        user_id = UUID(decode_access_token(creds.credentials)["sub"])
    except (JWTError, KeyError, ValueError):
        raise not_found from None
    user = await session.get(User, user_id)
    if user is None or not user.is_active or user.role != "admin":
        raise not_found
    return user
