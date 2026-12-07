"""backfill activity_logs from jobs created before auditing existed

So every user's 「操作记录」 also covers earlier analyses/screens/backtests, whose
results are already stored. Rows are flagged ``backfilled`` and skipped for jobs
that already have a live-logged entry.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-07
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO activity_logs
            (id, user_id, username, method, path, status_code, label, detail, created_at)
        SELECT
            gen_random_uuid(),
            j.owner_user_id,
            u.username,
            'POST',
            CASE j.job_type
                WHEN 'strategy_screen' THEN '/jobs/strategy-screen'
                WHEN 'strategy_backtest' THEN '/jobs/strategy-backtest'
                ELSE '/jobs/single-stock'
            END,
            202,
            CASE j.job_type
                WHEN 'strategy_screen' THEN '提交策略选股'
                WHEN 'strategy_backtest' THEN '提交策略回测'
                ELSE '提交单股分析'
            END,
            jsonb_build_object('job_id', j.id::text, 'backfilled', true),
            j.created_at
        FROM jobs j
        JOIN users u ON u.id = j.owner_user_id
        WHERE j.job_type IN ('strategy_screen', 'strategy_backtest', 'single_stock_analysis')
          AND NOT EXISTS (
              SELECT 1 FROM activity_logs a WHERE a.detail->>'job_id' = j.id::text
          )
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM activity_logs WHERE detail->>'backfilled' = 'true'")
