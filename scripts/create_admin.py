"""Create (or promote / reset) an admin account.

Usage (from the project root, with the project's virtualenv active):

    PYTHONPATH=src python scripts/create_admin.py admin            # random password, printed once
    PYTHONPATH=src python scripts/create_admin.py admin --password '...'

Re-running for an existing username promotes it to admin, re-activates it and
sets the new password, so it doubles as the "reset admin password" tool.
"""

import argparse
import asyncio
import secrets
import string

from sqlalchemy import select

from finance_agent.auth.passwords import hash_password
from finance_agent.db import session as db_session
from finance_agent.db.models import User


def _random_password(length: int = 16) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


async def create_admin(username: str, password: str) -> str:
    username = username.strip().lower()
    async with db_session.async_session_factory() as session:
        user = await session.scalar(select(User).where(User.username == username))
        if user is None:
            session.add(
                User(
                    username=username,
                    password_hash=hash_password(password),
                    role="admin",
                    is_active=True,
                )
            )
            action = "created"
        else:
            user.password_hash = hash_password(password)
            user.role = "admin"
            user.is_active = True
            action = "promoted (password reset)"
        await session.commit()
    return action


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("username")
    parser.add_argument("--password", help="omit to generate a random one")
    args = parser.parse_args()
    if not 3 <= len(args.username.strip()) <= 32:
        raise SystemExit("username must be 3-32 characters")
    generated = args.password is None
    password = args.password or _random_password()
    if len(password) < 8 or len(password) > 72:
        raise SystemExit("password must be 8-72 characters")
    action = asyncio.run(create_admin(args.username, password))
    print(f"admin {args.username.strip().lower()!r}: {action}")
    if generated:
        print(f"password: {password}")


if __name__ == "__main__":
    main()
