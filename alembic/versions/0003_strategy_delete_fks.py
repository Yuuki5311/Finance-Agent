"""strategy delete FK actions

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("strategy_versions_strategy_id_fkey", "strategy_versions", type_="foreignkey")
    op.create_foreign_key(
        "fk_strategy_versions_strategy_id",
        "strategy_versions",
        "strategies",
        ["strategy_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_constraint("fk_jobs_strategy_version_id", "jobs", type_="foreignkey")
    op.create_foreign_key(
        "fk_jobs_strategy_version_id",
        "jobs",
        "strategy_versions",
        ["strategy_version_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_jobs_strategy_version_id", "jobs", type_="foreignkey")
    op.create_foreign_key(
        "fk_jobs_strategy_version_id",
        "jobs",
        "strategy_versions",
        ["strategy_version_id"],
        ["id"],
    )
    op.drop_constraint("fk_strategy_versions_strategy_id", "strategy_versions", type_="foreignkey")
    op.create_foreign_key(
        "strategy_versions_strategy_id_fkey",
        "strategy_versions",
        "strategies",
        ["strategy_id"],
        ["id"],
    )
