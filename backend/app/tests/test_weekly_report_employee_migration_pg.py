"""PostgreSQL 护栏：员工周报迁移 ``0055_employee_weekly_report``（2026-12-10）。

为什么单列一个文件
------------------
SQLite 用 ``batch_alter_table(recreate="always")`` 重建表；PostgreSQL 上若
同样重建，``weekly_report`` 会因 ``weekly_report_item`` /
``weekly_report_metric_value`` 的 inbound FK 而 ``DROP TABLE`` 失败，且重建会
丢 serial 序列 / 默认值。SQLite 测试发现不了这些问题，所以这里在**真实
PostgreSQL** 上跑 0054 → 0055 → 0054。

运行方式（无 ``TEST_POSTGRES_URL`` 时自动 skip）
-----------------------------------------------
测试会自己 ``CREATE DATABASE perf_mig_<随机>``、跑完 ``DROP DATABASE``，
因此账号需要 CREATEDB 权限；不会碰 URL 里的原库。

```bash
TEST_POSTGRES_URL='postgresql+psycopg://postgres:postgres@127.0.0.1:5432/postgres' \
  python -m pytest backend/app/tests/test_weekly_report_employee_migration_pg.py -q
```

手工复现（推荐 merge 前在目标 PG 上跑一次）：

```bash
createdb perf_mig_manual
export DATABASE_URL='postgresql+psycopg://postgres:postgres@127.0.0.1:5432/perf_mig_manual'
export ALEMBIC_EXPECT_TARGET='postgresql:127.0.0.1:5432/perf_mig_manual'
(cd backend && python -m alembic upgrade head && python -m alembic downgrade -1)
dropdb perf_mig_manual
```
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from contextlib import suppress
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import IntegrityError

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / "backend"

BASE_REVISION = "0054_weekly_report_dynamic_fields"
TEST_POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL", "").strip()

pytestmark = pytest.mark.skipif(
    not TEST_POSTGRES_URL,
    reason="未设置 TEST_POSTGRES_URL，跳过 PostgreSQL 迁移实测",
)

REPORT_TABLES = (
    "weekly_report",
    "weekly_report_dept_config",
    "weekly_report_config_version",
    "weekly_report_metric",
    "weekly_report_general_config",
    "weekly_report_general_version",
)


def _pg_url() -> URL:
    """把 ``postgresql://`` 规范成装得上的驱动 URL。"""
    try:
        import psycopg  # noqa: F401

        driver = "postgresql+psycopg"
    except ImportError:  # pragma: no cover - 取决于环境
        try:
            import psycopg2  # noqa: F401

            driver = "postgresql+psycopg2"
        except ImportError:
            pytest.skip("未安装 psycopg / psycopg2，无法实测 PostgreSQL")

    url = make_url(TEST_POSTGRES_URL)
    if url.get_backend_name() != "postgresql":
        pytest.skip("TEST_POSTGRES_URL 必须是 PostgreSQL 连接串")
    if not (url.host and url.port and url.database):
        pytest.skip("TEST_POSTGRES_URL 必须显式包含 host、port、database")
    return url.set(drivername=driver)


