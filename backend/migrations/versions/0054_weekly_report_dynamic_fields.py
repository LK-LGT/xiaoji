"""周报模板动态字段 —— 通用字段 + 部门字段 + 字段类型（2026-12-09）。

Revision ID: 0054_weekly_report_dynamic_fields
Revises: 0053_weekly_report_publish

背景
----
用户要求（2026-12-09）：把写死的「本周完成 / 关键数据 / 下周计划 /
问题与需要支持」四段改成管理员可配置的字段模板 —— 可增删改名、拖拽排序、
设必填、选类型（长文本 / 数字 / 单选 / 多选 / 指标表格），并能区分
「通用字段（所有部门继承）」和「部门字段」。

本迁移新增：

- ``weekly_report_general_config``  —— 通用字段**草稿**（单行，id=1）；
- ``weekly_report_general_version`` —— 通用字段**发布快照**（版本递增）；
- ``weekly_report.template_snapshot`` —— 每份周报提交时的字段模板快照，
  之后管理员改模板不影响历史周报；
- 复用 ``weekly_report_dept_config.text_sections`` 存部门字段草稿（含对通用
  字段的覆盖），JSON 结构升级为 ``{key,title,placeholder,required,type,
  options,sortOrder,sheetColumn}``。

数据回填
--------
- 通用模板：以内置四段发布 v1，保证升级后主管端立刻有模板可用；
- 部门草稿 / 发布快照：老结构（无 ``type``）补齐成 ``type="text"``，
  发布快照同时补 ``fields`` 键（新代码优先读 ``fields``）；
- 存量周报：``template_snapshot`` 用本部门最新发布快照的字段回填，
  历史数据仍按原 key 显示。
"""

import json
from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision = "0054_weekly_report_dynamic_fields"
down_revision = "0053_weekly_report_publish"
branch_labels = None
depends_on = None

#: 与 ``services/weekly_report_config.DEFAULT_TEXT_SECTIONS`` 保持一致。
#: 迁移里不 import 应用代码 —— 模板就该钉死在迁移那一刻。
DEFAULT_FIELDS = [
    {
        "key": "done",
        "title": "本周完成",
        "placeholder": "写清做成了什么，一行一件",
        "required": True,
        "type": "text",
        "options": [],
        "sortOrder": 0,
        "sheetColumn": False,
    },
    {
        "key": "data",
        "title": "关键数据",
        "placeholder": "引用表格版指标口径",
        "required": False,
        "type": "text",
        "options": [],
        "sortOrder": 1,
        "sheetColumn": False,
    },
    {
        "key": "next",
        "title": "下周计划",
        "placeholder": "下周要推进的事",
        "required": True,
        "type": "text",
        "options": [],
        "sortOrder": 2,
        "sheetColumn": False,
    },
    {
        "key": "help",
        "title": "问题与需要支持",
        "placeholder": "要谁配合、卡在哪",
        "required": False,
        "type": "text",
        "options": [],
        "sortOrder": 3,
        "sheetColumn": False,
    },
]


