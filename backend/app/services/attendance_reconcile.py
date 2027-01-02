"""月度考勤核对：确认、异议、催办、锁定（2026-12-14）。

状态机（``attendance_month_reconcile.status``）::

    pending   --确认--> confirmed        （之后不再催、不再锁）
    pending   --异议--> disputed         （异议只留痕，仍算未确认）
    disputed  --确认--> confirmed
    pending/disputed --截止日催办--> reminded（只催一次）
    pending/disputed/reminded --截止+3天--> locked

⚠️ 异议**不改** ``attendance_record``、**不进算分** —— 考勤只产出
reference_only 证据，改不改是 HR 在飞书那边的事。
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.config import settings
from ..domain.attendance_period_models import (
    NOTICE_REMIND,
    AttendanceMonthDispute,
    AttendanceMonthReconcile,
)
from ..domain.models import Employee
from .attendance_anomaly_notice import to_utc_naive
from .attendance_period_notice import (
    build_employee_period,
    no_shift_department_ids,
)
from .feishu_card import build_attendance_reconcile_remind_card

logger = logging.getLogger(__name__)

#: 未确认状态集合：催办、锁定都只处理这些
UNCONFIRMED_STATUSES = ("pending", "disputed")
LOCKABLE_STATUSES = ("pending", "disputed", "reminded")


def _row(db: Session, employee_id: str, period_key_value: str) -> AttendanceMonthReconcile | None:
    return db.scalar(
        select(AttendanceMonthReconcile).where(
            AttendanceMonthReconcile.employee_id == employee_id,
            AttendanceMonthReconcile.period_key == period_key_value,
        )
    )


def get_or_create_reconcile(
    db: Session,
    employee_id: str,
    period_key_value: str,
    *,
    start: date | None = None,
    end: date | None = None,
) -> AttendanceMonthReconcile:
    row = _row(db, employee_id, period_key_value)
    if row is None:
        row = AttendanceMonthReconcile(
            employee_id=employee_id,
            period_key=period_key_value,
            period_start=start,
            period_end=end,
            status="pending",
        )
        db.add(row)
        db.commit()
    return row


def confirm(
    db: Session, *, employee_id: str, period_key_value: str, now: datetime
) -> str:
    """员工点「确认无误」：``confirmed`` / ``already`` / ``locked`` / ``not_found``。"""
    row = _row(db, employee_id, period_key_value)
    if row is None:
        return "not_found"
    if row.status == "locked":
        return "locked"
    if row.status == "confirmed":
        return "already"
    row.status = "confirmed"
    row.confirmed_at = to_utc_naive(now)
    db.commit()
    logger.info(
        "考勤核对已确认 employee_id=%s period_key=%s",
        employee_id,
        period_key_value,
    )
    return "confirmed"


def open_dispute(
    db: Session,
    *,
    employee_id: str,
    period_key_value: str,
    work_date: date,
    reason: str,
    note: str = "",
    source: str = "card",
) -> AttendanceMonthDispute:
    """写一条异议；核对状态转 ``disputed``（已确认/已锁定的不回退）。"""
    dispute = AttendanceMonthDispute(
        employee_id=employee_id,
        period_key=period_key_value,
        work_date=work_date,
        reason=reason,
        note=note or None,
        source=source,
        status="pending",
    )
    db.add(dispute)
    row = _row(db, employee_id, period_key_value)
    if row is None:
        row = AttendanceMonthReconcile(
            employee_id=employee_id, period_key=period_key_value, status="disputed"
        )
        db.add(row)
    elif row.status not in ("confirmed", "locked"):
        row.status = "disputed"
    if row is not None:
        row.dispute_count = int(row.dispute_count or 0) + 1
    db.commit()
    logger.info(
        "考勤异议已记录 employee_id=%s period_key=%s work_date=%s source=%s reason=%s",
        employee_id,
        period_key_value,
        work_date,
        source,
        reason,
    )
    return dispute


def due_reminders(db: Session, period_key_value: str) -> list[AttendanceMonthReconcile]:
    return list(
        db.execute(
            select(AttendanceMonthReconcile)
            .where(
                AttendanceMonthReconcile.period_key == period_key_value,
                AttendanceMonthReconcile.status.in_(UNCONFIRMED_STATUSES),
                AttendanceMonthReconcile.remind_sent_at.is_(None),
            )
            .order_by(AttendanceMonthReconcile.employee_id)
        ).scalars()
    )


def mark_reminded(rows: list[AttendanceMonthReconcile], now: datetime) -> None:
    stamp = to_utc_naive(now)
    for row in rows:
        row.status = "reminded"
        row.remind_sent_at = stamp


def deadline_for(period_key_value: str) -> date:
    """核对截止日：周期月份的下个月 ``deadline_day`` 号。"""
    year, month = (int(part) for part in period_key_value.split("-")[:2])
    first_next = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    day = int(settings.attendance_reconcile_deadline_day)
    return first_next + timedelta(days=day - 1)


def due_locks(
    db: Session, period_key_value: str, *, now: datetime
) -> list[AttendanceMonthReconcile]:
    """截止 + ``lock_after_days`` 天后仍未确认的（含已催过的）。"""
    deadline = deadline_for(period_key_value)
    lock_date = deadline + timedelta(days=int(settings.attendance_reconcile_lock_after_days))
    if now.date() < lock_date:
        return []
    return list(
        db.execute(
            select(AttendanceMonthReconcile)
            .where(
                AttendanceMonthReconcile.period_key == period_key_value,
                AttendanceMonthReconcile.status.in_(LOCKABLE_STATUSES),
            )
            .order_by(AttendanceMonthReconcile.employee_id)
        ).scalars()
    )


def mark_locked(rows: list[AttendanceMonthReconcile], now: datetime) -> None:
    stamp = to_utc_naive(now)
    for row in rows:
        row.status = "locked"
        row.locked_at = stamp


def _period_bounds(period_key_value: str) -> tuple[date, date]:
    year, month = (int(part) for part in period_key_value.split("-")[:2])
    start = date(year, month, 1)
    next_first = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return start, next_first - timedelta(days=1)


def _period_label(period_key_value: str) -> str:
    return f"{int(period_key_value.split('-')[1])} 月"


def _remind_card(db: Session, row: AttendanceMonthReconcile, *, employee: Employee) -> dict[str, Any]:
    start, end = (
        (row.period_start, row.period_end)
        if row.period_start and row.period_end
        else _period_bounds(row.period_key)
    )
    no_shift = str(employee.department_id or "") in no_shift_department_ids(db)
    period = build_employee_period(db, employee, start, end, no_shift=no_shift)
    return build_attendance_reconcile_remind_card(
        employee_name=employee.name,
        period_label=_period_label(row.period_key),
        absent_days=period.absent_days,
        counts=period.counts,
        employee_id=employee.id,
        period_key=row.period_key,
    )


def run_reconcile_stage(
    db: Session,
    notice_type: str,
    period_key_value: str,
    *,
    now: datetime,
    client: Any,
) -> dict[str, Any]:
    """调度器的「催办 / 锁定」两段；只处理仍未确认的人。"""
    result: dict[str, Any] = {
        "notice_type": notice_type,
        "period_key": period_key_value,
        "sent": 0,
        "failed": 0,
        "skipped": 0,
    }
    if notice_type == "lock":
        rows = due_locks(db, period_key_value, now=now)
        mark_locked(rows, now)
        db.commit()
        result["locked"] = len(rows)
        if rows:
            logger.info(
                "考勤核对到期锁定 period_key=%s count=%s",
                period_key_value,
                len(rows),
            )
        return result

    if notice_type != NOTICE_REMIND:
        return result

    rows = due_reminders(db, period_key_value)
    sent_rows: list[AttendanceMonthReconcile] = []
    for row in rows:
        employee = db.get(Employee, row.employee_id)
        # 2026-12-30：离职 / 已停用账号的人不再催办（花名册对账会及时把离职者置为 exited+disabled）
        if (
            employee is None
            or employee.employment_status != "active"
            or employee.account_status == "disabled"
            or not employee.feishu_open_id
        ):
            result["skipped"] += 1
            continue
        try:
            client.send_card_message(employee.feishu_open_id, _remind_card(db, row, employee=employee))
        except Exception as exc:  # noqa: BLE001 - 单人失败不拖垮整批
            result["failed"] += 1
            logger.warning(
                "考勤核对催办发送失败 period_key=%s employee_id=%s error=%s",
                period_key_value,
                row.employee_id,
                type(exc).__name__,
            )
            continue
        result["sent"] += 1
        sent_rows.append(row)
    mark_reminded(sent_rows, now)
    db.commit()
    return result


def list_reconciles(db: Session, period_key_value: str) -> list[dict[str, Any]]:
    """HR 页面用：按周期列出核对状态（含姓名与部门）。"""
    rows = db.execute(
        select(AttendanceMonthReconcile, Employee)
        .join(Employee, Employee.id == AttendanceMonthReconcile.employee_id)
        .where(AttendanceMonthReconcile.period_key == period_key_value)
        .order_by(Employee.name)
    ).all()
    return [
        {
            "employee_id": reconcile.employee_id,
            "employee_name": employee.name,
            "department_id": employee.department_id,
            "status": reconcile.status,
            "confirmed_at": reconcile.confirmed_at.isoformat()
            if reconcile.confirmed_at
            else None,
            "remind_sent_at": reconcile.remind_sent_at.isoformat()
            if reconcile.remind_sent_at
            else None,
            "locked_at": reconcile.locked_at.isoformat() if reconcile.locked_at else None,
            "dispute_count": int(reconcile.dispute_count or 0),
        }
        for reconcile, employee in rows
    ]


def summarize(db: Session, period_key_value: str) -> dict[str, int]:
    counts = {"pending": 0, "confirmed": 0, "disputed": 0, "reminded": 0, "locked": 0}
    for item in list_reconciles(db, period_key_value):
        status = str(item["status"])
        counts[status] = counts.get(status, 0) + 1
    return counts
