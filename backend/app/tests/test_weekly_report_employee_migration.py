"""护栏：员工周报迁移 ``0055_employee_weekly_report``（2026-12-10）。

## 迁移要解决的问题

主管周报与员工周报**共用** ``weekly_report*`` 表，用 ``report_type`` 隔离：

- 存量数据全部回填 ``department``；
- 所有唯一键/主键前面补上 ``report_type``，
  这样「同部门同周同人」的部门周报与员工周报可以各存一份；
- 新增两张提醒表（配置单行 + 发送日志唯一键去重）。

## 为什么用「先建 0054 库 → 插老数据 → 升级」的方式测

只跑空库 ``upgrade head`` 验证不了**回填**与**旧唯一键**是否正确重写 ——
空表加 NOT NULL 列永远不会暴露问题。所以这里先造老形态数据，再升级断言；
downgrade 同样要确认旧唯一键恢复、存量数据仍可读、提醒表被删干净。
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / "backend"

BASE_REVISION = "0054_weekly_report_dynamic_fields"

REPORT_TABLES = (
    "weekly_report",
    "weekly_report_dept_config",
    "weekly_report_config_version",
    "weekly_report_metric",
    "weekly_report_general_config",
    "weekly_report_general_version",
)


def _run_alembic(db_path: Path, *args: str) -> None:
    posix = db_path.resolve().as_posix()
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite:///{posix}",
        "ALEMBIC_EXPECT_TARGET": f"sqlite:{posix}",
    }
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, (
        f"alembic {' '.join(args)} 失败：\n{proc.stdout}\n{proc.stderr}"
    )


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }


def _seed_legacy_data(conn: sqlite3.Connection) -> None:
    """按 0054 的表结构插入一份「老形态」周报配置与数据。"""
    now = "2026-12-09 10:00:00"
    conn.execute(
        "INSERT INTO weekly_report_dept_config "
        "(department_id, extra_columns, text_sections, enabled, updated_at) "
        "VALUES (?, ?, ?, 1, ?)",
        ("D_KEFU", json.dumps(["渠道"]), json.dumps([]), now),
    )
    conn.execute(
        "INSERT INTO weekly_report_config_version "
        "(department_id, version, payload, published_at) VALUES (?, 1, ?, ?)",
        ("D_KEFU", json.dumps({"extraColumns": ["渠道"], "metrics": []}), now),
    )
    conn.execute(
        "INSERT INTO weekly_report_metric "
        "(department_id, metric_key, name, target, unit, sort_order, active,"
        " created_at, updated_at) "
        "VALUES (?, 'mk_response', '平均响应时长', '≤80', '秒', 0, 1, ?, ?)",
        ("D_KEFU", now, now),
    )
    conn.execute(
        "INSERT INTO weekly_report "
        "(id, department_id, reporter_id, week_key, form_type, status, text_content,"
        " created_at, updated_at) "
        "VALUES ('r1', 'D_KEFU', 'E1', '2026-W50', 'text', 'SUBMITTED', ?, ?, ?)",
        (json.dumps({"done": "老周报正文"}), now, now),
    )
    # 通用配置/版本由 0054 迁移自己种下（id=1 / version=1），这里不再重复插入；
    # 它们同样要参与 report_type 回填断言。
    conn.commit()


def _count(conn: sqlite3.Connection, table: str) -> int:
    return conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]


def test_upgrade_backfills_report_type_and_splits_unique_per_type(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "upgrade.db"
    _run_alembic(db_path, "upgrade", BASE_REVISION)

    conn = sqlite3.connect(db_path)
    try:
        _seed_legacy_data(conn)
        before = {table: _count(conn, table) for table in REPORT_TABLES}
    finally:
        conn.close()

    _run_alembic(db_path, "upgrade", "head")

    conn = sqlite3.connect(db_path)
    try:
        # ① 六张表都补上 report_type，且存量行全部回填 department、行数不变
        for table in REPORT_TABLES:
            assert "report_type" in _columns(conn, table), f"{table} 缺 report_type 列"
            assert _count(conn, table) == before[table], f"{table} 行数变了"
            types = {
                row[0]
                for row in conn.execute(f'SELECT report_type FROM "{table}"')
            }
            assert types == {"department"}, f"{table} 回填结果异常：{types}"

        # ② 同部门同周同人可以再存一份 employee 报告 —— 新唯一键生效
        now = "2026-12-09 11:00:00"
        conn.execute(
            "INSERT INTO weekly_report "
            "(id, report_type, department_id, reporter_id, week_key, form_type,"
            " status, created_at, updated_at) "
            "VALUES ('r2', 'employee', 'D_KEFU', 'E1', '2026-W50', 'text',"
            " 'SUBMITTED', ?, ?)",
            (now, now),
        )
        conn.commit()

        # ③ 重复 employee 报告被唯一键拦下
        try:
            conn.execute(
                "INSERT INTO weekly_report "
                "(id, report_type, department_id, reporter_id, week_key, form_type,"
                " status, created_at, updated_at) "
                "VALUES ('r3', 'employee', 'D_KEFU', 'E1', '2026-W50', 'text',"
                " 'DRAFT', ?, ?)",
                (now, now),
            )
        except sqlite3.IntegrityError:
            conn.rollback()
        else:  # pragma: no cover - 失败路径
            raise AssertionError("重复 employee 周报没有被唯一键拦下")

        # ④ 部门周报的周期唯一键仍然生效
        try:
            conn.execute(
                "INSERT INTO weekly_report "
                "(id, report_type, department_id, reporter_id, week_key, form_type,"
                " status, created_at, updated_at) "
                "VALUES ('r4', 'department', 'D_KEFU', 'E1', '2026-W50', 'text',"
                " 'DRAFT', ?, ?)",
                (now, now),
            )
        except sqlite3.IntegrityError:
            conn.rollback()
        else:  # pragma: no cover - 失败路径
            raise AssertionError("重复 department 周报没有被唯一键拦下")

        # ⑤ 部门配置主键改为 (report_type, department_id)
        try:
            conn.execute(
                "INSERT INTO weekly_report_dept_config "
                "(report_type, department_id, extra_columns, enabled, updated_at) "
                "VALUES ('employee', 'D_KEFU', ?, 1, ?)",
                (json.dumps([]), now),
            )
            conn.commit()
        except sqlite3.IntegrityError:  # pragma: no cover - 失败路径
            conn.rollback()
            raise AssertionError("employee 部门配置与 department 配置主键冲突了")
        try:
            conn.execute(
                "INSERT INTO weekly_report_dept_config "
                "(report_type, department_id, extra_columns, enabled, updated_at) "
                "VALUES ('employee', 'D_KEFU', ?, 1, ?)",
                (json.dumps([]), now),
            )
        except sqlite3.IntegrityError:
            conn.rollback()
        else:  # pragma: no cover - 失败路径
            raise AssertionError("重复的 employee 部门配置没有被主键拦下")

        # ⑥ 提醒表建好了
        tables = _tables(conn)
        assert "weekly_report_reminder_config" in tables
        assert "weekly_report_reminder_log" in tables
        log_columns = _columns(conn, "weekly_report_reminder_log")
        assert {
            "reminder_kind",
            "week_key",
            "employee_id",
            "target_type",
            "sent_at",
            "status",
            "error",
        } <= log_columns
    finally:
        conn.close()


def test_downgrade_restores_old_schema_and_keeps_data(tmp_path: Path) -> None:
    db_path = tmp_path / "downgrade.db"
    _run_alembic(db_path, "upgrade", BASE_REVISION)

    conn = sqlite3.connect(db_path)
    try:
        _seed_legacy_data(conn)
    finally:
        conn.close()

    _run_alembic(db_path, "upgrade", "head")

    # 先确认确实升到了 0055（否则 downgrade 断言会因为「本来就没有」而假通过）。
    conn = sqlite3.connect(db_path)
    try:
        assert "report_type" in _columns(conn, "weekly_report")
        assert "weekly_report_reminder_log" in _tables(conn)
    finally:
        conn.close()

    _run_alembic(db_path, "downgrade", BASE_REVISION)

    conn = sqlite3.connect(db_path)
    try:
        # ① 六张表的 report_type 全部移除
        for table in REPORT_TABLES:
            assert "report_type" not in _columns(conn, table), (
                f"downgrade 后 {table} 仍残留 report_type"
            )

        # ② 提醒表被删掉
        tables = _tables(conn)
        assert "weekly_report_reminder_config" not in tables
        assert "weekly_report_reminder_log" not in tables

        # ③ 旧唯一键恢复：同部门同周同人不能再插第二条
        now = "2026-12-09 11:00:00"
        try:
            conn.execute(
                "INSERT INTO weekly_report "
                "(id, department_id, reporter_id, week_key, form_type, status,"
                " created_at, updated_at) "
                "VALUES ('r2', 'D_KEFU', 'E1', '2026-W50', 'text', 'DRAFT', ?, ?)",
                (now, now),
            )
        except sqlite3.IntegrityError:
            conn.rollback()
        else:  # pragma: no cover - 失败路径
            raise AssertionError("downgrade 后旧唯一键没有恢复")

        # ④ 存量数据仍可读，正文不丢
        row = conn.execute(
            "SELECT text_content FROM weekly_report WHERE id='r1'"
        ).fetchone()
        assert row is not None
        assert json.loads(row[0])["done"] == "老周报正文"
        assert _count(conn, "weekly_report_metric") == 1
        assert _count(conn, "weekly_report_general_config") == 1
    finally:
        conn.close()
