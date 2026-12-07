"""limit_up_entries + limit_up_notes for 涨停聚焦 ladder

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "limit_up_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("ticker", sa.String(16), nullable=False),
        sa.Column("name", sa.String(64), nullable=False, server_default=""),
        sa.Column("board_count", sa.Integer(), nullable=False),
        sa.Column("industry", sa.String(64), nullable=False, server_default=""),
        sa.Column(
            "raw_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("trade_date", "ticker", name="uq_limit_up_entries_date_ticker"),
    )
    op.create_index("ix_limit_up_entries_trade_date", "limit_up_entries", ["trade_date"])

    op.create_table(
        "limit_up_notes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "owner_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id"),
            nullable=False,
        ),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("ticker", sa.String(16), nullable=False),
        sa.Column("board_count", sa.Integer(), nullable=False),
        sa.Column("note_text", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "owner_user_id",
            "trade_date",
            "ticker",
            name="uq_limit_up_notes_owner_date_ticker",
        ),
    )
    op.create_index("ix_limit_up_notes_owner_user_id", "limit_up_notes", ["owner_user_id"])
    op.create_index("ix_limit_up_notes_trade_date", "limit_up_notes", ["trade_date"])


def downgrade() -> None:
    op.drop_index("ix_limit_up_notes_trade_date", table_name="limit_up_notes")
    op.drop_index("ix_limit_up_notes_owner_user_id", table_name="limit_up_notes")
    op.drop_table("limit_up_notes")
    op.drop_index("ix_limit_up_entries_trade_date", table_name="limit_up_entries")
    op.drop_table("limit_up_entries")
