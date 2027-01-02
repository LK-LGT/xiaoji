"""上线前核对：员工全生命周期工作流（入职—试用—转正—离职）。

只读脚本：不发送消息、不写飞书表格、不改数据库。
用法（在「喜又人力」目录下执行）：

    python backend/scripts/preflight_hr_lifecycle.py
    python backend/scripts/preflight_hr_lifecycle.py --skip-feishu
    python backend/scripts/preflight_hr_lifecycle.py --dry-run-apply

退出码：存在 FAIL 项时为 1，否则为 0。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parents[1]
for _path in (str(_BACKEND_DIR.parent), str(_BACKEND_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from sqlalchemy import inspect as sa_inspect  # noqa: E402
from sqlalchemy import text  # noqa: E402

try:  # 仓库目录布局（repo/backend/...）
    from backend.app.core.config import settings  # noqa: E402
    from backend.app.core.db import get_engine, get_sessionmaker  # noqa: E402
    from backend.app.services import employee_lifecycle as lifecycle  # noqa: E402
    from backend.app.services.hr_ledger_apply import (  # noqa: E402
        OFFBOARD_COPY_FIELDS,
        OFFBOARD_TABLE_ID,
        PROBATION_TABLE_ID,
        RESIGNATION_TABLE_ID,
        ROSTER_TABLE_ID,
        apply_from_settings,
    )
    from backend.app.services.hr_ledger_sync import build_reader_from_settings  # noqa: E402
    from backend.app.services.hr_onboarding import (  # noqa: E402
        CORE_ROSTER_FIELDS,
        ROSTER_STATUS_ONBOARDING,
    )
except ImportError:  # 容器内 /app 即 backend 目录
    from app.core.config import settings  # noqa: E402
    from app.core.db import get_engine, get_sessionmaker  # noqa: E402
    from app.services import employee_lifecycle as lifecycle  # noqa: E402
    from app.services.hr_ledger_apply import (  # noqa: E402
        OFFBOARD_COPY_FIELDS,
        OFFBOARD_TABLE_ID,
        PROBATION_TABLE_ID,
        RESIGNATION_TABLE_ID,
        ROSTER_TABLE_ID,
        apply_from_settings,
    )
    from app.services.hr_ledger_sync import build_reader_from_settings  # noqa: E402
    from app.services.hr_onboarding import (  # noqa: E402
        CORE_ROSTER_FIELDS,
        ROSTER_STATUS_ONBOARDING,
    )

EXPECTED_REVISION = "0065_employee_lifecycle"

#: 多维表格中不可写的字段类型（关联/查找引用/公式/系统字段）
NON_WRITABLE_TYPES = {18, 19, 20, 21, 1001, 1002, 1003, 1004, 1005}
FIELD_TYPE_NAMES = {
    1: "多行文本",
    2: "数字",
    3: "单选",
    4: "多选",
    5: "日期",
    7: "复选框",
    11: "人员",
    13: "电话号码",
    15: "超链接",
    17: "附件",
    18: "单向关联",
    19: "查找引用",
    20: "公式",
    21: "双向关联",
    22: "地理位置",
    23: "群组",
    24: "流程",
    1001: "创建时间",
    1002: "最后更新时间",
    1003: "创建人",
    1004: "修改人",
    1005: "自动编号",
}

EMPLOYEE_REQUIRED_COLUMNS = (
    "lifecycle_stage",
    "roster_record_id",
    "onboarding_record_id",
    "probation_months",
    "probation_end_date",
    "regularized_at",
    "resigned_at",
    "handover_to_employee_id",
    "handover_to_name",
)

_counters = {"PASS": 0, "WARN": 0, "FAIL": 0, "INFO": 0}


def report(level: str, message: str) -> None:
    _counters[level] = _counters.get(level, 0) + 1
    print(f"[{level}] {message}")


def _field_type_name(code: Any) -> str:
    return f"{FIELD_TYPE_NAMES.get(code, '未知类型')}({code})"


def _fields_by_name(fields: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(f.get("field_name") or ""): f for f in fields if f.get("field_name")}


def _is_writable(field_def: dict[str, Any]) -> bool:
    return int(field_def.get("type") or 0) not in NON_WRITABLE_TYPES


def _option_names(field_def: dict[str, Any]) -> list[str]:
    raw = (field_def.get("property") or {}).get("options") or []
    if not isinstance(raw, list):
        return []
    return [str(o.get("name") or "") for o in raw if isinstance(o, dict)]


# ─────────────────────────────────────────────────────────────────
# 1. 配置
# ─────────────────────────────────────────────────────────────────


def check_config() -> None:
    print("\n== 1. 配置 ==")
    token_set = bool((settings.hr_ledger_app_token or "").strip())
    if token_set:
        report("PASS", "HR_LEDGER_APP_TOKEN 已配置")
    else:
        report("FAIL", "HR_LEDGER_APP_TOKEN 未配置：入职办理无法写飞书花名册，台账也无法同步")

    if (settings.feishu_app_id or "").strip() and (settings.feishu_app_secret or "").strip():
        report("PASS", "FEISHU_APP_ID / FEISHU_APP_SECRET 已配置")
    else:
        report("FAIL", "FEISHU_APP_ID / FEISHU_APP_SECRET 未配置")

    if settings.hr_ledger_apply_enabled:
        report("PASS", "HR_LEDGER_APPLY_ENABLED=true（审批通过后自动回写花名册/员工离职表）")
    else:
        report("WARN", "HR_LEDGER_APPLY_ENABLED=false：转正/离职审批通过后不会自动回写，只能手动调 /apply")

    if settings.hr_ledger_sync_enabled:
        report("PASS", "HR_LEDGER_SYNC_ENABLED=true（定时同步人事台账）")
    else:
        report("WARN", "HR_LEDGER_SYNC_ENABLED=false：只在手动点「同步」时刷新台账")

    if settings.hr_lifecycle_reminder_enabled:
        report(
            "PASS",
            f"HR_LIFECYCLE_REMINDER_ENABLED=true（每日 {settings.hr_lifecycle_reminder_hour:02d}:"
            f"{settings.hr_lifecycle_reminder_minute:02d} 检查试用期提醒）",
        )
    else:
        report("WARN", "HR_LIFECYCLE_REMINDER_ENABLED=false：不会自动发试用期提醒（手动接口仍可用）")

    days = lifecycle.parse_reminder_days()
    report("INFO", f"试用期提醒节点：到期前 {days} 天 + 到期后一次（overdue）")

    base_url = (settings.weekly_report_web_base_url or "").strip()
    if base_url:
        report("PASS", f"WEEKLY_REPORT_WEB_BASE_URL={base_url}（提醒卡片带跳转按钮）")
    else:
        report("WARN", "WEEKLY_REPORT_WEB_BASE_URL 为空：提醒卡片不带跳转按钮")


# ─────────────────────────────────────────────────────────────────
# 2. 数据库
# ─────────────────────────────────────────────────────────────────


def _safe_database_url() -> str:
    url = str(settings.database_url or "")
    if "://" not in url:
        return url
    scheme, rest = url.split("://", 1)
    if "@" in rest:
        rest = "***@" + rest.split("@", 1)[1]
    return f"{scheme}://{rest}"


def check_database(db: Any) -> None:
    print("\n== 2. 数据库 ==")
    report("INFO", f"DATABASE_URL={_safe_database_url()}")
    try:
        row = db.execute(text("select version_num from alembic_version")).first()
        revision = str(row[0]) if row else ""
        if revision == EXPECTED_REVISION:
            report("PASS", f"alembic 版本 = {revision}")
        else:
            report(
                "FAIL",
                f"alembic 版本 = {revision or '（空）'}，期望 {EXPECTED_REVISION}；请先执行 alembic upgrade head",
            )
    except Exception as exc:  # noqa: BLE001
        report("FAIL", f"读取 alembic_version 失败：{exc}")

    try:
        inspector = sa_inspect(get_engine())
        employee_cols = {c["name"] for c in inspector.get_columns("employee")}
        missing = [c for c in EMPLOYEE_REQUIRED_COLUMNS if c not in employee_cols]
        if missing:
            report("FAIL", f"employee 表缺少生命周期列：{missing}")
        else:
            report("PASS", f"employee 表已含 {len(EMPLOYEE_REQUIRED_COLUMNS)} 个生命周期列")

        tables = set(inspector.get_table_names())
        if "probation_reminder_log" in tables:
            report("PASS", "probation_reminder_log 表存在")
        else:
            report("FAIL", "缺少 probation_reminder_log 表")
    except Exception as exc:  # noqa: BLE001
        report("FAIL", f"检查数据库表结构失败：{exc}")

    try:
        probations = lifecycle.list_probations(db, page_size=1)
        report("INFO", f"当前试用期阶段员工数：{probations['total']}")
        logs = db.execute(text("select count(*) from probation_reminder_log")).scalar()
        report("INFO", f"试用期提醒日志条数：{logs}")
    except Exception as exc:  # noqa: BLE001
        report("WARN", f"读取生命周期数据统计失败：{exc}")


# ─────────────────────────────────────────────────────────────────
# 3. 飞书表结构
# ─────────────────────────────────────────────────────────────────


def check_roster(reader: Any, app_token: str) -> set[str]:
    print("\n== 3. 飞书「员工在职花名册」可写性 ==")
    try:
        fields = reader.list_bitable_fields(app_token, ROSTER_TABLE_ID)
    except Exception as exc:  # noqa: BLE001
        report("FAIL", f"读取花名册字段失败（检查 HR_LEDGER_APP_TOKEN 与机器人权限）：{exc}")
        return set()
    by_name = _fields_by_name(fields)
    report("INFO", f"花名册字段 {len(by_name)} 个")

    for name in CORE_ROSTER_FIELDS:
        field_def = by_name.get(name)
        if field_def is None:
            report("FAIL", f"花名册缺少字段「{name}」")
            continue
        type_code = field_def.get("type")
        if name == "人员" and type_code != 11:
            report(
                "FAIL",
                f"花名册「人员」类型为 {_field_type_name(type_code)}，应为 人员(11)："
                "入职新建行按 open_id 写人员字段会失败",
            )
            continue
        if not _is_writable(field_def):
            report(
                "FAIL",
                f"花名册字段「{name}」类型为 {_field_type_name(type_code)}，不可写；"
                "回写会失败，需要改为普通字段（文本/日期/单选/数字）",
            )
            continue
        report("PASS", f"花名册字段「{name}」存在且可写（{_field_type_name(type_code)}）")

    status_def = by_name.get("员工状态")
    if status_def is not None:
        options = _option_names(status_def)
        if options:
            required = {ROSTER_STATUS_ONBOARDING, "在职", "已离职"}
            missing = sorted(required - set(options))
            if missing:
                report("FAIL", f"花名册「员工状态」单选缺少选项：{missing}（现有：{options}）")
            else:
                report("PASS", f"花名册「员工状态」选项齐全：{options}")
        else:
            report("WARN", "花名册「员工状态」不是单选或未读到选项，无法确认选项名")

    for alt in ("试用期(月)",):
        if alt in by_name and "试用期（月）" not in by_name:
            report(
                "FAIL",
                f"花名册只有半角括号字段「{alt}」，代码写的是全角「试用期（月）」；请统一字段名",
            )
    return set(by_name)


def check_pending(reader: Any, app_token: str) -> None:
    print("\n== 4. 飞书「待入职信息」表 ==")
    try:
        fields = reader.list_bitable_fields(app_token, lifecycle.PENDING_TABLE_ID)
    except Exception as exc:  # noqa: BLE001
        report("FAIL", f"读取待入职信息字段失败：{exc}")
        return
    names = set(_fields_by_name(fields))
    report("INFO", f"待入职信息字段：{sorted(names)}")
    groups = {
        "姓名": lifecycle._NAME_KEYS,
        "岗位": lifecycle._POSITION_KEYS,
        "部门": lifecycle._DEPT_KEYS,
        "入职日期": lifecycle._HIRE_DATE_KEYS,
        "试用期（月）": lifecycle._PROBATION_KEYS,
        "手机号": lifecycle._MOBILE_KEYS,
    }
    for label, keys in groups.items():
        hit = next((k for k in keys if k in names), None)
        if hit:
            report("PASS", f"待入职信息可映射 {label} ← 「{hit}」")
        elif label in ("姓名", "手机号"):
            report("FAIL", f"待入职信息找不到{label}字段（候选：{list(keys)}）")
        else:
            report("WARN", f"待入职信息找不到{label}字段（候选：{list(keys)}），办理时需要 HR 手填")


def check_approval_tables(reader: Any, app_token: str) -> None:
    print("\n== 5. 飞书审批台账（转正申请 / 离职申请）==")
    required = {
        PROBATION_TABLE_ID: ("转正申请", ("申请状态", "申请人", "入职日期")),
        RESIGNATION_TABLE_ID: ("离职申请", ("申请状态", "申请人", "最后工作日")),
    }
    for table_id, (label, cols) in required.items():
        try:
            fields = reader.list_bitable_fields(app_token, table_id)
        except Exception as exc:  # noqa: BLE001
            report("FAIL", f"读取「{label}」字段失败：{exc}")
            continue
        by_name = _fields_by_name(fields)
        for col in cols:
            if col in by_name:
                report("PASS", f"「{label}」含字段「{col}」")
            else:
                report("FAIL", f"「{label}」缺少字段「{col}」")
    # 转正日期 / 完成时间 至少有一个
    try:
        probation_fields = _fields_by_name(
            reader.list_bitable_fields(app_token, PROBATION_TABLE_ID)
        )
        if "转正日期" in probation_fields or "完成时间" in probation_fields:
            report("PASS", "「转正申请」含「转正日期」或「完成时间」")
        else:
            report("FAIL", "「转正申请」既无「转正日期」也无「完成时间」，无法确定转正日期")
    except Exception:  # noqa: BLE001
        pass


def check_offboard(reader: Any, app_token: str, roster_fields: set[str]) -> None:
    print("\n== 6. 飞书「员工离职」表 ==")
    try:
        fields = reader.list_bitable_fields(app_token, OFFBOARD_TABLE_ID)
    except Exception as exc:  # noqa: BLE001
        report("FAIL", f"读取「员工离职」字段失败：{exc}")
        return
    by_name = _fields_by_name(fields)
    for name in ("人员", "员工状态", "离职日期"):
        field_def = by_name.get(name)
        if field_def is None:
            report("FAIL", f"「员工离职」缺少字段「{name}」")
        elif not _is_writable(field_def):
            report(
                "FAIL",
                f"「员工离职」字段「{name}」类型为 {_field_type_name(field_def.get('type'))}，不可写",
            )
        else:
            report("PASS", f"「员工离职」字段「{name}」存在且可写")

    # 花名册里有的复制字段，员工离职表也必须有，否则新建行会被飞书拒绝
    if roster_fields:
        copy_missing = sorted(
            f
            for f in OFFBOARD_COPY_FIELDS
            if f in roster_fields and f not in by_name
        )
        if copy_missing:
            report(
                "FAIL",
                "「员工离职」缺少将从花名册复制的字段（新建离职行会被拒）："
                f"{copy_missing}",
            )
        else:
            report("PASS", "「员工离职」覆盖花名册中可复制的字段")


def check_feishu(app_token: str, db: Any, dry_run_apply: bool) -> None:
    try:
        client, reader = build_reader_from_settings()
    except Exception as exc:  # noqa: BLE001
        report("FAIL", f"创建飞书客户端失败：{exc}")
        return
    try:
        roster_fields = check_roster(reader, app_token)
        check_pending(reader, app_token)
        check_approval_tables(reader, app_token)
        check_offboard(reader, app_token, roster_fields)
        if dry_run_apply:
            print("\n== 7. 回写预演（dryRun，只读）==")
            try:
                summary = apply_from_settings(db, dry_run=True)
                report(
                    "INFO",
                    "apply dryRun: "
                    f"status={summary.get('status')} processed={summary.get('processed')} "
                    f"applied={summary.get('applied')} skipped={summary.get('skipped')} "
                    f"failed={summary.get('failed')}",
                )
                for change in (summary.get("changes") or [])[:20]:
                    report("INFO", f"  change: {change}")
                for err in (summary.get("errors") or [])[:20]:
                    report("WARN", f"  error: {err}")
            except Exception as exc:  # noqa: BLE001
                report("FAIL", f"apply dryRun 失败：{exc}")
    finally:
        try:
            client.close()
        except Exception:  # noqa: BLE001
            pass


# ─────────────────────────────────────────────────────────────────


def main() -> int:
    parser = argparse.ArgumentParser(description="员工全生命周期工作流上线前核对（只读）")
    parser.add_argument("--skip-feishu", action="store_true", help="只查配置和数据库")
    parser.add_argument(
        "--dry-run-apply",
        action="store_true",
        help="额外执行一次转正/离职回写预演（dryRun，不写飞书）",
    )
    args = parser.parse_args()

    check_config()
    db = get_sessionmaker()()
    try:
        check_database(db)
        app_token = (settings.hr_ledger_app_token or "").strip()
        if args.skip_feishu:
            print("\n== 飞书检查：已跳过（--skip-feishu）==")
        elif not app_token:
            print("\n== 飞书检查：跳过（未配置 HR_LEDGER_APP_TOKEN）==")
        else:
            check_feishu(app_token, db, args.dry_run_apply)
    finally:
        db.close()

    print(
        "\n汇总："
        f"PASS={_counters['PASS']} WARN={_counters['WARN']} "
        f"FAIL={_counters['FAIL']} INFO={_counters['INFO']}"
    )
    return 1 if _counters["FAIL"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
