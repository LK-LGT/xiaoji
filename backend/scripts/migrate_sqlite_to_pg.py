"""把本地 SQLite 数据一次性导入 PostgreSQL。

用途
----
火山引擎生产环境用 PostgreSQL，而本地/试点数据在 ``backend/data/perf.db``。
本脚本按模型依赖顺序逐表复制，**不复制 alembic_version**，并在结束后校验行数。

前置
----
1. PostgreSQL 已建库，且已执行 ``alembic upgrade head``；
2. 目标库为空，或显式传 ``--truncate``（会先清空业务表）；
3. 在 backend 容器/虚拟环境中运行（需要 psycopg）。

用法
----
::

    python scripts/migrate_sqlite_to_pg.py \
        --sqlite /import/perf.db \
        --pg-url "postgresql+psycopg://perf:***@postgres:5432/perf" \
        --dry-run

    # 确认后真正导入
    python scripts/migrate_sqlite_to_pg.py \
        --sqlite /import/perf.db \
        --pg-url "postgresql+psycopg://perf:***@postgres:5432/perf" \
        --truncate

⚠️ 只搬数据，不改业务含义；执行前请先备份目标库。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

from sqlalchemy import JSON, Integer, create_engine, inspect, select, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.schema import Table

# 本地从仓库根运行：包路径是 backend.app；
# 容器里（WORKDIR=/app）包路径是 app。两种都要支持。
_BACKEND_ROOT = Path(__file__).resolve().parents[1]
_REPO_ROOT = Path(__file__).resolve().parents[2]
if (_REPO_ROOT / "backend" / "app").is_dir():
    sys.path.insert(0, str(_REPO_ROOT))
    from backend.app.domain.models import Base  # noqa: E402
else:
    sys.path.insert(0, str(_BACKEND_ROOT))
    import importlib

    Base = importlib.import_module("app.domain.models").Base

SKIP_TABLES = {"alembic_version"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="SQLite -> PostgreSQL 数据迁移")
    parser.add_argument("--sqlite", required=True, help="SQLite 文件路径")
    parser.add_argument(
        "--pg-url",
        default=os.getenv("DATABASE_URL", ""),
        help="PostgreSQL 连接串；默认取环境变量 DATABASE_URL",
    )
    parser.add_argument(
        "--truncate",
        action="store_true",
        help="导入前清空目标库业务表（TRUNCATE ... CASCADE）",
    )
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写入")
    parser.add_argument(
        "--skip-orphans",
        action="store_true",
        help="跳过违反外键的孤儿行（只影响复制结果，不修改源库）",
    )
    parser.add_argument("--batch-size", type=int, default=500, help="每批插入行数")
    parser.add_argument(
        "--tables",
        nargs="*",
        default=None,
        help="只迁移指定表（默认全部）",
    )
    return parser.parse_args()


def _tables(names: Iterable[str] | None) -> list[Table]:
    selected = {name for name in (names or [])}
    tables = [
        table
        for table in Base.metadata.sorted_tables
        if table.name not in SKIP_TABLES
        and (not selected or table.name in selected)
    ]
    if selected - {table.name for table in tables}:
        missing = ", ".join(sorted(selected - {table.name for table in tables}))
        raise SystemExit(f"未知表：{missing}")
    return tables


def _count(conn: Connection, table: Table) -> int:
    return int(conn.execute(select(text("count(*)")).select_from(table)).scalar_one())


def _target_has_data(pg: Engine, tables: list[Table]) -> list[tuple[str, int]]:
    rows: list[tuple[str, int]] = []
    with pg.connect() as conn:
        existing = set(inspect(conn).get_table_names())
        for table in tables:
            if table.name in existing:
                count = _count(conn, table)
                if count:
                    rows.append((table.name, count))
    return rows


def _truncate(pg: Engine, tables: list[Table]) -> None:
    names = ", ".join(f'"{table.name}"' for table in reversed(tables))
    with pg.begin() as conn:
        conn.execute(text(f"TRUNCATE TABLE {names} RESTART IDENTITY CASCADE"))


def _reset_sequences(pg: Engine, tables: list[Table]) -> None:
    """把 PostgreSQL 自增序列推到当前最大值之后。"""
    with pg.begin() as conn:
        for table in tables:
            for column in table.primary_key.columns:
                if not isinstance(column.type, Integer):
                    continue
                seq = conn.execute(
                    text("SELECT pg_get_serial_sequence(:table, :column)"),
                    {"table": table.name, "column": column.name},
                ).scalar()
                if not seq:
                    continue
                conn.execute(
                    text(
                        f'SELECT setval(:seq, '
                        f'COALESCE((SELECT MAX("{column.name}") FROM "{table.name}"), 0) + 1, '
                        f"false)"
                    ),
                    {"seq": seq},
                )


def _load_foreign_keys(
    sqlite: Engine, tables: list[Table]
) -> tuple[dict[str, list[tuple[tuple[str, ...], tuple[str, tuple[str, ...]]]]], dict]:
    """读取 SQLite 外键定义，并缓存被引用键集合。"""
    relations: dict[str, list[tuple[tuple[str, ...], tuple[str, tuple[str, ...]]]]] = {}
    cache: dict[tuple[str, tuple[str, ...]], set[tuple]] = {}

    with sqlite.connect() as conn:
        existing = set(inspect(conn).get_table_names())
        for table in tables:
            grouped: dict[int, list] = {}
            for row in conn.execute(
                text(f'PRAGMA foreign_key_list("{table.name}")')
            ).mappings():
                grouped.setdefault(int(row["id"]), []).append(row)

            specs = []
            for fk_rows in grouped.values():
                parent = str(fk_rows[0]["table"])
                parent_cols = tuple(str(row["to"]) for row in fk_rows)
                local_cols = tuple(str(row["from"]) for row in fk_rows)
                key = (parent, parent_cols)
                if key not in cache:
                    if parent not in existing:
                        cache[key] = set()
                    else:
                        selected = ", ".join(f'"{col}"' for col in parent_cols)
                        cache[key] = {
                            tuple(row)
                            for row in conn.execute(
                                text(f'SELECT DISTINCT {selected} FROM "{parent}"')
                            )
                        }
                specs.append((local_cols, key))
            relations[table.name] = specs
    return relations, cache


def _is_orphan(
    row: dict,
    specs: list[tuple[tuple[str, ...], tuple[str, tuple[str, ...]]]],
    cache: dict,
    local_refs: dict | None = None,
) -> bool:
    for local_cols, key in specs:
        values = tuple(row.get(col) for col in local_cols)
        if any(value is None for value in values):
            continue
        refs = (local_refs or {}).get(key, cache[key])
        if values not in refs:
            return True
    return False


def _filter_rows(
    table_name: str,
    rows: list[dict],
    specs: list[tuple[tuple[str, ...], tuple[str, tuple[str, ...]]]],
    cache: dict,
) -> list[dict]:
    """反复过滤，直到自引用/级联孤儿都稳定。"""
    current = rows
    while True:
        local_refs = {}
        for _local_cols, key in specs:
            if key[0] != table_name:
                continue
            parent_cols = key[1]
            local_refs[key] = {
                tuple(row.get(col) for col in parent_cols) for row in current
            }
        kept = [row for row in current if not _is_orphan(row, specs, cache, local_refs)]
        if len(kept) == len(current):
            break
        current = kept

    for key in cache:
        if key[0] == table_name:
            cols = key[1]
            cache[key] = {tuple(row.get(col) for col in cols) for row in current}
    return current


def _normalize_json_columns(table: Table, rows: list[dict]) -> None:
    """SQLite 的 JSON 列可能返回原始 JSON 文本，PostgreSQL 需要对象。"""
    json_cols = [
        column.name for column in table.columns if isinstance(column.type, JSON)
    ]
    if not json_cols:
        return
    for row in rows:
        for column in json_cols:
            value = row.get(column)
            if isinstance(value, (str, bytes)):
                try:
                    row[column] = json.loads(value)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    # 保留原值，让数据库给出明确的类型错误，而不是静默丢数据。
                    continue


def _order_self_references(
    rows: list[dict],
    table_name: str,
    specs: list[tuple[tuple[str, ...], tuple[str, tuple[str, ...]]]],
) -> list[dict]:
    """让自引用表（如 employee.manager_id）先插上级，避免逐行外键检查失败。"""
    self_specs = [(local, key) for local, key in specs if key[0] == table_name]
    if not self_specs:
        return rows

    emitted: set[tuple] = set()
    remaining = list(rows)
    ordered: list[dict] = []
    while remaining:
        progressed = False
        deferred = []
        for row in remaining:
            ready = True
            for local_cols, _key in self_specs:
                values = tuple(row.get(col) for col in local_cols)
                if any(value is None for value in values):
                    continue
                if values not in emitted:
                    ready = False
                    break
            if ready:
                ordered.append(row)
                for _local_cols, key in self_specs:
                    emitted.add(tuple(row.get(col) for col in key[1]))
                progressed = True
            else:
                deferred.append(row)
        if not progressed:
            # 真成环时保留剩余行，让数据库报错而不是静默丢数据。
            ordered.extend(deferred)
            break
        remaining = deferred
    return ordered


def _copy_table(
    sqlite: Engine,
    pg: Engine,
    table: Table,
    batch_size: int,
    *,
    dry_run: bool,
    skip_orphans: bool,
    fk_specs: list[tuple[tuple[str, ...], tuple[str, tuple[str, ...]]]],
    fk_cache: dict,
) -> tuple[int, int, int]:
    """返回 (源行数, 写入行数, 跳过行数)。"""
    with sqlite.connect() as src:
        if table.name not in inspect(src).get_table_names():
            return 0, 0, 0
        raw_rows = [dict(row) for row in src.execute(select(table)).mappings().all()]

    skipped = 0
    if skip_orphans and fk_specs:
        rows = _filter_rows(table.name, raw_rows, fk_specs, fk_cache)
        skipped = len(raw_rows) - len(rows)
    else:
        rows = raw_rows

    _normalize_json_columns(table, rows)
    rows = _order_self_references(rows, table.name, fk_specs)

    if dry_run or not rows:
        return len(raw_rows), 0, skipped

    inserted = 0
    with pg.begin() as dst:
        for start in range(0, len(rows), batch_size):
            chunk = rows[start : start + batch_size]
            dst.execute(table.insert(), chunk)
            inserted += len(chunk)
    return len(raw_rows), inserted, skipped


def main() -> int:
    args = parse_args()
    if not args.pg_url:
        raise SystemExit("缺少 --pg-url 或环境变量 DATABASE_URL")
    if not os.path.exists(args.sqlite):
        raise SystemExit(f"SQLite 文件不存在：{args.sqlite}")

    sqlite_path = Path(args.sqlite).resolve().as_posix()
    sqlite = create_engine(f"sqlite:///{sqlite_path}")
    pg = create_engine(args.pg_url, pool_pre_ping=True)
    tables = _tables(args.tables)

    # SQLite 自身的引用完整性先检查，避免把坏数据带进生产。
    with sqlite.connect() as conn:
        violations = conn.execute(text("PRAGMA foreign_key_check")).fetchall()
    if violations:
        summary = Counter(row[0] for row in violations)
        detail = ", ".join(f"{name}={count}" for name, count in summary.most_common())
        if not args.skip_orphans:
            raise SystemExit(
                f"SQLite 外键检查失败：{len(violations)} 条（{detail}）。"
                "先修复源库，或加 --skip-orphans 只跳过这些孤儿行。"
            )
        print(f"发现 {len(violations)} 条外键孤儿行，将跳过：{detail}")

    fk_relations, fk_cache = _load_foreign_keys(sqlite, tables)

    existing = _target_has_data(pg, tables)
    if existing and not args.truncate and not args.dry_run:
        detail = ", ".join(f"{name}={count}" for name, count in existing)
        raise SystemExit(
            f"目标库已有数据（{detail}）。确认要覆盖请加 --truncate，或先手动清库。"
        )

    if args.truncate and not args.dry_run:
        _truncate(pg, tables)

    print(f"开始迁移：{len(tables)} 张表，源库 {args.sqlite}")
    failed: list[tuple[str, str]] = []
    expected: dict[str, int] = {}
    for table in tables:
        try:
            source_count, inserted, skipped = _copy_table(
                sqlite,
                pg,
                table,
                args.batch_size,
                dry_run=args.dry_run,
                skip_orphans=args.skip_orphans,
                fk_specs=fk_relations.get(table.name, []),
                fk_cache=fk_cache,
            )
            expected[table.name] = source_count - skipped
            flag = "统计" if args.dry_run else "写入"
            suffix = f"，跳过孤儿 {skipped}" if skipped else ""
            print(f"  {table.name}: 源 {source_count}{suffix}，{flag} {inserted}")
        except Exception as exc:  # noqa: BLE001 - 逐表报告，不中断其它表
            failed.append((table.name, type(exc).__name__))
            detail = type(exc).__name__
            diag = getattr(getattr(exc, "orig", None), "diag", None)
            if diag is not None:
                parts = []
                if diag.sqlstate:
                    parts.append(f"sqlstate={diag.sqlstate}")
                if diag.constraint_name:
                    parts.append(f"constraint={diag.constraint_name}")
                if diag.column_name:
                    parts.append(f"column={diag.column_name}")
                if parts:
                    detail += "（" + "，".join(parts) + "）"
            print(f"  {table.name}: 失败（{detail}）", file=sys.stderr)

    if args.dry_run:
        print("dry-run 完成，未写入目标库。")
        return 0 if not failed else 1

    _reset_sequences(pg, tables)

    mismatches: list[str] = []
    with pg.connect() as dst:
        existing = set(inspect(dst).get_table_names())
        for table in tables:
            if table.name not in existing:
                continue
            target_count = _count(dst, table)
            expected_count = expected.get(table.name, 0)
            if expected_count != target_count:
                mismatches.append(
                    f"{table.name}: 应导入 {expected_count} / 实际 {target_count}"
                )

    if failed or mismatches:
        print("迁移未完全成功：", file=sys.stderr)
        for name, error in failed:
            print(f"  {name}: {error}", file=sys.stderr)
        for mismatch in mismatches:
            print(f"  {mismatch}", file=sys.stderr)
        return 1

    print("迁移完成，所有表行数一致。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
