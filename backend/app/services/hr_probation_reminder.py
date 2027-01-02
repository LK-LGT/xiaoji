"""试用期转正到期提醒（2026-12-30）。

每日检查 ``lifecycle_stage='probation'`` 的在职员工：
- 转正到期日剩余天数命中 ``hr_lifecycle_probation_remind_days``（默认 15/7/1）→ 发一次；
- 到期日已过（剩余天数 ≤ 0）→ 发一次 ``overdue`` 不重复催；
- 收件人：有 ``VIEW_HR_LEDGER`` 权限的在职 HR + 直属上级（同一人去重，取 HR）；
- 幂等：``probation_reminder_log`` 唯一键 (employee_id, probation_end_date, milestone,
  recipient_employee_id)，已 sent / skipped_no_open_id / attempts 达上限即跳过；
- 失败记 failed 并在下轮重试，达上限后不再尝试。

发的是飞书卡片（``FeishuClient.send_card_message``），模板见
``feishu_card.build_probation_reminder_card``。手动「立即检查」接口直接调用本服务，
不受 ``hr_lifecycle_reminder_enabled`` 开关限制。
"""

from __future__ import annotations

import logging
import time
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.observability import safe_exception_text
from ..domain.models import Employee, ProbationReminderLog
from .employee_lifecycle import (
    STAGE_PROBATION,
    hr_recipients,
    parse_reminder_days,
)
from .feishu_card import build_probation_reminder_card
from .weekly_report_reminder import local_now

logger = logging.getLogger(__name__)


def hr_ledger_recipients(db: Session) -> list[Employee]:
    """有查看人事台账权限的在职启用员工（人事/管理员）。"""
    return hr_recipients(db)


def _max_attempts() -> int:
    return max(1, int(settings.hr_lifecycle_reminder_max_attempts or 3))


def _transfers_url() -> str:
    base = (settings.weekly_report_web_base_url or "").strip().rstrip("/")
    return f"{base}/system/employee-transfers" if base else ""


def collect_probation_candidates(db: Session) -> list[Employee]:
    return list(
        db.execute(
            select(Employee)
            .where(
                Employee.lifecycle_stage == STAGE_PROBATION,
                Employee.employment_status == "active",
                Employee.probation_end_date.isnot(None),
            )
            .order_by(Employee.probation_end_date.asc(), Employee.id.asc())
        ).scalars()
    )


def milestone_for(days_remaining: int, remind_days: list[int]) -> str | None:
    """命中哪个提醒节点：到期前 N 天 → ``"N"``；已到期/超期 → ``"overdue"``；否则 None。"""
    if days_remaining in set(remind_days):
        return str(days_remaining)
    if days_remaining <= 0:
        return "overdue"
    return None


def _resolve_recipients(
    db: Session, employee: Employee, hr_list: list[Employee]
) -> list[tuple[str, Employee]]:
    recipients: list[tuple[str, Employee]] = []
    seen: set[str] = set()
    for hr in hr_list:
        if hr.id in seen:
            continue
        seen.add(hr.id)
        recipients.append(("hr", hr))
    if employee.manager_id and employee.manager_id not in seen:
        manager = db.get(Employee, employee.manager_id)
        if (
            manager is not None
            and manager.employment_status == "active"
            and manager.account_status == "enabled"
        ):
            recipients.append(("manager", manager))
    return recipients


def _load_log(
    db: Session,
    *,
    employee_id: str,
    probation_end_date: date,
    milestone: str,
    recipient_id: str,
) -> ProbationReminderLog | None:
    return db.scalar(
        select(ProbationReminderLog).where(
            ProbationReminderLog.employee_id == employee_id,
            ProbationReminderLog.probation_end_date == probation_end_date,
            ProbationReminderLog.milestone == milestone,
            ProbationReminderLog.recipient_employee_id == recipient_id,
        )
    )


def _card_for(
    db: Session,
    employee: Employee,
    *,
    days_remaining: int,
    url: str,
) -> dict[str, Any]:
    manager = db.get(Employee, employee.manager_id) if employee.manager_id else None
    department = None
    if employee.department_id:
        from ..domain.models import Department

        department = db.get(Department, employee.department_id)
    return build_probation_reminder_card(
        name=employee.name,
        department_name=department.name if department else "",
        position_name=employee.position or "",
        joined_at=employee.joined_at.isoformat() if employee.joined_at else "",
        probation_months=employee.probation_months,
        probation_end_date=(
            employee.probation_end_date.isoformat() if employee.probation_end_date else ""
        ),
        days_remaining=days_remaining,
        manager_name=manager.name if manager else "",
        url=url,
    )


