"""strategy categories table + rename default category

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        sa.text("UPDATE strategies SET category = '默认策略' WHERE category = '未分类' OR category = ''")
    )
    op.alter_column(
        "strategies",
        "category",
        existing_type=sa.String(length=64),
        server_default="默认策略",
        existing_nullable=False,
    )
    op.create_table(
        "strategy_categories",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "owner_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id"),
            nullable=False,
        ),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("owner_user_id", "name", name="uq_strategy_categories_owner_name"),
    )
    op.create_index(
        "ix_strategy_categories_owner_user_id",
        "strategy_categories",
        ["owner_user_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_strategy_categories_owner_user_id", table_name="strategy_categories")
    op.drop_table("strategy_categories")
    op.execute(
        sa.text("UPDATE strategies SET category = '未分类' WHERE category = '默认策略'")
    )
    op.alter_column(
        "strategies",
        "category",
        existing_type=sa.String(length=64),
        server_default="未分类",
        existing_nullable=False,
    )
