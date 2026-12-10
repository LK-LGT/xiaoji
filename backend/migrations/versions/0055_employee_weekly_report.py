"""员工周报 —— 共用周报表 + ``report_type`` 隔离 + 提醒配置/日志（2026-12-10）。

Revision ID: 0055_employee_weekly_report
Revises: 0054_weekly_report_dynamic_fields

背景
----
员工周报（普通员工填报）与主管周报共用同一套 ``weekly_report*`` 表，
用 ``report_type`` 区分：

- ``department`` —— 主管周报（存量数据全部归这一类）；
- ``employee``   —— 员工周报（新增）。

所有唯一键/主键前补 ``report_type``，这样「同部门同周同人」的部门周报
与员工周报可以各存一份。新增两张提醒表：

- ``weekly_report_reminder_config`` —— 单行提醒配置（默认周五 17:00）；
- ``weekly_report_reminder_log``    —— 发送日志，唯一键
  ``(reminder_kind, week_key, employee_id)`` 保证进程重启 / 多实例不重复发。

SQLite 兼容
-----------
改列/删约束/改主键全部走 ``op.batch_alter_table(...)``（``render_as_batch``
会「建新表 → 拷数据 → 删旧表 → 改名」）。SQLite 反射不出主键约束名，
升级时用 ``naming_convention`` 给旧主键起名 ``pk_weekly_report_dept_config``；
PostgreSQL 直接用反射到的真实主键名。新列均带 ``server_default='department'``
（设计口径：保留服务端默认值），并在升级后显式回填一次兜底。
"""

import sqlalchemy as sa
from alembic import op

revision = "0055_employee_weekly_report"
down_revision = "0054_weekly_report_dynamic_fields"
branch_labels = None
depends_on = None

DEFAULT_REPORT_TYPE = "department"

#: 六张需要加 ``report_type`` 的存量表。
REPORT_TABLES = (
    "weekly_report",
    "weekly_report_dept_config",
    "weekly_report_config_version",
    "weekly_report_metric",
    "weekly_report_general_config",
    "weekly_report_general_version",
)

DEPT_CONFIG_TABLE = "weekly_report_dept_config"
DEPT_CONFIG_PK = "pk_weekly_report_dept_config"


def _report_type_column() -> sa.Column:
    return sa.Column(
        "report_type",
        sa.String(length=16),
        nullable=False,
        server_default=DEFAULT_REPORT_TYPE,
    )


def _upgrade_dept_config_pk() -> None:
    """把部门配置主键从 ``(department_id)`` 改为 ``(report_type, department_id)``。"""
    bind = op.get_bind()
    sqlite = bind.dialect.name == "sqlite"
    if sqlite:
        # SQLite 反射不出主键名（None）⇒ 用命名约定给旧主键一个名字才能 drop。
        convention = {"pk": "pk_%(table_name)s"}
        old_pk_name = DEPT_CONFIG_PK
    else:
        convention = None
        old_pk_name = (
            sa.inspect(bind).get_pk_constraint(DEPT_CONFIG_TABLE)["name"] or DEPT_CONFIG_PK
        )

    with op.batch_alter_table(
        DEPT_CONFIG_TABLE, recreate="always", naming_convention=convention
    ) as batch:
        batch.add_column(_report_type_column())
        batch.drop_constraint(old_pk_name, type_="primary")
        batch.create_primary_key(DEPT_CONFIG_PK, ["report_type", "department_id"])


def _downgrade_dept_config_pk() -> None:
    """恢复主键 ``(department_id)`` 并删掉 ``report_type``。"""
    # 0055 升级时已把主键命名为 ``pk_weekly_report_dept_config``，SQLite /
    # PostgreSQL 都能反射出来；反射不到才退回约定名。
    bind = op.get_bind()
    pk_name = (
        sa.inspect(bind).get_pk_constraint(DEPT_CONFIG_TABLE)["name"] or DEPT_CONFIG_PK
    )

    with op.batch_alter_table(DEPT_CONFIG_TABLE, recreate="always") as batch:
        batch.drop_constraint(pk_name, type_="primary")
        batch.drop_column("report_type")
        batch.create_primary_key("pk_weekly_report_dept_config_old", ["department_id"])


def _backfill_report_type() -> None:
    for table in REPORT_TABLES:
        op.execute(
            sa.text(
                f"UPDATE {table} SET report_type = '{DEFAULT_REPORT_TYPE}' "
                "WHERE report_type IS NULL"
            )
        )


