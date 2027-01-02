"""考勤模板口径配置（人事部管理员可在工作台配置，2027-01-02）。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0066_attendance_settings"
down_revision = "0065_employee_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "attendance_setting",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("rest_mode", sa.String(length=16), nullable=False, server_default="weekly"),
        sa.Column("rest_weekday", sa.Integer(), nullable=False, server_default="6"),
        sa.Column("fixed_rest_days", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("default_daily_hours", sa.Float(), nullable=False, server_default="9.0"),
        sa.Column("no_shift_department_ids", sa.JSON(), nullable=True),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("attendance_setting")
