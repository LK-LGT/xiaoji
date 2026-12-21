"""人事台账：飞书多维表格同步元数据与记录（2026-12-21）。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0061_hr_ledger"
down_revision = "0060_headcount_request"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "hr_ledger_table",
        sa.Column("table_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("columns", sa.JSON(), nullable=False),
        sa.Column("record_count", sa.Integer(), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("last_synced_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("table_id"),
    )
    op.create_table(
        "hr_ledger_record",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("table_id", sa.String(length=64), nullable=False),
        sa.Column("record_id", sa.String(length=128), nullable=False),
        sa.Column("sort_index", sa.Integer(), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("synced_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["table_id"], ["hr_ledger_table.table_id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("table_id", "record_id", name="uq_hr_ledger_record"),
    )
    op.create_index(
        "ix_hr_ledger_record_table_sort",
        "hr_ledger_record",
        ["table_id", "sort_index"],
    )


def downgrade() -> None:
    op.drop_index("ix_hr_ledger_record_table_sort", table_name="hr_ledger_record")
    op.drop_table("hr_ledger_record")
    op.drop_table("hr_ledger_table")
