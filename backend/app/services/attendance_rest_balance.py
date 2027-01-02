"""月度考勤审核通过后的余休结转与抵扣（2027-01-02）。

流程：
1. 员工在月度核对卡点「确认无误」→ ``attendance_month_reconcile.status = confirmed``；
2. 人事部在「考勤管理 → 月度核对」点「审核通过并结转余休」→
   对本月份已确认（confirmed/locked）的员工，用模板口径的「本月余休」天数 ×
   每日工时换算成**小时**，写入 ``attendance_rest_balance``，生效月份为次月；
3. 次月模板报告读取上月结转余额，请假（kind=leave）按小时自动抵扣：
   剩余余休(小时) = 结转小时 − 请假天数 × 每日工时。
"""

from __future__ import annotations

import calendar
import logging
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..domain.attendance_period_models import AttendanceMonthReconcile, AttendanceRestBalance
from ..domain.models import Department, Employee

logger = logging.getLogger(__name__)

#: 审核通过时允许结转的核对状态
CARRY_ELIGIBLE_STATUSES = ("confirmed", "locked")


def period_bounds(period_key: str) -> tuple[date, date]:
    year, month = (int(part) for part in period_key.split("-"))
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def next_period_key(period_key: str) -> str:
    year, month = (int(part) for part in period_key.split("-"))
    if month == 12:
        return f"{year + 1}-01"
    return f"{year}-{month + 1:02d}"


def _employee_period(db: Session, employee: Employee, period_key: str):
    from . import attendance_period_notice as apn

    start, end = period_bounds(period_key)
    no_shift = apn.is_no_shift_employee(db, employee.department_id)
    return apn.build_employee_period(db, employee, start, end, no_shift=no_shift)


def _report(db: Session, employee: Employee, period_key: str, department_name: str = ""):
    from .attendance_template_export import collect_template_report

    period = _employee_period(db, employee, period_key)
    return collect_template_report(
        db,
        period,
        employee_name=employee.name,
        department_name=department_name,
        position=employee.position or "",
    )


def get_balance(
    db: Session, employee_id: str, period_key: str
) -> AttendanceRestBalance | None:
    return db.scalar(
        select(AttendanceRestBalance).where(
            AttendanceRestBalance.employee_id == employee_id,
            AttendanceRestBalance.period_key == period_key,
        )
    )


def approve_and_carry(
    db: Session, period_key: str, *, approved_by: str, now: datetime
) -> dict[str, Any]:
    """人事部审核通过：把本月份已确认员工的余休（天→小时）结转到次月。"""
    start, end = period_bounds(period_key)
    target_key = next_period_key(period_key)
    rows = list(
        db.scalars(
            select(AttendanceMonthReconcile)
            .where(AttendanceMonthReconcile.period_key == period_key)
            .order_by(AttendanceMonthReconcile.employee_id)
        ).all()
    )
    dept_names = {
        str(dept_id): name
        for dept_id, name in db.execute(select(Department.id, Department.name)).all()
    }
    result: dict[str, Any] = {
        "period_key": period_key,
        "target_period_key": target_key,
        "approved": 0,
        "skipped_unconfirmed": 0,
        "skipped_existing": 0,
        "skipped_inactive": 0,
        "items": [],
    }
    for row in rows:
        if row.status not in CARRY_ELIGIBLE_STATUSES:
            result["skipped_unconfirmed"] += 1
            continue
        employee = db.get(Employee, row.employee_id)
        if employee is None or employee.employment_status != "active":
            result["skipped_inactive"] += 1
            continue
        existing = get_balance(db, employee.id, target_key)
        if existing is not None and existing.source_period_key == period_key:
            result["skipped_existing"] += 1
            continue
        dept_name = dept_names.get(str(employee.department_id or ""), "")
        report = _report(db, employee, period_key, dept_name)
        carry_days = float(report.remaining_rest)
        daily_hours = float(report.daily_hours or 9.0)
        carry_hours = round(carry_days * daily_hours, 2)
        if existing is not None:
            # 同月重复审核：覆盖上一次的结转
            existing.source_period_key = period_key
            existing.carry_days = carry_days
            existing.daily_hours = daily_hours
            existing.carry_hours = carry_hours
            existing.approved_by = approved_by
            existing.approved_at = now
            balance = existing
        else:
            balance = AttendanceRestBalance(
                employee_id=employee.id,
                source_period_key=period_key,
                period_key=target_key,
                carry_days=carry_days,
                daily_hours=daily_hours,
                carry_hours=carry_hours,
                approved_by=approved_by,
                approved_at=now,
            )
            db.add(balance)
        result["approved"] += 1
        result["items"].append(
            {
                "employee_id": employee.id,
                "employee_name": employee.name,
                "carry_days": carry_days,
                "daily_hours": daily_hours,
                "carry_hours": carry_hours,
            }
        )
    # 审核过的月份不再停留在 pending；已确认/已锁定保持原状态，仅记录审核时间
    db.commit()
    logger.info(
        "考勤余休结转审核 period_key=%s target_period_key=%s approved=%s "
        "skipped_unconfirmed=%s skipped_existing=%s operator_id=%s",
        period_key,
        target_key,
        result["approved"],
        result["skipped_unconfirmed"],
        result["skipped_existing"],
        approved_by,
    )
    return result


