"""rename users.email to users.username (existing values stay valid as usernames)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-07
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("users", "email", new_column_name="username")
    op.execute("ALTER INDEX ix_users_email RENAME TO ix_users_username")


def downgrade() -> None:
    op.execute("ALTER INDEX ix_users_username RENAME TO ix_users_email")
    op.alter_column("users", "username", new_column_name="email")