def _run_alembic(url: URL, *args: str) -> None:
    env = {
        **os.environ,
        "DATABASE_URL": url.render_as_string(hide_password=False),
        "ALEMBIC_EXPECT_TARGET": f"postgresql:{url.host}:{url.port}/{url.database}",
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


@pytest.fixture()
def pg_database() -> URL:
    """建一个临时数据库，测试结束强制断开并删除。"""
    base = _pg_url()
    name = f"perf_mig_{uuid.uuid4().hex[:10]}"
    admin = sa.create_engine(base, isolation_level="AUTOCOMMIT")
    try:
        try:
            with admin.connect() as conn:
                conn.execute(sa.text(f'CREATE DATABASE "{name}"'))
        except Exception as exc:  # noqa: BLE001 - 权限/网络问题统一 skip
            pytest.skip(f"无法创建临时数据库（需要 CREATEDB 权限）：{exc!r}")
        yield base.set(database=name)
    finally:
        with suppress(Exception):
            with admin.connect() as conn:
                conn.execute(
                    sa.text(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE datname = :name AND pid <> pg_backend_pid()"
                    ),
                    {"name": name},
                )
                conn.execute(sa.text(f'DROP DATABASE IF EXISTS "{name}"'))
        admin.dispose()


def _seed_legacy_data(url: URL) -> None:
    """按 0054 的结构造老数据，包含被 weekly_report 外键引用的子表行。"""
    engine = sa.create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO department (id, name, active, created_at) "
                    "VALUES ('D_KEFU', '客服', true, now())"
                )
            )
            conn.execute(
                sa.text(
                    "INSERT INTO employee (id, name, employment_status, created_at) "
                    "VALUES ('E1', '员工一', 'active', now())"
                )
            )
            conn.execute(
                sa.text(
                    "INSERT INTO weekly_report_dept_config "
                    "(department_id, extra_columns, enabled, text_sections, updated_at) "
                    "VALUES ('D_KEFU', CAST(:extra AS JSON), true, "
                    "CAST('[]' AS JSON), now())"
                ),
                {"extra": json.dumps(["渠道"])},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO weekly_report "
                    "(id, department_id, reporter_id, week_key, form_type, status,"
                    " text_content, created_at, updated_at) "
                    "VALUES ('r1', 'D_KEFU', 'E1', '2026-W50', 'text', 'SUBMITTED',"
                    " CAST(:text AS JSON), now(), now())"
                ),
                {"text": json.dumps({"done": "老周报正文"})},
            )
            # 子表：inbound FK 是 PG 重建表失败的直接原因，必须有数据。
            conn.execute(
                sa.text(
                    "INSERT INTO weekly_report_item (report_id, seq, title) "
                    "VALUES ('r1', 1, '老事项')"
                )
            )
            conn.execute(
                sa.text(
                    "INSERT INTO weekly_report_metric "
                    "(department_id, metric_key, name, target, unit, sort_order,"
                    " active, created_at, updated_at) "
                    "VALUES ('D_KEFU', 'mk_response', '响应', '<=80', '秒', 0,"
                    " true, now(), now())"
                )
            )
    finally:
        engine.dispose()


def _column_names(engine: sa.Engine, table: str) -> set[str]:
    return {col["name"] for col in sa.inspect(engine).get_columns(table)}


def _pk_columns(engine: sa.Engine, table: str) -> list[str]:
    return list(sa.inspect(engine).get_pk_constraint(table)["constrained_columns"])


def _unique_columns(engine: sa.Engine, table: str, name: str) -> list[str]:
    for constraint in sa.inspect(engine).get_unique_constraints(table):
        if constraint["name"] == name:
            return list(constraint["column_names"])
    raise AssertionError(f"{table} 缺唯一键 {name}")


def _index_names(engine: sa.Engine, table: str) -> set[str]:
    return {idx["name"] for idx in sa.inspect(engine).get_indexes(table)}


