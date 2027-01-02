"""部门/个人休息制度覆盖（大小周等，2027-01-02）。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0067_attendance_rest_rules"
down_revision = "0066_attendance_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "attendance_rest_rule",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("scope_type", sa.String(length=16), nullable=False),
        sa.Column("scope_id", sa.String(length=64), nullable=False),
        sa.Column("rest_mode", sa.String(length=16), nullable=False),
        sa.Column("rest_weekday", sa.Integer(), nullable=True),
        sa.Column("big_rest_weekdays", sa.JSON(), nullable=True),
        sa.Column("small_rest_weekdays", sa.JSON(), nullable=True),
        sa.Column("fixed_rest_days", sa.Integer(), nullable=True),
        sa.Column("anchor_date", sa.Date(), nullable=True),
        sa.Column("anchor_big", sa.Boolean(), nullable=True),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("scope_type", "scope_id", name="uq_attendance_rest_rule_scope"),
    )


def downgrade() -> None:
    op.drop_table("attendance_rest_rule")
