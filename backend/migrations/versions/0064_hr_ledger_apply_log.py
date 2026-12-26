"""人事审批自动回写日志（2026-12-26）。

每条已通过审批记录（转正申请 / 离职申请）回写花名册的结果，唯一键
(source_table_id, record_id) 保证幂等。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0064_hr_ledger_apply_log"
down_revision = "0063_attendance_early_warning_log"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "hr_ledger_apply_log",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("source_table_id", sa.String(length=64), nullable=False),
        sa.Column("record_id", sa.String(length=128), nullable=False),
        sa.Column("flow", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="failed"),
        sa.Column("target_record_id", sa.String(length=128), nullable=True),
        sa.Column("summary", sa.JSON(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("applied_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint(
            "source_table_id", "record_id", name="uq_hr_ledger_apply_log"
        ),
    )


def downgrade() -> None:
    op.drop_table("hr_ledger_apply_log")
