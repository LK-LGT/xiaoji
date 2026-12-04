"""迁移兼容：网盘文件 ID 扩为 BIGINT、成果完成情况扩到 128 字符。

Revision ID: 0051_migration_compat_columns
Revises: 0050_employee_shift_day

背景
----
SQLite → PostgreSQL 迁移时发现两处历史数据超出模型列宽：

- ``pan_workload_file.fs_id``：百度网盘文件 ID 已达 1.1e15，SQLite 能存，
  PostgreSQL ``INTEGER`` 上限只有 2.1e9，导致迁移报 22003；
- ``result.completion_status``：历史数据里存了 38~39 个汉字的说明文本，
  PostgreSQL ``VARCHAR(32)`` 报 22001。

两处都是「列宽小于真实数据」，扩宽即可，不截断、不改写业务值。
"""

import sqlalchemy as sa
from alembic import op

revision = "0051_migration_compat_columns"
down_revision = "0050_employee_shift_day"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("pan_workload_file") as batch:
        batch.alter_column(
            "fs_id",
            existing_type=sa.Integer(),
            type_=sa.BigInteger(),
            existing_nullable=False,
        )
    with op.batch_alter_table("result") as batch:
        batch.alter_column(
            "completion_status",
            existing_type=sa.String(length=32),
            type_=sa.String(length=128),
            existing_nullable=False,
        )
    # 早期迁移把 config_version 建成了 INTEGER，ORM 实际是 String(64)
    # （值形如 R6E2E-v1），PostgreSQL 无法把字符串写进整数列。
    with op.batch_alter_table("config_snapshot") as batch:
        batch.alter_column(
            "config_version",
            existing_type=sa.Integer(),
            type_=sa.String(length=64),
            existing_nullable=True,
            postgresql_using="config_version::varchar(64)",
        )


def downgrade() -> None:
    # 只有确认目标库里没有超过旧列宽的值时才可回退，否则 PostgreSQL 会拒绝。
    with op.batch_alter_table("config_snapshot") as batch:
        batch.alter_column(
            "config_version",
            existing_type=sa.String(length=64),
            type_=sa.Integer(),
            existing_nullable=True,
            postgresql_using="config_version::integer",
        )
    with op.batch_alter_table("result") as batch:
        batch.alter_column(
            "completion_status",
            existing_type=sa.String(length=128),
            type_=sa.String(length=32),
            existing_nullable=False,
        )
    with op.batch_alter_table("pan_workload_file") as batch:
        batch.alter_column(
            "fs_id",
            existing_type=sa.BigInteger(),
            type_=sa.Integer(),
            existing_nullable=False,
        )
