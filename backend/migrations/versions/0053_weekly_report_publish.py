"""周报配置「发布才生效」—— 草稿 / 发布快照两态（2026-12-09）。

Revision ID: 0053_weekly_report_publish
Revises: 0052_weekly_report

背景
----
用户口径（2026-12-09）：「应该是发布才生效，不是保存即生效」。
管理员在后台改维度（指标 / 额外列 / 文字版段落）只是**草稿**，
点「发布」之后主管端才看到新模板 ⇒ 改一半的配置不会漏给主管。

本迁移新增：

- ``weekly_report_dept_config.text_sections`` —— 文字版段落模板（可增删改）；
- ``weekly_report_config_version``            —— 部门配置的发布快照（版本号递增）。

数据回填
--------
对**已经有草稿**（配置行或指标行）的部门，把当前草稿状态直接发布为 v1，
这样上线后主管端不至于一片「模板尚未发布」的空白。
没有配置也没指标的部门不建版本（首次配置才发 v1）。
"""

import json
from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision = "0053_weekly_report_publish"
down_revision = "0052_weekly_report"
branch_labels = None
depends_on = None

#: 与 ``services/weekly_report_config.DEFAULT_TEXT_SECTIONS`` 保持一致。
#: 迁移里不 import 应用代码 —— 快照就该钉死在迁移那一刻。
DEFAULT_TEXT_SECTIONS = [
    {
        "key": "done",
        "title": "本周完成",
        "placeholder": "写清做成了什么，一行一件",
        "required": True,
    },
    {
        "key": "data",
        "title": "关键数据",
        "placeholder": "引用表格版指标口径",
        "required": False,
    },
    {
        "key": "next",
        "title": "下周计划",
        "placeholder": "下周要推进的事",
        "required": True,
    },
    {
        "key": "help",
        "title": "问题与需要支持",
        "placeholder": "要谁配合、卡在哪",
        "required": False,
    },
]


def upgrade() -> None:
    op.add_column(
        "weekly_report_dept_config",
        sa.Column("text_sections", sa.JSON(), nullable=True),
    )

    op.create_table(
        "weekly_report_config_version",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("department_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("published_by", sa.String(length=64), nullable=True),
        sa.Column("published_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["department_id"], ["department.id"]),
        sa.ForeignKeyConstraint(["published_by"], ["employee.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "department_id", "version", name="uq_weekly_report_config_version"
        ),
    )
    op.create_index(
        "ix_weekly_report_config_version_dept",
        "weekly_report_config_version",
        ["department_id"],
    )

    _backfill_first_publish()


def _backfill_first_publish() -> None:
    conn = op.get_bind()

    configs: dict[str, dict] = {}
    for row in conn.execute(
        sa.text(
            "SELECT department_id, extra_columns, enabled, text_sections "
            "FROM weekly_report_dept_config"
        )
    ):
        mapping = row._mapping
        configs[mapping["department_id"]] = {
            "extraColumns": _as_list(mapping["extra_columns"]),
            "enabled": bool(mapping["enabled"]),
            "textSections": _as_list(mapping["text_sections"]) or None,
        }

    metrics: dict[str, list[dict]] = {}
    for row in conn.execute(
        sa.text(
            "SELECT department_id, metric_key, name, target, unit, sort_order, active "
            "FROM weekly_report_metric ORDER BY department_id, sort_order, id"
        )
    ):
        mapping = row._mapping
        metrics.setdefault(mapping["department_id"], []).append(
            {
                "metricKey": mapping["metric_key"],
                "name": mapping["name"],
                "target": mapping["target"],
                "unit": mapping["unit"],
                "sortOrder": mapping["sort_order"],
                "active": bool(mapping["active"]),
            }
        )

    now = datetime.now()
    version_table = sa.table(
        "weekly_report_config_version",
        sa.column("department_id", sa.String),
        sa.column("version", sa.Integer),
        sa.column("payload", sa.JSON),
        sa.column("published_by", sa.String),
        sa.column("published_at", sa.DateTime),
    )

    for department_id in sorted(set(configs) | set(metrics)):
        draft = configs.get(department_id, {})
        payload = {
            "extraColumns": draft.get("extraColumns", []),
            "enabled": draft.get("enabled", True),
            "textSections": draft.get("textSections") or DEFAULT_TEXT_SECTIONS,
            "metrics": metrics.get(department_id, []),
        }
        conn.execute(
            version_table.insert().values(
                department_id=department_id,
                version=1,
                payload=json.loads(json.dumps(payload)),
                published_by=None,
                published_at=now,
            )
        )


def _as_list(value: object) -> list:
    if value is None:
        return []
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return []
        return parsed if isinstance(parsed, list) else []
    return value if isinstance(value, list) else []


def downgrade() -> None:
    op.drop_index(
        "ix_weekly_report_config_version_dept",
        table_name="weekly_report_config_version",
    )
    op.drop_table("weekly_report_config_version")
    op.drop_column("weekly_report_dept_config", "text_sections")