def _deduction_hours(
    db: Session, employee: Employee, period_key: str, balance: AttendanceRestBalance
) -> tuple[int, float]:
    """次月请假天数及抵扣小时（按结转时的每日工时换算）。"""
    report = _report(db, employee, period_key)
    leave_days = int(report.leave_count or 0)
    hours = round(leave_days * float(balance.daily_hours or 9.0), 2)
    return leave_days, hours


def list_balances(db: Session, period_key: str) -> list[dict[str, Any]]:
    """某生效月份的余休结转列表（HR 页面用）。"""
    rows = list(
        db.scalars(
            select(AttendanceRestBalance)
            .where(AttendanceRestBalance.period_key == period_key)
            .order_by(AttendanceRestBalance.employee_id)
        ).all()
    )
    employee_ids = [row.employee_id for row in rows]
    employees: dict[str, Employee] = {}
    if employee_ids:
        employees = {
            emp.id: emp
            for emp in db.scalars(select(Employee).where(Employee.id.in_(employee_ids))).all()
        }
    items: list[dict[str, Any]] = []
    for balance in rows:
        employee = employees.get(balance.employee_id)
        if employee is None:
            continue
        leave_days, deducted = _deduction_hours(db, employee, period_key, balance)
        remaining = round(float(balance.carry_hours) - deducted, 2)
        items.append(
            {
                "employee_id": employee.id,
                "employee_name": employee.name,
                "department_id": employee.department_id,
                "source_period_key": balance.source_period_key,
                "period_key": balance.period_key,
                "carry_days": float(balance.carry_days),
                "daily_hours": float(balance.daily_hours),
                "carry_hours": float(balance.carry_hours),
                "leave_days": leave_days,
                "deducted_hours": deducted,
                "remaining_hours": remaining,
                "approved_by": balance.approved_by or "",
                "approved_at": balance.approved_at.isoformat() if balance.approved_at else None,
            }
        )
    return items


def balance_summary_for_report(
    db: Session,
    *,
    employee_id: str,
    period_key: str,
    leave_days: int,
) -> dict[str, float] | None:
    """模板报告读取：本月生效的结转余额及请假抵扣（小时）。"""
    balance = get_balance(db, employee_id, period_key)
    if balance is None:
        return None
    daily_hours = float(balance.daily_hours or 9.0)
    deducted = round(int(leave_days) * daily_hours, 2)
    return {
        "carry_days": float(balance.carry_days),
        "daily_hours": daily_hours,
        "carry_hours": float(balance.carry_hours),
        "leave_days": float(leave_days),
        "deducted_hours": deducted,
        "remaining_hours": round(float(balance.carry_hours) - deducted, 2),
    }
