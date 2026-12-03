from datetime import datetime, timedelta, timezone
from uuid import UUID

from jose import jwt

from finance_agent.config import get_settings


def create_access_token(user_id: UUID, role: str) -> str:
    s = get_settings()
    exp = datetime.now(timezone.utc) + timedelta(minutes=s.access_token_expire_minutes)
    return jwt.encode(
        {"sub": str(user_id), "role": role, "exp": exp},
        s.jwt_secret,
        algorithm=s.jwt_algorithm,
    )


def decode_access_token(token: str) -> dict:
    s = get_settings()
    return jwt.decode(token, s.jwt_secret, algorithms=[s.jwt_algorithm])
