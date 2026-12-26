"""仓储弹性班月度工时预警日志（2026-12-24）。

每人每月最多一条记录，唯一键 (employee_id, month_key)。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0063_attendance_early_warning_log"
down_revision = "0062_attendance_exempt_positions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "attendance_early_warning_log",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("employee_id", sa.String(length=64), nullable=False),
        sa.Column("month_key", sa.String(length=7), nullable=False),
        sa.Column("total_minutes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["employee_id"], ["employee.id"]),
        sa.UniqueConstraint("employee_id", "month_key", name="uq_attendance_early_warning"),
    )
    op.create_index(
        "ix_attendance_early_warning_month",
        "attendance_early_warning_log",
        ["month_key"],
    )


def downgrade() -> None:
    op.drop_index("ix_attendance_early_warning_month", table_name="attendance_early_warning_log")
    op.drop_table("attendance_early_warning_log")
