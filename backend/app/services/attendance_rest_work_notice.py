"""排班与打卡对冲提醒（2026-12-23）。

- 前一天排班为休息 / 请假（含事假、年假等审批假期），但员工实际有打卡记录；
- 次日与人事异常日报同一时刻（默认 09:00）推送给人事 / 管理员，以及对应部门主管、直属上级；
- 飞书卡片 + 系统通知中心（Notification N16）双通道；
- ``(notice_type=rest_work, period_key=日期, employee_id=收件人)`` 唯一，天然去重；
- 只提醒不自动改排班、不自动改假期，由主管 / 人事确认后人工处理。
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.config import settings
from ..domain.attendance_period_models import (
    NOTICE_REST_WORK,
    AttendancePeriodNoticeLog,
)
from ..domain.models import Department, Employee
from .access_control import PermissionAction, build_access_context
from .attendance_anomaly_notice import format_shift_time
from .attendance_hr_daily_notice import attendance_detail_url, hr_recipients
from .attendance_management import (
    STATUS_LEAVE,
    STATUS_REST_WORK,
    build_management_dashboard,
)
from .feishu_card import build_attendance_rest_work_card
from .notification_service import enqueue_new

logger = logging.getLogger(__name__)

CONFLICT_REST_WORK = "排休出勤"
CONFLICT_LEAVE_WORK = "请假出勤"


def _has_punch(row: dict[str, Any]) -> bool:
    if row.get("check_in_time") is not None or row.get("check_out_time") is not None:
        return True
    for key in ("check_in_result", "check_out_result"):
        value = str(row.get(key) or "").strip().lower()
        if value and value not in {"none", "nocheck", "noneedcheck"}:
            return True
    return False


def _times_text(check_in: Any, check_out: Any) -> str:
    parts: list[str] = []
    start = format_shift_time(check_in)
    end = format_shift_time(check_out)
    if start:
        parts.append(f"上班 {start}")
    if end:
        parts.append(f"下班 {end}")
    return " / ".join(parts)


def collect_conflicts(db: Session, work_date: date) -> list[dict[str, Any]]:
    """收集当日排休 / 请假但实际有打卡的人员（按员工合并）。"""
    dashboard = build_management_dashboard(db, work_date)
    by_employee: dict[str, dict[str, Any]] = {}
    for row in dashboard.get("records") or []:
        status = row.get("status") or ""
        if status == STATUS_REST_WORK:
            conflict_type = CONFLICT_REST_WORK
        elif status == STATUS_LEAVE and _has_punch(row):
            conflict_type = CONFLICT_LEAVE_WORK
        else:
            continue
        employee_id = row.get("employee_id") or ""
        if not employee_id:
            continue
        item = by_employee.get(employee_id)
        if item is None:
            item = {
                "employee_id": employee_id,
                "employee_name": row.get("employee_name") or "",
                "department_id": row.get("department_id"),
                "department_name": row.get("department_name") or "",
                "conflict_type": conflict_type,
                "status": status,
                "_check_in": row.get("check_in_time"),
                "_check_out": row.get("check_out_time"),
            }
            by_employee[employee_id] = item
        else:
            if conflict_type == CONFLICT_REST_WORK:
                item["conflict_type"] = conflict_type
            if item.get("_check_in") is None and row.get("check_in_time") is not None:
                item["_check_in"] = row.get("check_in_time")
            if row.get("check_out_time") is not None:
                item["_check_out"] = row.get("check_out_time")

    conflicts: list[dict[str, Any]] = []
    for item in by_employee.values():
        check_in = item.pop("_check_in")
        check_out = item.pop("_check_out")
        item["check_in_time"] = format_shift_time(check_in) or ""
        item["check_out_time"] = format_shift_time(check_out) or ""
        item["times"] = _times_text(check_in, check_out)
        conflicts.append(item)
    conflicts.sort(key=lambda row: (row["department_name"], row["employee_name"]))
    return conflicts


def rest_work_recipients(
    db: Session, conflicts: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """收件人 = 人事 / 管理员（全部冲突） + 直属上级 / 所在部门主管（仅自己范围）。

    主管口径与飞书日报一致：只取员工直属上级 manager_id 与所在部门 leader_id，
    不沿上级部门或更上层组织继续向上查找。
    """
    if not conflicts:
        return {}
    hr_employees = {employee.id: employee for employee in hr_recipients(db)}
    recipients: dict[str, dict[str, Any]] = {
        employee_id: {
            "employee": employee,
            "conflicts": list(conflicts),
            "scope": "hr",
            "can_view": True,
        }
        for employee_id, employee in hr_employees.items()
    }

    department_ids = {
        item["department_id"] for item in conflicts if item.get("department_id")
    }
    departments = (
        {
            dept.id: dept
            for dept in db.execute(
                select(Department).where(Department.id.in_(department_ids))
            ).scalars()
        }
        if department_ids
        else {}
    )
    employee_ids = {item["employee_id"] for item in conflicts}
    involved_employees = {
        employee.id: employee
        for employee in db.execute(
            select(Employee).where(Employee.id.in_(employee_ids))
        ).scalars()
    }

    seen_by_recipient: dict[str, set[str]] = {
        recipient_id: {item["employee_id"] for item in info["conflicts"]}
        for recipient_id, info in recipients.items()
    }
    for conflict in conflicts:
        subject = involved_employees.get(conflict["employee_id"])
        if subject is None:
            continue
        dept = departments.get(subject.department_id or "")
        supervisor_ids = {
            subject.manager_id,
            dept.leader_id if dept is not None else None,
        }
        for supervisor_id in supervisor_ids:
            if not supervisor_id or supervisor_id == subject.id:
                continue
            if supervisor_id in recipients:
                if supervisor_id in hr_employees:
                    continue
            else:
                supervisor = db.get(Employee, supervisor_id)
                if supervisor is None:
                    continue
                if (
                    supervisor.employment_status != "active"
                    or supervisor.account_status != "enabled"
                ):
                    continue
                can_view = build_access_context(db, supervisor).has_permission(
                    PermissionAction.VIEW_ATTENDANCE_MANAGEMENT
                )
                recipients[supervisor_id] = {
                    "employee": supervisor,
                    "conflicts": [],
                    "scope": "supervisor",
                    "can_view": can_view,
                }
                seen_by_recipient[supervisor_id] = set()
            seen = seen_by_recipient.setdefault(supervisor_id, set())
            if conflict["employee_id"] in seen:
                continue
            seen.add(conflict["employee_id"])
            recipients[supervisor_id]["conflicts"].append(conflict)

    for info in recipients.values():
        info["conflicts"].sort(
            key=lambda row: (row["department_name"], row["employee_name"])
        )
    return recipients


def _notice_log(
    db: Session, work_date: date, employee_id: str
) -> AttendancePeriodNoticeLog | None:
    return db.scalar(
        select(AttendancePeriodNoticeLog).where(
            AttendancePeriodNoticeLog.notice_type == NOTICE_REST_WORK,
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
    """给人事/管理员与相关主管发当日对冲提醒；重复调用不会重复发送。"""
    conflicts = collect_conflicts(db, work_date)
    recipients = rest_work_recipients(db, conflicts)
    result: dict[str, Any] = {
        "workDate": work_date.isoformat(),
        "candidateCount": len(conflicts),
        "recipientCount": len(recipients),
        "sent": 0,
        "failed": 0,
        "skipped": 0,
        "skippedNoConflict": 0,
        "skippedNoOpenId": 0,
        "notificationCreated": 0,
    }
    if not conflicts:
        for recipient in hr_recipients(db):
            if _notice_log(db, work_date, recipient.id) is None:
                db.add(
                    AttendancePeriodNoticeLog(
                        notice_type=NOTICE_REST_WORK,
                        period_key=work_date.isoformat(),
                        employee_id=recipient.id,
                        period_start=work_date,
                        period_end=work_date,
                        status="skipped_no_conflict",
                        attempts=0,
                        summary={"candidate_count": 0},
                    )
                )
            result["skippedNoConflict"] += 1
        db.commit()
        return result
    if not recipients:
        return result

    date_key = work_date.isoformat()
    detail_path = f"/system/attendance-management?date={date_key}&detail=1"
    detail_url = attendance_detail_url(work_date, web_base_url)
    max_attempts = int(settings.attendance_hr_daily_notice_max_attempts)

    for info in recipients.values():
        recipient: Employee = info["employee"]
        items: list[dict[str, Any]] = info["conflicts"]
        label = f"{date_key} 排班打卡对冲 {len(items)} 人"
        route = detail_path if info.get("can_view") else ""
        notification = enqueue_new(
            db,
            employee_id=recipient.id,
            scene="N16",
            period=date_key,
            object_id=date_key,
            object_type="attendance_rest_work",
            label=label,
            event_key=date_key,
        )
        if notification is not None:
            notification.route = route
            result["notificationCreated"] += 1

        log = _notice_log(db, work_date, recipient.id)
        if log is not None:
            if log.status in (
                "sent",
                "skipped_no_conflict",
                "skipped_no_open_id",
            ):
                result["skipped"] += 1
                continue
            if log.status == "failed" and (log.attempts or 0) >= max_attempts:
                result["skipped"] += 1
                continue
        if not (recipient.feishu_open_id or "").strip():
            if log is None:
                db.add(
                    AttendancePeriodNoticeLog(
                        notice_type=NOTICE_REST_WORK,
                        period_key=date_key,
                        employee_id=recipient.id,
                        period_start=work_date,
                        period_end=work_date,
                        status="skipped_no_open_id",
                        attempts=0,
                        summary={
                            "candidate_count": len(items),
                            "scope": info.get("scope") or "",
                        },
                    )
                )
            else:
                log.status = "skipped_no_open_id"
            result["skippedNoOpenId"] += 1
            continue
        if log is None:
            log = AttendancePeriodNoticeLog(
                notice_type=NOTICE_REST_WORK,
                period_key=date_key,
                employee_id=recipient.id,
                period_start=work_date,
                period_end=work_date,
                status="pending",
                attempts=0,
            )
            db.add(log)
            db.flush()

        card = build_attendance_rest_work_card(
            work_date=date_key,
            conflicts=items,
            url=detail_url if info.get("can_view") else "",
        )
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
                "排班打卡对冲提醒发送失败 work_date=%s recipient_id=%s attempt=%s error=%s",
                date_key,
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
            "candidate_count": len(items),
            "scope": info.get("scope") or "",
            "message_id": message_id,
        }
        result["sent"] += 1

    db.commit()
    return result
