"""月度考勤审核通过后的余休结转余额（小时口径，2027-01-02）。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0069_attendance_rest_balance"
down_revision = "0068_personality_recruit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "attendance_rest_balance",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("employee_id", sa.String(length=64), sa.ForeignKey("employee.id"), nullable=False),
        sa.Column("source_period_key", sa.String(length=16), nullable=False),
        sa.Column("period_key", sa.String(length=16), nullable=False),
        sa.Column("carry_days", sa.Float(), nullable=False),
        sa.Column("daily_hours", sa.Float(), nullable=False),
        sa.Column("carry_hours", sa.Float(), nullable=False),
        sa.Column("approved_by", sa.String(length=64), nullable=True),
        sa.Column("approved_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("employee_id", "period_key", name="uq_attendance_rest_balance"),
    )
    op.create_index("ix_attendance_rest_balance_period", "attendance_rest_balance", ["period_key"])


def downgrade() -> None:
    op.drop_table("attendance_rest_balance")
