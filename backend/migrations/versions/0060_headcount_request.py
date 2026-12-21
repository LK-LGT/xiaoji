"""增员需求模块：需求单与审批流转记录（2026-12-21）。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0060_headcount_request"
down_revision = "0059_attendance_position_exempt"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "headcount_request",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("request_no", sa.String(length=32), nullable=False),
        sa.Column("department_id", sa.String(length=64), nullable=False),
        sa.Column("position", sa.String(length=128), nullable=False),
        sa.Column("headcount", sa.Integer(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("requirements", sa.Text(), nullable=True),
        sa.Column("expected_on", sa.Date(), nullable=True),
        sa.Column("priority", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("applicant_id", sa.String(length=64), nullable=False),
        sa.Column("decided_by", sa.String(length=64), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["department_id"], ["department.id"]),
        sa.ForeignKeyConstraint(["applicant_id"], ["employee.id"]),
        sa.ForeignKeyConstraint(["decided_by"], ["employee.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("request_no", name="uq_headcount_request_no"),
    )
    op.create_index("ix_headcount_request_status", "headcount_request", ["status"])
    op.create_index(
        "ix_headcount_request_department_status",
        "headcount_request",
        ["department_id", "status"],
    )
    op.create_index("ix_headcount_request_applicant", "headcount_request", ["applicant_id"])

    op.create_table(
        "headcount_request_approval",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("operator_id", sa.String(length=64), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["request_id"], ["headcount_request.id"]),
        sa.ForeignKeyConstraint(["operator_id"], ["employee.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_headcount_request_approval_request",
        "headcount_request_approval",
        ["request_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_headcount_request_approval_request",
        table_name="headcount_request_approval",
    )
    op.drop_table("headcount_request_approval")
    op.drop_index("ix_headcount_request_applicant", table_name="headcount_request")
    op.drop_index("ix_headcount_request_department_status", table_name="headcount_request")
    op.drop_index("ix_headcount_request_status", table_name="headcount_request")
    op.drop_table("headcount_request")
