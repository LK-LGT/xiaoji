"""部门周报（维度可配置）—— weekly_report_* 五张表。

Revision ID: 0052_weekly_report
Revises: 0051_migration_compat_columns

背景
----
部门主管按周提交周报（文字版 / Excel 表格版），每个部门的汇报指标不同
⇒ 维度由管理员在后台配置，不写死在代码里。

本迁移新增：

- ``weekly_report_dept_config``    —— 部门级配置（额外列、是否启用）；
- ``weekly_report_metric``         —— 部门汇报指标（稳定 metric_key）；
- ``weekly_report``                —— 一期周报（部门 × 周 × 汇报人）；
- ``weekly_report_item``           —— 表格版的一行（一行一件事）；
- ``weekly_report_metric_value``   —— 指标实填值（带口径快照，改配置不影响历史）。
"""

import sqlalchemy as sa
from alembic import op

revision = "0052_weekly_report"
down_revision = "0051_migration_compat_columns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "weekly_report_dept_config",
        sa.Column("department_id", sa.String(length=64), nullable=False),
        sa.Column("extra_columns", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["department_id"], ["department.id"]),
        sa.PrimaryKeyConstraint("department_id"),
    )

    op.create_table(
        "weekly_report_metric",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("department_id", sa.String(length=64), nullable=False),
        sa.Column("metric_key", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("target", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("unit", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["department_id"], ["department.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "department_id", "metric_key", name="uq_weekly_report_metric_key"
        ),
    )
    op.create_index(
        "ix_weekly_report_metric_dept", "weekly_report_metric", ["department_id"]
    )

    op.create_table(
        "weekly_report",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("department_id", sa.String(length=64), nullable=False),
        sa.Column("reporter_id", sa.String(length=64), nullable=False),
        sa.Column("week_key", sa.String(length=16), nullable=False),
        sa.Column("form_type", sa.String(length=16), nullable=False, server_default="text"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="DRAFT"),
        sa.Column("text_content", sa.JSON(), nullable=True),
        sa.Column("summary", sa.JSON(), nullable=True),
        sa.Column("sheet_token", sa.String(length=128), nullable=True),
        sa.Column("sheet_url", sa.String(length=512), nullable=True),
        sa.Column("submitted_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["department_id"], ["department.id"]),
        sa.ForeignKeyConstraint(["reporter_id"], ["employee.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "department_id", "week_key", "reporter_id", name="uq_weekly_report_period"
        ),
    )
    op.create_index("ix_weekly_report_week", "weekly_report", ["week_key"])
    op.create_index(
        "ix_weekly_report_dept_week", "weekly_report", ["department_id", "week_key"]
    )

    op.create_table(
        "weekly_report_item",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("report_id", sa.String(length=64), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("title", sa.Text(), nullable=False, server_default=""),
        sa.Column("owner", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("planned_date", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("progress", sa.Text(), nullable=False, server_default=""),
        sa.Column("completion", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("deliverable", sa.Text(), nullable=False, server_default=""),
        sa.Column("next_plan", sa.Text(), nullable=False, server_default=""),
        sa.Column("risk", sa.Text(), nullable=False, server_default=""),
        sa.Column("extra", sa.JSON(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.ForeignKeyConstraint(["report_id"], ["weekly_report.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_weekly_report_item_report", "weekly_report_item", ["report_id"])

    op.create_table(
        "weekly_report_metric_value",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("report_id", sa.String(length=64), nullable=False),
        sa.Column("metric_key", sa.String(length=64), nullable=False),
        sa.Column("metric_name", sa.String(length=128), nullable=False),
        sa.Column("target", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("unit", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("actual", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("mom", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.ForeignKeyConstraint(["report_id"], ["weekly_report.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_weekly_report_metric_value_report", "weekly_report_metric_value", ["report_id"]
    )
    op.create_index(
        "ix_weekly_report_metric_value_key", "weekly_report_metric_value", ["metric_key"]
    )


def downgrade() -> None:
    op.drop_index(
        "ix_weekly_report_metric_value_key", table_name="weekly_report_metric_value"
    )
    op.drop_index(
        "ix_weekly_report_metric_value_report", table_name="weekly_report_metric_value"
    )
    op.drop_table("weekly_report_metric_value")
    op.drop_index("ix_weekly_report_item_report", table_name="weekly_report_item")
    op.drop_table("weekly_report_item")
    op.drop_index("ix_weekly_report_dept_week", table_name="weekly_report")
    op.drop_index("ix_weekly_report_week", table_name="weekly_report")
    op.drop_table("weekly_report")
    op.drop_index("ix_weekly_report_metric_dept", table_name="weekly_report_metric")
    op.drop_table("weekly_report_metric")
    op.drop_table("weekly_report_dept_config")
