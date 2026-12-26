"""仓储弹性班月度工时预警（2026-12-24）。

仓储部 shift_flex 员工当月累计早退（工时不足）超过 25 分钟时，
给员工本人发一次飞书私聊提醒（每人每月一次）。
累计达到 30 分钟才计入正式早退统计，25 分钟只是预警线。
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.observability import safe_exception_text
from ..domain.attendance_notice_models import AttendanceEarlyWarningLog
from ..domain.models import Employee
from .attendance_judgment import RULE_SHIFT_FLEX
from .attendance_rule_config import (
    load_month_judgments,
    load_rule_book,
    resolve_employee_rule,
)
from .feishu_card import build_attendance_early_warning_card

logger = logging.getLogger(__name__)

EARLY_WARNING_THRESHOLD_MINUTES = 25
EARLY_COUNTED_THRESHOLD_MINUTES = 30
_MAX_ATTEMPTS = 3


def month_key(work_date: date) -> str:
    return f"{work_date.year:04d}-{work_date.month:02d}"


def collect_early_warnings(
    db: Session, work_date: date
) -> list[tuple[Employee, int]]:
    """返回当月累计早退分钟 > 25 的仓储 shift_flex 在职员工。"""
    book = load_rule_book(db)
    employees = list(
        db.execute(
            select(Employee).where(Employee.employment_status == "active")
        ).scalars()
    )
    flex_employees: list[Employee] = []
    for employee in employees:
        rule = resolve_employee_rule(employee, employee.department_id, book)
        if not rule.is_legacy and rule.rule_type == RULE_SHIFT_FLEX:
            flex_employees.append(employee)
    if not flex_employees:
        return []

    engine_days = load_month_judgments(
        db,
        flex_employees,
        book,
        work_date.year,
        work_date.month,
        today=date.today(),
    )
    results: list[tuple[Employee, int]] = []
    for employee in flex_employees:
        days = engine_days.get(employee.id)
        if not days:
            continue
        total = 0
        for day, judgment in days.items():
            if day > work_date:
                continue
            total += int(judgment.early_minutes or 0) + int(
                judgment.early_waived_minutes or 0
            )
        if total > EARLY_WARNING_THRESHOLD_MINUTES:
            results.append((employee, total))
    results.sort(key=lambda item: item[0].id)
    return results


def _warning_web_url() -> str:
    base = (
        settings.attendance_anomaly_notice_web_base_url
        or settings.weekly_report_web_base_url
        or ""
    ).strip().rstrip("/")
    return f"{base}/employee/dashboard" if base else ""


def process_early_warnings(
    db: Session,
    work_date: date,
    *,
    now: datetime,
    client: Any,
) -> dict[str, int]:
    """处理某天的月度工时预警；同员工同月份只发送一次。"""
    key = month_key(work_date)
    candidates = collect_early_warnings(db, work_date)
    summary = {"candidates": len(candidates), "sent": 0, "failed": 0, "skipped": 0}
    web_url = _warning_web_url()
    for employee, total in candidates:
        log = db.scalar(
            select(AttendanceEarlyWarningLog).where(
                AttendanceEarlyWarningLog.employee_id == employee.id,
                AttendanceEarlyWarningLog.month_key == key,
            )
        )
        if log is not None:
            if log.status in ("sent", "skipped_no_open_id") or log.attempts >= _MAX_ATTEMPTS:
                summary["skipped"] += 1
                continue
        else:
            log = AttendanceEarlyWarningLog(
                employee_id=employee.id,
                month_key=key,
                total_minutes=total,
                status="pending",
                attempts=0,
            )
            try:
                with db.begin_nested():
                    db.add(log)
                    db.flush()
            except IntegrityError:
                summary["skipped"] += 1
                continue

        open_id = (employee.feishu_open_id or "").strip()
        if not open_id:
            log.status = "skipped_no_open_id"
            db.commit()
            summary["skipped"] += 1
            continue

        log.attempts += 1
        log.total_minutes = total
        log.status = "sending"
        db.commit()
        try:
            client.send_card_message(
                open_id,
                build_attendance_early_warning_card(
                    month_label=f"{work_date.year}年{work_date.month}月",
                    total_minutes=total,
                    threshold_minutes=EARLY_WARNING_THRESHOLD_MINUTES,
                    counted_minutes=EARLY_COUNTED_THRESHOLD_MINUTES,
                    url=web_url,
                ),
            )
        except Exception as exc:  # noqa: BLE001 - 单人失败不阻塞其余人
            logger.warning(
                "考勤工时预警发送失败 employee_id=%s month=%s attempt=%s error=%s",
                employee.id,
                key,
                log.attempts,
                type(exc).__name__,
            )
            log.status = "failed"
            log.last_error = safe_exception_text(exc)[:1000]
            db.commit()
            summary["failed"] += 1
            continue
        log.status = "sent"
        log.sent_at = now
        log.last_error = None
        db.commit()
        summary["sent"] += 1
    return summary
