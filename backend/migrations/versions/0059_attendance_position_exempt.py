"""岗位免打卡规则：主播不要求打卡（2026-12-18）。

在 0058 的部门规则基础上新增一条全局岗位免打卡规则（不绑定部门）：
岗位为「主播」的员工，无论所属部门，均免打卡并计入应出勤 / 实际出勤。
"""

from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision = "0059_attendance_position_exempt"
down_revision = "0058_attendance_department_rules"
branch_labels = None
depends_on = None

RULE_KEY = "exempt_positions"
RULE_NAME = "岗位免打卡"
RULE_CONFIG = {"positions": ["主播"]}


def upgrade() -> None:
    conn = op.get_bind()
    table = sa.table(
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
    exists = conn.execute(
        sa.text(
            "SELECT id FROM attendance_department_rule WHERE rule_key = :rule_key"
        ),
        {"rule_key": RULE_KEY},
    ).scalar_one_or_none()
    if exists is not None:
        return
    now = datetime.utcnow()
    conn.execute(
        table.insert().values(
            rule_key=RULE_KEY,
            rule_name=RULE_NAME,
            rule_type="exempt",
            config=RULE_CONFIG,
            enabled=True,
            sort_order=6,
            updated_by=None,
            created_at=now,
            updated_at=now,
        )
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "DELETE FROM attendance_department_rule WHERE rule_key = :rule_key"
        ),
        {"rule_key": RULE_KEY},
    )