def upgrade() -> None:
    # ── 1) weekly_report：加列 + 周期唯一键补 report_type + 类型索引 ──
    with op.batch_alter_table("weekly_report", recreate="always") as batch:
        batch.add_column(_report_type_column())
        batch.drop_constraint("uq_weekly_report_period", type_="unique")
        batch.create_unique_constraint(
            "uq_weekly_report_period",
            ["report_type", "department_id", "week_key", "reporter_id"],
        )
        batch.create_index("ix_weekly_report_report_type", ["report_type"])

    # ── 2) 部门配置：主键改为 (report_type, department_id) ──
    _upgrade_dept_config_pk()

    # ── 3) 发布快照 / 指标：唯一键补 report_type ──
    with op.batch_alter_table(
        "weekly_report_config_version", recreate="always"
    ) as batch:
        batch.add_column(_report_type_column())
        batch.drop_constraint("uq_weekly_report_config_version", type_="unique")
        batch.create_unique_constraint(
            "uq_weekly_report_config_version",
            ["report_type", "department_id", "version"],
        )

    with op.batch_alter_table("weekly_report_metric", recreate="always") as batch:
        batch.add_column(_report_type_column())
        batch.drop_constraint("uq_weekly_report_metric_key", type_="unique")
        batch.create_unique_constraint(
            "uq_weekly_report_metric_key",
            ["report_type", "department_id", "metric_key"],
        )

    # ── 4) 通用模板：按 report_type 各一行 / 各一版 ──
    with op.batch_alter_table("weekly_report_general_config", recreate="always") as batch:
        batch.add_column(_report_type_column())
        batch.create_unique_constraint(
            "uq_weekly_report_general_config_type", ["report_type"]
        )

    with op.batch_alter_table(
        "weekly_report_general_version", recreate="always"
    ) as batch:
        batch.add_column(_report_type_column())
        batch.drop_constraint("uq_weekly_report_general_version", type_="unique")
        batch.create_unique_constraint(
            "uq_weekly_report_general_version", ["report_type", "version"]
        )

    # ── 5) 存量回填兜底（新列本身有 server_default，理论上不会有 NULL）──
    _backfill_report_type()

    # ── 6) 提醒配置（单行）+ 提醒日志（唯一键去重）──
    op.create_table(
        "weekly_report_reminder_config",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "enabled", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
        sa.Column(
            "first_weekday", sa.Integer(), nullable=False, server_default="5"
        ),
        sa.Column(
            "first_time", sa.String(length=5), nullable=False, server_default="17:00"
        ),
        sa.Column(
            "second_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "second_weekday", sa.Integer(), nullable=False, server_default="1"
        ),
        sa.Column(
            "second_time", sa.String(length=5), nullable=False, server_default="10:00"
        ),
        sa.Column(
            "hr_digest_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "weekly_report_reminder_log",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("reminder_kind", sa.String(length=16), nullable=False),
        sa.Column("week_key", sa.String(length=16), nullable=False),
        sa.Column("employee_id", sa.String(length=64), nullable=False),
        sa.Column("target_type", sa.String(length=16), nullable=False),
        sa.Column("sent_at", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "reminder_kind",
            "week_key",
            "employee_id",
            name="uq_weekly_reminder_log",
        ),
    )


def downgrade() -> None:
    op.drop_table("weekly_report_reminder_log")
    op.drop_table("weekly_report_reminder_config")

    with op.batch_alter_table(
        "weekly_report_general_version", recreate="always"
    ) as batch:
        batch.drop_constraint("uq_weekly_report_general_version", type_="unique")
        batch.drop_column("report_type")
        batch.create_unique_constraint(
            "uq_weekly_report_general_version", ["version"]
        )

    with op.batch_alter_table("weekly_report_general_config", recreate="always") as batch:
        batch.drop_constraint(
            "uq_weekly_report_general_config_type", type_="unique"
        )
        batch.drop_column("report_type")

    with op.batch_alter_table("weekly_report_metric", recreate="always") as batch:
        batch.drop_constraint("uq_weekly_report_metric_key", type_="unique")
        batch.drop_column("report_type")
        batch.create_unique_constraint(
            "uq_weekly_report_metric_key", ["department_id", "metric_key"]
        )

    with op.batch_alter_table(
        "weekly_report_config_version", recreate="always"
    ) as batch:
        batch.drop_constraint("uq_weekly_report_config_version", type_="unique")
        batch.drop_column("report_type")
        batch.create_unique_constraint(
            "uq_weekly_report_config_version", ["department_id", "version"]
        )

    _downgrade_dept_config_pk()

    with op.batch_alter_table("weekly_report", recreate="always") as batch:
        batch.drop_index("ix_weekly_report_report_type")
        batch.drop_constraint("uq_weekly_report_period", type_="unique")
        batch.drop_column("report_type")
        batch.create_unique_constraint(
            "uq_weekly_report_period", ["department_id", "week_key", "reporter_id"]
        )
