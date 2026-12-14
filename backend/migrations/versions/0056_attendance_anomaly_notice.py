"""考勤异常次日提醒：批次表 + 逐人日志（2026-12-11）。

Revision ID: 0056_attendance_anomaly_notice
Revises: 0055_employee_weekly_report
"""

import sqlalchemy as sa
from alembic import op

revision = "0056_attendance_anomaly_notice"
down_revision = "0055_employee_weekly_report"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "attendance_anomaly_notice_run",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("sync_status", sa.String(length=16), nullable=True),
        sa.Column("candidate_count", sa.Integer(), nullable=False),
        sa.Column("sent_count", sa.Integer(), nullable=False),
        sa.Column("failed_count", sa.Integer(), nullable=False),
        sa.Column("skipped_count", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("work_date", name="uq_attendance_notice_run_date"),
    )
    op.create_index(
        "ix_attendance_notice_run_status",
        "attendance_anomaly_notice_run",
        ["status"],
    )

    op.create_table(
        "attendance_anomaly_notice_log",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("employee_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=True),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("anomaly_detail", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["employee_id"], ["employee.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "employee_id", "work_date", name="uq_attendance_notice_log"
        ),
    )
    op.create_index(
        "ix_attendance_notice_log_date_status",
        "attendance_anomaly_notice_log",
        ["work_date", "status"],
    )
    op.create_index(
        "ix_attendance_notice_log_employee",
        "attendance_anomaly_notice_log",
        ["employee_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_attendance_notice_log_employee", table_name="attendance_anomaly_notice_log")
    op.drop_index(
        "ix_attendance_notice_log_date_status", table_name="attendance_anomaly_notice_log"
    )
    op.drop_table("attendance_anomaly_notice_log")
    op.drop_index("ix_attendance_notice_run_status", table_name="attendance_anomaly_notice_run")
    op.drop_table("attendance_anomaly_notice_run")