def upgrade() -> None:
    op.create_table(
        "weekly_report_general_config",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("fields", sa.JSON(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "weekly_report_general_version",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("published_by", sa.String(length=64), nullable=True),
        sa.Column("published_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["published_by"], ["employee.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("version", name="uq_weekly_report_general_version"),
    )
    op.add_column(
        "weekly_report",
        sa.Column("template_snapshot", sa.JSON(), nullable=True),
    )

    _backfill()


def _normalize(raw: object, fallback: list[dict]) -> list[dict]:
    """老结构（只有 key/title/placeholder/required）补齐成完整字段形态。"""
    items = _as_list(raw) or fallback
    result: list[dict] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        key = str(item.get("key") or "").strip()
        if not key or key in seen:
            key = f"sec-{len(result):02d}"
        seen.add(key)
        field_type = str(item.get("type") or "text").strip()
        options = item.get("options") if isinstance(item.get("options"), list) else []
        result.append(
            {
                "key": key,
                "title": title,
                "placeholder": str(item.get("placeholder") or ""),
                "required": bool(item.get("required", False)),
                "type": field_type,
                "options": [str(o) for o in options],
                "sortOrder": len(result),
                "sheetColumn": bool(item.get("sheetColumn", False)),
            }
        )
    return result or [dict(f) for f in fallback]


def _backfill() -> None:
    conn = op.get_bind()
    now = datetime.now()

    general_config = sa.table(
        "weekly_report_general_config",
        sa.column("id", sa.Integer),
        sa.column("fields", sa.JSON),
        sa.column("updated_at", sa.DateTime),
    )
    general_version = sa.table(
        "weekly_report_general_version",
        sa.column("version", sa.Integer),
        sa.column("payload", sa.JSON),
        sa.column("published_by", sa.String),
        sa.column("published_at", sa.DateTime),
    )

    # 1) 通用模板：草稿 + 发布快照都以内置四段起步
    draft = conn.execute(
        sa.text("SELECT id FROM weekly_report_general_config WHERE id = 1")
    ).first()
    if draft is None:
        conn.execute(
            general_config.insert().values(
                id=1,
                fields=[dict(f) for f in DEFAULT_FIELDS],
                updated_at=now,
            )
        )
        conn.execute(
            general_version.insert().values(
                version=1,
                payload={"fields": [dict(f) for f in DEFAULT_FIELDS]},
                published_by=None,
                published_at=now,
            )
        )

    # 2) 部门草稿：补齐字段形态
    config_table = sa.table(
        "weekly_report_dept_config",
        sa.column("department_id", sa.String),
        sa.column("text_sections", sa.JSON),
    )
    rows = list(
        conn.execute(
            sa.text("SELECT department_id, text_sections FROM weekly_report_dept_config")
        )
    )
    for row in rows:
        mapping = row._mapping
        fields = _normalize(mapping["text_sections"], DEFAULT_FIELDS)
        conn.execute(
            config_table.update()
            .where(config_table.c.department_id == mapping["department_id"])
            .values(text_sections=fields)
        )

    # 3) 部门发布快照：补 fields 键 + 字段形态
    version_table = sa.table(
        "weekly_report_config_version",
        sa.column("id", sa.Integer),
        sa.column("payload", sa.JSON),
    )
    version_rows = list(
        conn.execute(
            sa.text(
                "SELECT id, payload FROM weekly_report_config_version "
                "ORDER BY department_id, version"
            )
        )
    )
    latest_fields: dict[str, list[dict]] = {}
    for row in version_rows:
        mapping = row._mapping
        payload = mapping["payload"]
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                payload = {}
        payload = dict(payload or {})
        fields = _normalize(
            payload.get("fields", payload.get("textSections")), DEFAULT_FIELDS
        )
        payload["fields"] = fields
        payload["textSections"] = fields
        payload.setdefault("extraColumns", [])
        payload.setdefault("metrics", [])
        conn.execute(
            version_table.update()
            .where(version_table.c.id == mapping["id"])
            .values(payload=payload)
        )

    # 每个部门的最新版本（版本号最大）⇒ 有字段就拿来当存量周报快照
    for row in conn.execute(
        sa.text(
            "SELECT department_id, payload FROM weekly_report_config_version v "
            "WHERE version = (SELECT MAX(version) FROM weekly_report_config_version "
            "WHERE department_id = v.department_id)"
        )
    ):
        mapping = row._mapping
        payload = mapping["payload"]
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                payload = {}
        latest_fields[mapping["department_id"]] = _normalize(
            (payload or {}).get("fields"), DEFAULT_FIELDS
        )

    # 4) 存量周报：模板快照
    report_table = sa.table(
        "weekly_report",
        sa.column("id", sa.Integer),
        sa.column("department_id", sa.String),
        sa.column("template_snapshot", sa.JSON),
    )
    for row in conn.execute(
        sa.text(
            "SELECT id, department_id FROM weekly_report "
            "WHERE template_snapshot IS NULL"
        )
    ):
        mapping = row._mapping
        fields = latest_fields.get(mapping["department_id"]) or DEFAULT_FIELDS
        conn.execute(
            report_table.update()
            .where(report_table.c.id == mapping["id"])
            .values(template_snapshot=fields)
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
    op.drop_column("weekly_report", "template_snapshot")
    op.drop_table("weekly_report_general_version")
    op.drop_table("weekly_report_general_config")