def run_probation_reminders(
    db: Session,
    *,
    today: date | None = None,
    now: datetime | None = None,
    client: Any = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """检查试用期到期并发送提醒。返回 summary（见设计文档 §6.2）。"""
    started = time.perf_counter()
    current = now or local_now()
    current_date = today or current.date()
    remind_days = parse_reminder_days()
    max_attempts = _max_attempts()
    url = _transfers_url()

    candidates = collect_probation_candidates(db)
    hr_list = hr_ledger_recipients(db)
    reminders: list[dict[str, Any]] = []
    sent = failed = skipped = 0

    for employee in candidates:
        if employee.probation_end_date is None:
            continue
        days_remaining = (employee.probation_end_date - current_date).days
        milestone = milestone_for(days_remaining, remind_days)
        if milestone is None:
            continue
        recipients = _resolve_recipients(db, employee, hr_list)
        entry: dict[str, Any] = {
            "employeeId": employee.id,
            "name": employee.name,
            "milestone": milestone,
            "daysRemaining": days_remaining,
            "probationEndDate": employee.probation_end_date.isoformat(),
            "recipients": [],
        }
        if dry_run:
            for kind, recipient in recipients:
                entry["recipients"].append(
                    {
                        "employeeId": recipient.id,
                        "kind": kind,
                        "openIdBound": bool((recipient.feishu_open_id or "").strip()),
                        "status": "planned",
                    }
                )
            reminders.append(entry)
            continue

        card: dict[str, Any] | None = None
        for kind, recipient in recipients:
            log = _load_log(
                db,
                employee_id=employee.id,
                probation_end_date=employee.probation_end_date,
                milestone=milestone,
                recipient_id=recipient.id,
            )
            if log is not None and (
                log.status in ("sent", "skipped_no_open_id")
                or (log.attempts or 0) >= max_attempts
            ):
                entry["recipients"].append(
                    {"employeeId": recipient.id, "kind": kind, "status": "skipped"}
                )
                skipped += 1
                continue
            open_id = (recipient.feishu_open_id or "").strip()
            if not open_id:
                if log is None:
                    log = ProbationReminderLog(
                        employee_id=employee.id,
                        probation_end_date=employee.probation_end_date,
                        milestone=milestone,
                        recipient_employee_id=recipient.id,
                        recipient_kind=kind,
                        status="skipped_no_open_id",
                        attempts=0,
                    )
                    try:
                        with db.begin_nested():
                            db.add(log)
                            db.flush()
                    except IntegrityError:
                        pass
                else:
                    log.status = "skipped_no_open_id"
                db.commit()
                entry["recipients"].append(
                    {
                        "employeeId": recipient.id,
                        "kind": kind,
                        "status": "skipped_no_open_id",
                    }
                )
                skipped += 1
                continue

            if log is None:
                log = ProbationReminderLog(
                    employee_id=employee.id,
                    probation_end_date=employee.probation_end_date,
                    milestone=milestone,
                    recipient_employee_id=recipient.id,
                    recipient_kind=kind,
                    status="pending",
                    attempts=0,
                )
                try:
                    with db.begin_nested():
                        db.add(log)
                        db.flush()
                except IntegrityError:
                    entry["recipients"].append(
                        {"employeeId": recipient.id, "kind": kind, "status": "skipped"}
                    )
                    skipped += 1
                    continue
            log.recipient_kind = kind
            log.attempts = (log.attempts or 0) + 1
            log.status = "sending"
            db.commit()
            try:
                if client is None:
                    raise RuntimeError("feishu_client_unavailable")
                if card is None:
                    card = _card_for(db, employee, days_remaining=days_remaining, url=url)
                client.send_card_message(open_id, card)
            except Exception as exc:  # noqa: BLE001 - 单人失败不阻塞其余人
                log.status = "failed"
                log.last_error = safe_exception_text(exc)[:500]
                db.commit()
                logger.warning(
                    "试用期转正提醒发送失败 employee_id=%s milestone=%s recipient=%s attempt=%s error=%s",
                    employee.id,
                    milestone,
                    recipient.id,
                    log.attempts,
                    type(exc).__name__,
                )
                entry["recipients"].append(
                    {"employeeId": recipient.id, "kind": kind, "status": "failed"}
                )
                failed += 1
                continue
            log.status = "sent"
            log.sent_at = current
            log.last_error = None
            db.commit()
            entry["recipients"].append(
                {"employeeId": recipient.id, "kind": kind, "status": "sent"}
            )
            sent += 1
        # 本次该员工所有收件人都只是「已提醒过」→ 不算本次提醒，避免重复列出
        if any(r.get("status") != "skipped" for r in entry["recipients"]):
            reminders.append(entry)

    duration_ms = int((time.perf_counter() - started) * 1000)
    logger.info(
        "hr_lifecycle_reminder run date=%s candidates=%s reminders=%s sent=%s failed=%s skipped=%s dry_run=%s duration_ms=%s",
        current_date.isoformat(),
        len(candidates),
        len(reminders),
        sent,
        failed,
        skipped,
        dry_run,
        duration_ms,
    )
    return {
        "status": "ok",
        "date": current_date.isoformat(),
        "dryRun": dry_run,
        "candidates": len(candidates),
        "reminders": reminders,
        "sent": sent,
        "failed": failed,
        "skipped": skipped,
        "durationMs": duration_ms,
    }


__all__ = [
    "collect_probation_candidates",
    "hr_ledger_recipients",
    "milestone_for",
    "run_probation_reminders",
]
