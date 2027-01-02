"""员工生命周期（入职—试用—转正—离职）字段与转正提醒日志（2026-12-30）。

- employee 新增生命周期列；全部可空，存量行不回填
  （转正/离职审批通过后的本地联动会按花名册记录回填）。
- 新增 probation_reminder_log：试用期转正提醒发送日志，唯一键保证同一
  员工同一转正日期同一节点对同一收件人只发一次。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0065_employee_lifecycle"
down_revision = "0064_hr_ledger_apply_log"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("employee") as batch:
        batch.add_column(sa.Column("lifecycle_stage", sa.String(length=16), nullable=True))
        batch.add_column(sa.Column("roster_record_id", sa.String(length=128), nullable=True))
        batch.add_column(sa.Column("onboarding_record_id", sa.String(length=128), nullable=True))
        batch.add_column(sa.Column("probation_months", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("probation_end_date", sa.Date(), nullable=True))
        batch.add_column(sa.Column("regularized_at", sa.Date(), nullable=True))
        batch.add_column(sa.Column("resigned_at", sa.Date(), nullable=True))
        batch.add_column(
            sa.Column("handover_to_employee_id", sa.String(length=64), nullable=True)
        )
        batch.add_column(sa.Column("handover_to_name", sa.String(length=128), nullable=True))
    op.create_index("ix_employee_roster_record_id", "employee", ["roster_record_id"])
    op.create_index("ix_employee_onboarding_record_id", "employee", ["onboarding_record_id"])

    op.create_table(
        "probation_reminder_log",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("employee_id", sa.String(length=64), nullable=False),
        sa.Column("probation_end_date", sa.Date(), nullable=False),
        sa.Column("milestone", sa.String(length=16), nullable=False),
        sa.Column("recipient_employee_id", sa.String(length=64), nullable=False),
        sa.Column("recipient_kind", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="failed"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint(
            "employee_id",
            "probation_end_date",
            "milestone",
            "recipient_employee_id",
            name="uq_probation_reminder_log",
        ),
    )
    op.create_index(
        "ix_probation_reminder_log_employee_id", "probation_reminder_log", ["employee_id"]
    )


def downgrade() -> None:
    op.drop_index(
        "ix_probation_reminder_log_employee_id", table_name="probation_reminder_log"
    )
    op.drop_table("probation_reminder_log")
    op.drop_index("ix_employee_onboarding_record_id", table_name="employee")
    op.drop_index("ix_employee_roster_record_id", table_name="employee")
    with op.batch_alter_table("employee") as batch:
        batch.drop_column("handover_to_name")
        batch.drop_column("handover_to_employee_id")
        batch.drop_column("resigned_at")
        batch.drop_column("regularized_at")
        batch.drop_column("probation_end_date")
        batch.drop_column("probation_months")
        batch.drop_column("onboarding_record_id")
        batch.drop_column("roster_record_id")
        batch.drop_column("lifecycle_stage")
