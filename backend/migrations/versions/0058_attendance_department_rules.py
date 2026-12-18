"""多部门差异化考勤规则：规则表 + 部门绑定表 + 种子（2026-12-18）。

Revision ID: 0058_attendance_department_rules
Revises: 0057_attendance_period_notice
"""

from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision = "0058_attendance_department_rules"
down_revision = "0057_attendance_period_notice"
branch_labels = None
depends_on = None

# (rule_key, rule_name, rule_type, config, sort_order, [(部门名, 上级名, leader_exempt)])
SEED_RULES: list[tuple[str, str, str, dict, int, list[tuple[str, str | None, bool]]]] = [
    (
        "flex_office_ops",
        "职能与运营弹性班",
        "flex_time",
        {
            "start": "10:00",
            "end": "19:00",
            "late_grace_until": "10:30",
            "required_minutes": 540,
            "leader_late_buffer": {"max_count": 5, "max_minutes": 30},
        },
        10,
        [
            ("财务部", None, False),
            ("人事行政部", None, False),
            ("商务部", None, True),
            ("运营部", "运营中心", False),
        ],
    ),
    (
        "buyers_fixed",
        "买手部固定班",
        "fixed_time",
        {
            "start": "11:00",
            "end": "20:00",
            "late_buffer": {"max_count": 5, "max_minutes": 30},
        },
        20,
        [("买手部", None, True)],
    ),
    (
        "short_video_fixed",
        "短视频固定班",
        "fixed_time",
        {
            "start": "10:30",
            "end": "19:30",
            "late_buffer": {"max_count": 5, "max_minutes": 30},
        },
        30,
        [("短视频", None, False)],
    ),
    (
        "customer_service_buffer",
        "客服部排班缓冲",
        "monthly_buffer",
        {"late_buffer": {"max_count": 5, "max_minutes": 30}},
        40,
        [("客服部", None, False)],
    ),
    (
        "pattern_room_buffer",
        "版房排班缓冲",
        "monthly_buffer",
        {"late_buffer": {"max_count": 5, "max_minutes": 30}},
        50,
        [("版房", None, False)],
    ),
    (
        "live_hours_only",
        "直播部只看工时",
        "hours_only",
        {},
        60,
        [("直播部", None, False)],
    ),
]


def _resolve_department_id(conn, name: str, parent_name: str | None) -> str | None:
    rows = conn.execute(
        sa.text("SELECT id, name, parent_id FROM department")
    ).fetchall()
    by_id = {row[0]: row for row in rows}
    matches: list[str] = []
    for row in rows:
        if row[1] != name:
            continue
        if parent_name is None:
            matches.append(row[0])
            continue
        # 沿 parent 链找上级名
        cursor = by_id.get(row[2])
        seen: set[str] = set()
        while cursor is not None and cursor[0] not in seen:
            seen.add(cursor[0])
            if cursor[1] == parent_name:
                matches.append(row[0])
                break
            cursor = by_id.get(cursor[2])
    return matches[0] if len(matches) == 1 else None


def upgrade() -> None:
    op.create_table(
        "attendance_department_rule",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("rule_key", sa.String(length=64), nullable=False),
        sa.Column("rule_name", sa.String(length=128), nullable=False),
        sa.Column("rule_type", sa.String(length=32), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("rule_key", name="uq_attendance_department_rule_key"),
    )
    op.create_table(
        "attendance_rule_department",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("rule_id", sa.Integer(), nullable=False),
        sa.Column("department_id", sa.String(length=64), nullable=False),
        sa.Column("leader_exempt", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["rule_id"], ["attendance_department_rule.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "department_id", name="uq_attendance_rule_department_dept"
        ),
    )
    op.create_index(
        "ix_attendance_rule_department_rule_id",
        "attendance_rule_department",
        ["rule_id"],
    )

    conn = op.get_bind()
    now = datetime.utcnow()
    rule_table = sa.table(
        "attendance_department_rule",
        sa.column("rule_key", sa.String),
        sa.column("rule_name", sa.String),
        sa.column("rule_type", sa.String),
        sa.column("config", sa.JSON),
        sa.column("enabled", sa.Boolean),
        sa.column("sort_order", sa.Integer),
        sa.column("updated_by", sa.String),
        sa.column("created_at", sa.DateTime),
        sa.column("updated_at", sa.DateTime),
    )
    binding_table = sa.table(
        "attendance_rule_department",
        sa.column("rule_id", sa.Integer),
        sa.column("department_id", sa.String),
        sa.column("leader_exempt", sa.Boolean),
        sa.column("created_at", sa.DateTime),
    )
    for rule_key, rule_name, rule_type, config, sort_order, bindings in SEED_RULES:
        conn.execute(
            rule_table.insert().values(
                rule_key=rule_key,
                rule_name=rule_name,
                rule_type=rule_type,
                config=config,
                enabled=True,
                sort_order=sort_order,
                updated_by=None,
                created_at=now,
                updated_at=now,
            )
        )
        rule_id = conn.execute(
            sa.text(
                "SELECT id FROM attendance_department_rule WHERE rule_key = :rule_key"
            ),
            {"rule_key": rule_key},
        ).scalar_one()
        for dept_name, parent_name, leader_exempt in bindings:
            dept_id = _resolve_department_id(conn, dept_name, parent_name)
            if dept_id is None:
                continue
            conn.execute(
                binding_table.insert().values(
                    rule_id=rule_id,
                    department_id=dept_id,
                    leader_exempt=bool(leader_exempt),
                    created_at=now,
                )
            )


def downgrade() -> None:
    op.drop_index(
        "ix_attendance_rule_department_rule_id",
        table_name="attendance_rule_department",
    )
    op.drop_table("attendance_rule_department")
    op.drop_table("attendance_department_rule")
