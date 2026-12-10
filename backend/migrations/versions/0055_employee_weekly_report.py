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

方言兼容
--------
**SQLite**：改约束必须 ``op.batch_alter_table(..., recreate="always")``
（「建新表 → 拷数据 → 删旧表 → 改名」）。SQLite 反射不出未命名主键名，
升级时用 ``naming_convention`` 给旧主键起名 ``pk_weekly_report_dept_config``。

**PostgreSQL**：**不重建表**，直接用 ``ALTER TABLE`` 增列 / 换约束 / 建索引。
``batch_alter_table(recreate="always")`` 在 PG 上也会走「DROP TABLE + 重建」：
``weekly_report`` 被子表 ``weekly_report_item`` / ``weekly_report_metric_value``
外键引用，DROP 会因 inbound FK 失败；即使没有 FK，重建表也会丢失
serial 序列 / 默认值。因此 PG 分支一律走普通 ``op.*``，保留原表、序列与 FK。

新列均带 ``server_default='department'``（设计口径：保留服务端默认值），
并在升级后显式回填一次兜底。
"""

from contextlib import contextmanager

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


def _is_sqlite() -> bool:
    return op.get_bind().dialect.name == "sqlite"


class _DirectOps:
    """PostgreSQL 分支：与 batch 同名方法，直接发 ALTER 语句（不重建表）。"""

    def __init__(self, table: str) -> None:
        self.table = table

    def add_column(self, column: sa.Column) -> None:
        op.add_column(self.table, column)

    def drop_column(self, name: str) -> None:
        op.drop_column(self.table, name)

    def drop_constraint(self, name: str, type_: str) -> None:
        op.drop_constraint(name, self.table, type_=type_)

    def create_unique_constraint(self, name: str, columns: list[str]) -> None:
        op.create_unique_constraint(name, self.table, columns)

    def create_primary_key(self, name: str, columns: list[str]) -> None:
        op.create_primary_key(name, self.table, columns)

    def create_index(self, name: str, columns: list[str]) -> None:
        op.create_index(name, self.table, columns)

    def drop_index(self, name: str) -> None:
        op.drop_index(name, table_name=self.table)


@contextmanager
def _alter(table: str, naming_convention: dict | None = None):
    """SQLite 走 batch 重建；其它方言（PG）走普通 ALTER，保留表/序列/FK。"""
    if _is_sqlite():
        with op.batch_alter_table(
            table, recreate="always", naming_convention=naming_convention
        ) as batch:
            yield batch
    else:
        yield _DirectOps(table)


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
    if _is_sqlite():
        # SQLite 反射不出未命名主键 ⇒ 用命名约定给旧主键一个名字才能 drop。
        convention = {"pk": "pk_%(table_name)s"}
        old_pk_name = DEPT_CONFIG_PK
    else:
        convention = None
        old_pk_name = (
            sa.inspect(bind).get_pk_constraint(DEPT_CONFIG_TABLE)["name"]
            or DEPT_CONFIG_PK
        )

    with _alter(DEPT_CONFIG_TABLE, naming_convention=convention) as table:
        table.add_column(_report_type_column())
        table.drop_constraint(old_pk_name, type_="primary")
        table.create_primary_key(DEPT_CONFIG_PK, ["report_type", "department_id"])


def _downgrade_dept_config_pk() -> None:
    """恢复主键 ``(department_id)`` 并删掉 ``report_type``。"""
    # 0055 升级时已把主键命名为 ``pk_weekly_report_dept_config``，SQLite /
    # PostgreSQL 都能反射出来；反射不到才退回约定名。
    pk_name = (
        sa.inspect(op.get_bind()).get_pk_constraint(DEPT_CONFIG_TABLE)["name"]
        or DEPT_CONFIG_PK
    )

    with _alter(DEPT_CONFIG_TABLE) as table:
        table.drop_constraint(pk_name, type_="primary")
        table.drop_column("report_type")
        table.create_primary_key(DEPT_CONFIG_PK, ["department_id"])


def _backfill_report_type() -> None:
    for table in REPORT_TABLES:
        op.execute(
            sa.text(
                f"UPDATE {table} SET report_type = '{DEFAULT_REPORT_TYPE}' "
                "WHERE report_type IS NULL"
            )
        )


def _reset_general_config_sequence() -> None:
    """PG：0054 用显式 ``id=1`` 种下通用模板行，serial 序列不推进。

    之后员工行懒创建（不传 id）时 ``nextval`` 仍返回 1，会撞上既有主键。
    这里把序列对齐到 ``MAX(id)``：有行时 ``is_called=true``（下一个 =
    MAX+1），空表时 ``is_called=false``（下一个 = 1）。SQLite 的 rowid
    自动取 ``max+1``，不执行本语句。
    """
    if _is_sqlite():
        return
    op.execute(
        sa.text(
            "SELECT setval("
            "pg_get_serial_sequence('weekly_report_general_config', 'id'), "
            "COALESCE((SELECT MAX(id) FROM weekly_report_general_config), 1), "
            "(SELECT MAX(id) FROM weekly_report_general_config) IS NOT NULL"
            ")"
        )
    )


def upgrade() -> None:
    # ── 1) weekly_report：加列 + 周期唯一键补 report_type + 类型索引 ──
    with _alter("weekly_report") as table:
        table.add_column(_report_type_column())
        table.drop_constraint("uq_weekly_report_period", type_="unique")
        table.create_unique_constraint(
            "uq_weekly_report_period",
            ["report_type", "department_id", "week_key", "reporter_id"],
        )
        table.create_index("ix_weekly_report_report_type", ["report_type"])

    # ── 2) 部门配置：主键改为 (report_type, department_id) ──
    _upgrade_dept_config_pk()

    # ── 3) 发布快照 / 指标：唯一键补 report_type ──
    with _alter("weekly_report_config_version") as table:
        table.add_column(_report_type_column())
        table.drop_constraint("uq_weekly_report_config_version", type_="unique")
        table.create_unique_constraint(
            "uq_weekly_report_config_version",
            ["report_type", "department_id", "version"],
        )

    with _alter("weekly_report_metric") as table:
        table.add_column(_report_type_column())
        table.drop_constraint("uq_weekly_report_metric_key", type_="unique")
        table.create_unique_constraint(
            "uq_weekly_report_metric_key",
            ["report_type", "department_id", "metric_key"],
        )

    # ── 4) 通用模板：按 report_type 各一行 / 各一版 ──
    with _alter("weekly_report_general_config") as table:
        table.add_column(_report_type_column())
        table.create_unique_constraint(
            "uq_weekly_report_general_config_type", ["report_type"]
        )

    with _alter("weekly_report_general_version") as table:
        table.add_column(_report_type_column())
        table.drop_constraint("uq_weekly_report_general_version", type_="unique")
        table.create_unique_constraint(
            "uq_weekly_report_general_version", ["report_type", "version"]
        )

    # ── 5) 存量回填兜底（新列本身有 server_default，理论上不会有 NULL）──
    _backfill_report_type()
    _reset_general_config_sequence()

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

    with _alter("weekly_report_general_version") as table:
        table.drop_constraint("uq_weekly_report_general_version", type_="unique")
        table.drop_column("report_type")
        table.create_unique_constraint(
            "uq_weekly_report_general_version", ["version"]
        )

    with _alter("weekly_report_general_config") as table:
        table.drop_constraint(
            "uq_weekly_report_general_config_type", type_="unique"
        )
        table.drop_column("report_type")

    with _alter("weekly_report_metric") as table:
        table.drop_constraint("uq_weekly_report_metric_key", type_="unique")
        table.drop_column("report_type")
        table.create_unique_constraint(
            "uq_weekly_report_metric_key", ["department_id", "metric_key"]
        )

    with _alter("weekly_report_config_version") as table:
        table.drop_constraint("uq_weekly_report_config_version", type_="unique")
        table.drop_column("report_type")
        table.create_unique_constraint(
            "uq_weekly_report_config_version", ["department_id", "version"]
        )

    _downgrade_dept_config_pk()

    with _alter("weekly_report") as table:
        table.drop_index("ix_weekly_report_report_type")
        table.drop_constraint("uq_weekly_report_period", type_="unique")
        table.drop_column("report_type")
        table.create_unique_constraint(
            "uq_weekly_report_period", ["department_id", "week_key", "reporter_id"]
        )
