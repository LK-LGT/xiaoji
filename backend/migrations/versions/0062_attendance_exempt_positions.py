"""岗位免打卡规则：主播、买手主管、商务主管都免打卡（2026-12-22）。

在 0059 的全局岗位免打卡规则基础上，确保 rule_key='exempt_positions' 的
config.positions 包含「主播」「买手主管」「商务主管」：
- 保留已有岗位（含人工自定义岗位），只补缺失项，重复执行幂等；
- 若规则缺失则按默认配置补建；
- 买手主管、商务主管、主播无论所属部门，均免打卡并计入应出勤 / 实际出勤。
"""

from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision = "0062_attendance_exempt_positions"
down_revision = "0061_hr_ledger"
branch_labels = None
depends_on = None

RULE_KEY = "exempt_positions"
RULE_NAME = "岗位免打卡"
RULE_CONFIG = {"positions": ["主播", "买手主管", "商务主管"]}
# 主播由 0059 负责写入，降级时保留；仅移除 0062 新增的岗位。
DOWNGRADE_REMOVE = ("买手主管", "商务主管")


def _rule_table() -> sa.TableClause:
    return sa.table(
        "attendance_department_rule",
        sa.column("id", sa.Integer),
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


def _load_rule(conn) -> tuple[int, list[str]] | None:
    table = _rule_table()
    row = conn.execute(
        sa.select(table.c.id, table.c.config).where(table.c.rule_key == RULE_KEY)
    ).mappings().first()
    if row is None:
        return None
    raw_positions = (row["config"] or {}).get("positions")
    positions = [
        str(item).strip()
        for item in (raw_positions if isinstance(raw_positions, list) else [])
        if str(item).strip()
    ]
    return row["id"], positions


def upgrade() -> None:
    conn = op.get_bind()
    now = datetime.utcnow()
    table = _rule_table()
    loaded = _load_rule(conn)
    if loaded is None:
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
        return
    rule_id, positions = loaded
    merged = list(dict.fromkeys([*positions, *RULE_CONFIG["positions"]]))
    if merged == positions:
        return
    conn.execute(
        table.update()
        .where(table.c.id == rule_id)
        .values(config={"positions": merged}, updated_at=now)
    )


def downgrade() -> None:
    conn = op.get_bind()
    loaded = _load_rule(conn)
    if loaded is None:
        return
    rule_id, positions = loaded
    remaining = [item for item in positions if item not in DOWNGRADE_REMOVE]
    if remaining == positions:
        return
    table = _rule_table()
    conn.execute(
        table.update()
        .where(table.c.id == rule_id)
        .values(config={"positions": remaining}, updated_at=datetime.utcnow())
    )