def test_pg_upgrade_head_and_downgrade(pg_database: URL) -> None:
    url = pg_database
    _run_alembic(url, "upgrade", BASE_REVISION)
    _seed_legacy_data(url)

    # ① 升级：不能因 inbound FK 重建 weekly_report 而失败
    _run_alembic(url, "upgrade", "head")

    engine = sa.create_engine(url)
    try:
        tables = set(sa.inspect(engine).get_table_names())
        for table in REPORT_TABLES:
            assert "report_type" in _column_names(engine, table), (
                f"{table} 缺 report_type 列"
            )

        assert _pk_columns(engine, "weekly_report_dept_config") == [
            "report_type",
            "department_id",
        ]
        assert _unique_columns(engine, "weekly_report", "uq_weekly_report_period") == [
            "report_type",
            "department_id",
            "week_key",
            "reporter_id",
        ]
        assert "ix_weekly_report_report_type" in _index_names(engine, "weekly_report")
        assert "weekly_report_reminder_config" in tables
        assert "weekly_report_reminder_log" in tables

        with engine.connect() as conn:
            # 存量数据全部回填 department，且子表数据还在（表没被重建）
            assert conn.execute(
                sa.text("SELECT COUNT(*) FROM weekly_report WHERE report_type <> 'department'")
            ).scalar_one() == 0
            assert conn.execute(
                sa.text("SELECT COUNT(*) FROM weekly_report_item")
            ).scalar_one() == 1
            # serial 序列 / 默认值没丢：不传 id 也能插入
            metric_id = conn.execute(
                sa.text(
                    "INSERT INTO weekly_report_metric "
                    "(department_id, metric_key, name, sort_order, created_at, updated_at) "
                    "VALUES ('D_KEFU', 'mk_employee', '员工指标', 0, now(), now()) "
                    "RETURNING id"
                )
            ).scalar_one()
            assert metric_id is not None

            # 通用模板同一护栏：0054 用显式 id=1 种下行，PG 的 serial 序列
            # 不会因此推进；0055 必须在 PG 上 setval，否则员工行懒插入
            # （不传 id）会撞上 id=1 主键冲突。
            general_id = conn.execute(
                sa.text(
                    "INSERT INTO weekly_report_general_config "
                    "(report_type, fields, updated_at) "
                    "VALUES ('employee', CAST('[]' AS JSON), now()) "
                    "RETURNING id"
                )
            ).scalar_one()
            assert general_id > 1
            conn.commit()
    finally:
        engine.dispose()

    # ② 新唯一键按 report_type 隔离：同部门同周同人可再存一份 employee
    engine = sa.create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO weekly_report "
                    "(id, report_type, department_id, reporter_id, week_key,"
                    " form_type, status, created_at, updated_at) "
                    "VALUES ('r2', 'employee', 'D_KEFU', 'E1', '2026-W51',"
                    " 'text', 'SUBMITTED', now(), now())"
                )
            )
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    sa.text(
                        "INSERT INTO weekly_report "
                        "(id, report_type, department_id, reporter_id, week_key,"
                        " form_type, status, created_at, updated_at) "
                        "VALUES ('r3', 'employee', 'D_KEFU', 'E1', '2026-W51',"
                        " 'text', 'DRAFT', now(), now())"
                    )
                )
    finally:
        engine.dispose()

    # ③ 降级：同样不能因 FK 重建失败，旧唯一键 / 数据 / 序列都要在
    _run_alembic(url, "downgrade", BASE_REVISION)

    engine = sa.create_engine(url)
    try:
        tables = set(sa.inspect(engine).get_table_names())
        for table in REPORT_TABLES:
            assert "report_type" not in _column_names(engine, table), (
                f"downgrade 后 {table} 仍残留 report_type"
            )
        assert "weekly_report_reminder_config" not in tables
        assert "weekly_report_reminder_log" not in tables
        assert _unique_columns(engine, "weekly_report", "uq_weekly_report_period") == [
            "department_id",
            "week_key",
            "reporter_id",
        ]

        with engine.connect() as conn:
            assert conn.execute(
                sa.text("SELECT COUNT(*) FROM weekly_report_item")
            ).scalar_one() == 1
            text_content = conn.execute(
                sa.text("SELECT text_content FROM weekly_report WHERE id = 'r1'")
            ).scalar_one()
            if isinstance(text_content, str):
                text_content = json.loads(text_content)
            assert text_content["done"] == "老周报正文"
            # 降级后 serial 仍在：还能不传 id 插入
            metric_id = conn.execute(
                sa.text(
                    "INSERT INTO weekly_report_metric "
                    "(department_id, metric_key, name, sort_order, created_at, updated_at) "
                    "VALUES ('D_KEFU', 'mk_after_downgrade', '降级后指标', 0, now(), now()) "
                    "RETURNING id"
                )
            ).scalar_one()
            assert metric_id is not None
            conn.commit()

        # 旧周期唯一键生效
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    sa.text(
                        "INSERT INTO weekly_report "
                        "(id, department_id, reporter_id, week_key, form_type,"
                        " status, created_at, updated_at) "
                        "VALUES ('r4', 'D_KEFU', 'E1', '2026-W50', 'text',"
                        " 'DRAFT', now(), now())"
                    )
                )
    finally:
        engine.dispose()
