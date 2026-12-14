"""考勤周期提醒：发送日志 + 月度核对状态 + 异议（2026-12-14）。

Revision ID: 0057_attendance_period_notice
Revises: 0056_attendance_anomaly_notice
"""

import sqlalchemy as sa
from alembic import op

revision = "0057_attendance_period_notice"
down_revision = "0056_attendance_anomaly_notice"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "attendance_period_notice_log",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("notice_type", sa.String(length=16), nullable=False),
        sa.Column("period_key", sa.String(length=16), nullable=False),
        sa.Column("employee_id", sa.String(length=64), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=True),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("summary", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["employee_id"], ["employee.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "notice_type",
            "period_key",
            "employee_id",
            name="uq_attendance_period_notice",
        ),
    )
    op.create_index(
        "ix_attendance_period_notice_period",
        "attendance_period_notice_log",
        ["notice_type", "period_key", "status"],
    )
    op.create_index(
        "ix_attendance_period_notice_employee",
        "attendance_period_notice_log",
        ["employee_id"],
    )

    op.create_table(
        "attendance_month_reconcile",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("employee_id", sa.String(length=64), nullable=False),
        sa.Column("period_key", sa.String(length=16), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=True),
        sa.Column("period_end", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(), nullable=True),
        sa.Column("dispute_count", sa.Integer(), nullable=False),
        sa.Column("remind_sent_at", sa.DateTime(), nullable=True),
        sa.Column("locked_at", sa.DateTime(), nullable=True),
        sa.Column("card_message_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["employee_id"], ["employee.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "employee_id",
            "period_key",
            name="uq_attendance_month_reconcile",
        ),
    )
    op.create_index(
        "ix_attendance_month_reconcile_period",
        "attendance_month_reconcile",
        ["period_key", "status"],
    )

    op.create_table(
        "attendance_month_dispute",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("employee_id", sa.String(length=64), nullable=False),
        sa.Column("period_key", sa.String(length=16), nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("handled_by", sa.String(length=64), nullable=True),
        sa.Column("handled_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["employee_id"], ["employee.id"]),
        sa.ForeignKeyConstraint(["handled_by"], ["employee.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_attendance_month_dispute_period",
        "attendance_month_dispute",
        ["period_key", "status"],
    )
    op.create_index(
        "ix_attendance_month_dispute_employee",
        "attendance_month_dispute",
        ["employee_id", "work_date"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_attendance_month_dispute_employee", table_name="attendance_month_dispute"
    )
    op.drop_index(
        "ix_attendance_month_dispute_period", table_name="attendance_month_dispute"
    )
    op.drop_table("attendance_month_dispute")
    op.drop_index(
        "ix_attendance_month_reconcile_period", table_name="attendance_month_reconcile"
    )
    op.drop_table("attendance_month_reconcile")
    op.drop_index(
        "ix_attendance_period_notice_employee",
        table_name="attendance_period_notice_log",
    )
    op.drop_index(
        "ix_attendance_period_notice_period", table_name="attendance_period_notice_log"
    )
    op.drop_table("attendance_period_notice_log")
