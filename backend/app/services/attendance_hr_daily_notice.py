"""人事部每日考勤异常日报（2026-12-18）。

- 推送前一天全部人员的迟到 / 早退 / 缺卡 / 旷工给人事部与系统管理员（次日 09:00）；
- 飞书卡片 + 系统通知中心（Notification N15）双通道；
- 已在月度核对中申诉 / 处理过的异常不再提醒；
- ``(notice_type=hr_daily, period_key=日期, employee_id)`` 唯一，天然去重。
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.config import settings
from ..domain.attendance_period_models import (
    NOTICE_HR_DAILY,
    AttendanceMonthDispute,
    AttendancePeriodNoticeLog,
)
from ..domain.models import Employee
from .access_control import PermissionAction, build_access_context
from .attendance_anomaly_notice import format_shift_time
from .attendance_management import build_management_dashboard
from .feishu_card import build_attendance_hr_daily_card
from .notification_service import enqueue_new

logger = logging.getLogger(__name__)

ANOMALY_DRILLDOWN_KEYS = (
    "late_count",
    "early_leave_count",
    "missing_punch_count",
    "absent_count",
)


def _web_base_url(web_base_url: str = "") -> str:
    return (
        (web_base_url or "").strip()
        or settings.attendance_anomaly_notice_web_base_url
        or settings.weekly_report_web_base_url
        or ""
    )


def attendance_detail_url(work_date: date, web_base_url: str = "") -> str:
    base = _web_base_url(web_base_url).rstrip("/")
    if not base:
        return ""
    return (
        f"{base}/system/attendance-management"
        f"?date={work_date.isoformat()}&detail=1"
    )


def _disputed_employee_ids(db: Session, work_date: date) -> set[str]:
    rows = db.execute(
        select(AttendanceMonthDispute.employee_id).where(
            AttendanceMonthDispute.work_date == work_date
        )
    ).scalars()
    return {row for row in rows if row}


def _detail_without_status(detail: str, status: str) -> str:
    """详情去掉与主状态重复的项（如状态为迟到时详情不再重复「迟到」）。"""
    detail = (detail or "").strip()
    if not detail or detail == status:
        return ""
    parts = [
        part.strip()
        for part in detail.replace("、", ",").split(",")
        if part.strip() and part.strip() != status
    ]
    return "、".join(parts)


def collect_anomalies(
    db: Session, work_date: date
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """当日全部人员的异常清单（已申诉/处理的不再返回）。"""
    dashboard = build_management_dashboard(db, work_date)
    disputed = _disputed_employee_ids(db, work_date)
    detail_by_employee: dict[str, str] = {}
    for key in ANOMALY_DRILLDOWN_KEYS:
        for row in (dashboard.get("drilldowns") or {}).get(key, []):
            detail_by_employee.setdefault(
                row.get("employee_id") or "",
                row.get("anomaly_detail") or "",
            )

    anomalies: list[dict[str, Any]] = []
    for row in dashboard.get("abnormal_employees") or []:
        employee_id = row.get("employee_id") or ""
        if employee_id in disputed:
            continue
        times: list[str] = []
        check_in = format_shift_time(row.get("check_in_time"))
        check_out = format_shift_time(row.get("check_out_time"))
        if check_in:
            times.append(f"上班 {check_in}")
        if check_out:
            times.append(f"下班 {check_out}")
        status = row.get("status") or ""
        detail = _detail_without_status(
            detail_by_employee.get(employee_id, status), status
        )
        anomalies.append(
            {
                "employee_id": employee_id,
                "employee_name": row.get("employee_name") or "",
                "department_name": row.get("department_name") or "",
                "status": status,
                "anomaly_detail": detail or status,
                "times": " / ".join(times),
            }
        )
    anomalies.sort(
        key=lambda item: (item["department_name"], item["employee_name"])
    )
    return anomalies, dict(dashboard.get("summary") or {})


def hr_recipients(db: Session) -> list[Employee]:
    """在职、账号启用，且拥有考勤管理权限的人（人事部 / 系统管理员）。"""
    employees = list(
        db.execute(
            select(Employee)
            .where(
                Employee.employment_status == "active",
                Employee.account_status == "enabled",
            )
            .order_by(Employee.id)
        ).scalars()
    )
    recipients: list[Employee] = []
    for employee in employees:
        context = build_access_context(db, employee)
        if context.has_permission(PermissionAction.VIEW_ATTENDANCE_MANAGEMENT):
            recipients.append(employee)
    return recipients


def _notice_log(
    db: Session, work_date: date, employee_id: str
) -> AttendancePeriodNoticeLog | None:
    return db.scalar(
        select(AttendancePeriodNoticeLog).where(
            AttendancePeriodNoticeLog.notice_type == NOTICE_HR_DAILY,
            AttendancePeriodNoticeLog.period_key == work_date.isoformat(),
            AttendancePeriodNoticeLog.employee_id == employee_id,
        )
    )


def process_date(
    db: Session,
    work_date: date,
    *,
    now: datetime,
    client: Any,
    web_base_url: str = "",
) -> dict[str, Any]:
    """给所有人事部收件人发当日异常日报；重复调用不会重复发送。"""
    anomalies, summary = collect_anomalies(db, work_date)
    recipients = hr_recipients(db)
    result: dict[str, Any] = {
        "workDate": work_date.isoformat(),
        "candidateCount": len(anomalies),
        "recipientCount": len(recipients),
        "sent": 0,
        "failed": 0,
        "skipped": 0,
        "skippedNoAnomaly": 0,
        "skippedNoOpenId": 0,
        "notificationCreated": 0,
    }
    if not recipients:
        return result

    if not anomalies:
        for recipient in recipients:
            log = _notice_log(db, work_date, recipient.id)
            if log is None:
                db.add(
                    AttendancePeriodNoticeLog(
                        notice_type=NOTICE_HR_DAILY,
                        period_key=work_date.isoformat(),
                        employee_id=recipient.id,
                        period_start=work_date,
                        period_end=work_date,
                        status="skipped_no_anomaly",
                        attempts=0,
                        summary={"candidate_count": 0},
                    )
                )
            result["skippedNoAnomaly"] += 1
        db.commit()
        return result

    url = attendance_detail_url(work_date, web_base_url)
    card = build_attendance_hr_daily_card(
        work_date=work_date.isoformat(),
        anomalies=anomalies,
        summary=summary,
        url=url,
    )
    max_attempts = int(settings.attendance_hr_daily_notice_max_attempts)

    for recipient in recipients:
        label = f"{work_date.isoformat()} 考勤异常 {len(anomalies)} 人"
        notification = enqueue_new(
            db,
            employee_id=recipient.id,
            scene="N15",
            period=work_date.isoformat(),
            object_id=work_date.isoformat(),
            object_type="attendance_hr_daily",
            label=label,
            event_key=work_date.isoformat(),
        )
        if notification is not None:
            notification.route = (
                f"/system/attendance-management"
                f"?date={work_date.isoformat()}&detail=1"
            )
            result["notificationCreated"] += 1

        log = _notice_log(db, work_date, recipient.id)
        if log is not None:
            if log.status in ("sent", "skipped_no_anomaly", "skipped_no_open_id"):
                result["skipped"] += 1
                continue
            if log.status == "failed" and (log.attempts or 0) >= max_attempts:
                result["skipped"] += 1
                continue
        if not (recipient.feishu_open_id or "").strip():
            if log is None:
                db.add(
                    AttendancePeriodNoticeLog(
                        notice_type=NOTICE_HR_DAILY,
                        period_key=work_date.isoformat(),
                        employee_id=recipient.id,
                        period_start=work_date,
                        period_end=work_date,
                        status="skipped_no_open_id",
                        attempts=0,
                        summary={"candidate_count": len(anomalies)},
                    )
                )
            else:
                log.status = "skipped_no_open_id"
            result["skippedNoOpenId"] += 1
            continue
        if log is None:
            log = AttendancePeriodNoticeLog(
                notice_type=NOTICE_HR_DAILY,
                period_key=work_date.isoformat(),
                employee_id=recipient.id,
                period_start=work_date,
                period_end=work_date,
                status="pending",
                attempts=0,
            )
            db.add(log)
            db.flush()

        try:
            if client is None:
                raise RuntimeError("no client")
            sent = client.send_card_message(recipient.feishu_open_id, card)
        except Exception as exc:  # noqa: BLE001 —— 单条失败不影响其他人
            log.status = "failed"
            log.attempts = (log.attempts or 0) + 1
            log.last_error = type(exc).__name__
            result["failed"] += 1
            logger.warning(
                "考勤异常日报发送失败 work_date=%s employee_id=%s attempt=%s error=%s",
                work_date.isoformat(),
                recipient.id,
                log.attempts,
                type(exc).__name__,
            )
            continue

        message_id = ""
        if isinstance(sent, dict):
            message_id = str(sent.get("message_id") or "")
        log.status = "sent"
        log.attempts = (log.attempts or 0) + 1
        log.sent_at = now
        log.last_error = None
        log.summary = {
            "candidate_count": len(anomalies),
            "late": int(summary.get("late_count") or 0),
            "early_leave": int(summary.get("early_leave_count") or 0),
            "missing": int(summary.get("missing_punch_count") or 0),
            "absent": int(summary.get("absent_count") or 0),
            "message_id": message_id,
        }
        result["sent"] += 1

    db.commit()
    return result
