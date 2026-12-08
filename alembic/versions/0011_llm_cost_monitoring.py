"""llm_call_logs cost fields + llm_balance_snapshots

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("llm_call_logs", "job_id", existing_type=postgresql.UUID(as_uuid=True), nullable=True)
    op.add_column(
        "llm_call_logs",
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
    )
    op.add_column("llm_call_logs", sa.Column("feature", sa.String(64), nullable=True))
    op.add_column(
        "llm_call_logs",
        sa.Column("prompt_cache_hit_tokens", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "llm_call_logs",
        sa.Column("prompt_cache_miss_tokens", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "llm_call_logs",
        sa.Column("cost_usd", sa.Numeric(12, 6), server_default="0", nullable=False),
    )
    op.create_index("ix_llm_call_logs_user_id", "llm_call_logs", ["user_id"])

    op.create_table(
        "llm_balance_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("total_balance", sa.Numeric(14, 4), nullable=False, server_default="0"),
        sa.Column("granted_balance", sa.Numeric(14, 4), nullable=False, server_default="0"),
        sa.Column("topped_up_balance", sa.Numeric(14, 4), nullable=False, server_default="0"),
        sa.Column("is_available", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("raw_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="{}"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_llm_balance_snapshots_created_at", "llm_balance_snapshots", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_llm_balance_snapshots_created_at", table_name="llm_balance_snapshots")
    op.drop_table("llm_balance_snapshots")
    op.drop_index("ix_llm_call_logs_user_id", table_name="llm_call_logs")
    op.drop_column("llm_call_logs", "cost_usd")
    op.drop_column("llm_call_logs", "prompt_cache_miss_tokens")
    op.drop_column("llm_call_logs", "prompt_cache_hit_tokens")
    op.drop_column("llm_call_logs", "feature")
    op.drop_column("llm_call_logs", "user_id")
    op.alter_column("llm_call_logs", "job_id", existing_type=postgresql.UUID(as_uuid=True), nullable=False)
