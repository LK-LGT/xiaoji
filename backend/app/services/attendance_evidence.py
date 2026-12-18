"""【多部门差异化考勤规则】考勤异常证据的生效视图（设计 2026-12-18）。

考勤异常证据（reference_only）对外展示时统一经本模块：
- 配置了规则的员工：按「当前规则」现算自然月每日生效异常并聚合（不读同步写入的旧行）；
- 未配置规则的员工：保持原有口径（读 Evidence 表旧行）；
- 手工补录证据（source_ref 带 ``|manual``）一律合并，按类型与现算计数取较大值。
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..domain.enums import EvidenceSource, EvidenceUsage, Visibility
from ..domain.models import AttendanceRecord, Employee, Evidence
from . import attendance_judgment as judgment
from . import evidence_service
from .attendance_rule_config import (
    load_month_judgments,
    load_rule_book,
    resolve_employee_rule,
)
from .period import to_dashed_period

MANUAL_SUFFIX = "|manual"


def is_manual_attendance_evidence(row: Evidence) -> bool:
    return bool(row.source_ref and row.source_ref.endswith(MANUAL_SUFFIX))


def parse_dashed_period(period: str | None) -> tuple[int, int] | None:
    dashed = to_dashed_period(period or "")
    if not dashed:
        return None
    try:
        year_str, month_str = dashed.split("-", 1)
        year, month = int(year_str), int(month_str)
    except (TypeError, ValueError):
        return None
    if not (1 <= month <= 12):
        return None
    return year, month


def _attendance_rows(
    db: Session, employee_id: str, period: str
) -> list[Evidence]:
    dashed = to_dashed_period(period)
    target = dashed or period
    rows = list(
        db.execute(
            select(Evidence).where(
                Evidence.employee_id == employee_id,
                Evidence.source == EvidenceSource.ATTENDANCE.value,
                Evidence.usage == EvidenceUsage.REFERENCE_ONLY.value,
                Evidence.visibility != Visibility.PRIVATE_DRAFT.value,
            )
        ).scalars()
    )
    return [
        row
        for row in rows
        if row.source_ref
        and len(row.source_ref.split("|")) >= 4
        and row.source_ref.split("|")[1] == target
    ]


def _manual_evidence_map(rows: list[Evidence]) -> dict[str, Evidence]:
    """按异常类型取手工补录证据（同类型取较新一条）。"""
    result: dict[str, Evidence] = {}
    for row in rows:
        if not is_manual_attendance_evidence(row):
            continue
        atype = row.anomaly_type or (row.source_ref or "").split("|")[3]
        if not atype:
            continue
        current = result.get(atype)
        if current is None or (row.id or "") > (current.id or ""):
            result[atype] = row
    return result


def compute_effective_counts(
    db: Session, employee: Employee, department_id: str | None, year: int, month: int
) -> dict[str, int] | None:
    """返回配置规则员工的生效异常天数统计；未配置规则返回 None（legacy）。"""
    book = load_rule_book(db)
    rule = resolve_employee_rule(employee, department_id, book)
    if rule.is_legacy:
        return None
    judgments = load_month_judgments(
        db,
        [employee],
        book,
        year,
        month,
        today=date.today(),
        department_by_employee={employee.id: department_id},
    )
    if employee.id not in judgments:
        # 当月无排班数据：回退旧口径（按 Evidence 表现有证据 / 原始打卡行）。
        return None
    return judgment.effective_types_from_days(judgments[employee.id].values())


def _engine_as_of(
    db: Session, employee_id: str, year: int, month: int
) -> str | None:
    start, end = judgment.month_bounds_of(date(year, month, 1))
    rows = list(
        db.execute(
            select(AttendanceRecord.as_of).where(
                AttendanceRecord.employee_id == employee_id,
                AttendanceRecord.work_date >= start,
                AttendanceRecord.work_date <= end,
                AttendanceRecord.as_of.is_not(None),
            )
        ).scalars()
    )
    if not rows:
        return None
    latest = max(rows)
    return latest.isoformat() if latest else None


def effective_attendance_view(
    db: Session, employee_id: str, period: str
) -> list[dict[str, Any]]:
    """主管评分页 / 异常弹窗 / 智能体工具共用的考勤异常视图。"""
    rows = _attendance_rows(db, employee_id, period)
    employee = db.get(Employee, employee_id)
    parsed = parse_dashed_period(period)
    if employee is None or parsed is None:
        return evidence_service.build_attendance_view(rows)
    year, month = parsed
    counts = compute_effective_counts(
        db, employee, employee.department_id, year, month
    )
    if counts is None:
        # 未配置规则的部门：保持原始口径
        return evidence_service.build_attendance_view(rows)

    manual = _manual_evidence_map(rows)
    as_of = _engine_as_of(db, employee_id, year, month)
    shown_types = set(counts) | set(manual)
    out: list[dict[str, Any]] = []
    # 固定六类顺序，便于前端稳定展示
    type_order = (
        "late",
        "early_leave",
        "missing_punch",
        "outside",
        "leave",
        "overtime",
    )
    for atype in type_order:
        if atype not in shown_types:
            continue
        engine_count = int(counts.get(atype, 0))
        manual_row = manual.get(atype)
        manual_count = int(manual_row.anomaly_count or 0) if manual_row else 0
        count = max(engine_count, manual_count)
        use_manual = manual_row is not None and manual_count >= engine_count
        if atype == "leave":
            approved: bool | None = True
        else:
            approved = None
        if use_manual:
            summary, note = evidence_service.annotate_attendance_summary(
                atype,
                count,
                approved=approved,
                manual=True,
            )
            as_of_value = manual_row.as_of.isoformat() if manual_row.as_of else None
            evidence_id = manual_row.id
        else:
            summary, note = evidence_service.annotate_attendance_summary(
                atype,
                count,
                approved=approved,
            )
            as_of_value = as_of
            evidence_id = None
        if note:
            summary = f"{summary}（{note}）"
        out.append(
            {
                "evidence_id": evidence_id,
                "type": atype,
                "count": count,
                "summary": summary,
                "approved": approved,
                "as_of": as_of_value,
                "disclaimer": evidence_service.ATTENDANCE_DISCLAIMER,
            }
        )
    return out


def effective_types_by_day(
    db: Session, employee: Employee, start_date: date, end_date: date
) -> dict[date, tuple[str, ...]] | None:
    """配置员工在日期区间内每天的生效异常类型；legacy 返回 None。"""
    book = load_rule_book(db)
    rule = resolve_employee_rule(employee, employee.department_id, book)
    if rule.is_legacy:
        return None
    result: dict[date, tuple[str, ...]] = {}
    cursor = date(start_date.year, start_date.month, 1)
    while cursor <= end_date:
        judgments = load_month_judgments(
            db, [employee], book, cursor.year, cursor.month, today=date.today()
        )
        if employee.id not in judgments:
            # 区间内任一月缺排班数据：整段回退旧口径（调用方使用原始 anomaly_types）。
            return None
        for day, day_judgment in judgments[employee.id].items():
            if day < start_date or day > end_date:
                continue
            result[day] = tuple(day_judgment.anomaly_types)
        if cursor.month == 12:
            cursor = date(cursor.year + 1, 1, 1)
        else:
            cursor = date(cursor.year, cursor.month + 1, 1)
    return result


def effective_anomalies_for_period(
    db: Session, employee_id: str, period: str
) -> list[dict[str, Any]] | None:
    """供同步写证据用：返回配置员工的 {type: count} ；legacy 返回 None。"""
    employee = db.get(Employee, employee_id)
    parsed = parse_dashed_period(period)
    if employee is None or parsed is None:
        return None
    counts = compute_effective_counts(
        db, employee, employee.department_id, parsed[0], parsed[1]
    )
    return counts
