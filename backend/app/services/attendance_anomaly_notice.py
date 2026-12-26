"""考勤异常次日提醒：候选收集与发送编排（2026-12-11）。"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.observability import safe_exception_text
from ..domain.attendance_notice_models import (
    AttendanceAnomalyNoticeLog,
    AttendanceAnomalyNoticeRun,
)
from ..domain.enums import AttendanceAnomalyType
from ..domain.models import AttendanceRecord, Employee
from .attendance_sync import AttendanceSyncService
from .feishu_card import build_attendance_anomaly_notice_card

LOCAL_TZ = timezone(timedelta(hours=8))
logger = logging.getLogger(__name__)


def to_utc_naive(value: datetime) -> datetime:
    """业务本地时间（naive 视为 UTC+8）→ naive UTC；aware 直接换算。"""
    if value.tzinfo is None:
        return value.replace(tzinfo=LOCAL_TZ).astimezone(UTC).replace(tzinfo=None)
    return value.astimezone(UTC).replace(tzinfo=None)


def to_local_naive(value: datetime | None) -> datetime | None:
    """naive UTC（数据库约定）→ 业务本地 naive UTC+8；None 原样返回。"""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(LOCAL_TZ).replace(tzinfo=None)

NOTICE_ANOMALY_TYPES = frozenset(
    {
        AttendanceAnomalyType.LATE.value,
        AttendanceAnomalyType.EARLY_LEAVE.value,
        AttendanceAnomalyType.MISSING_PUNCH.value,
    }
)
_TYPE_ORDER = (
    AttendanceAnomalyType.LATE.value,
    AttendanceAnomalyType.EARLY_LEAVE.value,
    AttendanceAnomalyType.MISSING_PUNCH.value,
)


@dataclass(frozen=True)
class NoticeEntry:
    shift_seq: int
    task_shift_type: int
    shift_label: str | None
    types: tuple[str, ...]


@dataclass(frozen=True)
class NoticeCandidate:
    employee: Employee
    work_date: date
    entries: tuple[NoticeEntry, ...]

    def card_entries(self) -> list[dict[str, Any]]:
        return [
            {
                "shiftSeq": entry.shift_seq,
                "taskShiftType": entry.task_shift_type,
                "shift": entry.shift_label,
                "types": list(entry.types),
            }
            for entry in self.entries
        ]


def format_shift_time(value: int | None) -> str | None:
    """epoch 秒 → 业务本地时间 HH:MM；缺失返回 None。"""
    if not value:
        return None
    return datetime.fromtimestamp(int(value), tz=UTC).astimezone(LOCAL_TZ).strftime("%H:%M")


def _shift_label(record: AttendanceRecord) -> str | None:
    start = format_shift_time(record.check_in_shift_time)
    end = format_shift_time(record.check_out_shift_time)
    if start and end:
        return f"{start}-{end}"
    return None


def collect_candidates(db: Session, work_date: date) -> list[NoticeCandidate]:
    """在职员工 + 命中迟到/早退/缺卡的记录，按员工合并多班段。

    无排班部门（版房/直播/仓储/客服及其下级）不适用「迟到/早退」口径，
    由周/月提醒按「有没有正常上下班」单独发，这里直接排除。
    """
    # 局部导入：period_notice 依赖本模块的 format_shift_time，顶层导入会成环。
    from .attendance_period_notice import no_shift_department_ids
    from .attendance_rule_config import (
        load_month_judgments,
        load_rule_book,
        resolve_employee_rule,
    )

    no_shift_ids = no_shift_department_ids(db)
    legacy_no_shift_ids = no_shift_department_ids(db, exclude_configured=False)
    rows = db.execute(
        select(AttendanceRecord, Employee)
        .join(Employee, Employee.id == AttendanceRecord.employee_id)
        .where(
            AttendanceRecord.work_date == work_date,
            Employee.employment_status == "active",
        )
    ).all()

    book = load_rule_book(db)
    rule_by_employee = {}
    employee_by_id: dict[str, Employee] = {}
    for _record, employee in rows:
        employee_by_id.setdefault(employee.id, employee)
        if employee.id in rule_by_employee:
            continue
        rule = resolve_employee_rule(employee, employee.department_id, book)
        if not rule.is_legacy:
            rule_by_employee[employee.id] = rule
    configured_employees = [
        employee_by_id[eid] for eid in rule_by_employee if eid in employee_by_id
    ]
    engine_days = (
        load_month_judgments(
            db,
            configured_employees,
            book,
            work_date.year,
            work_date.month,
            today=date.today(),
        )
        if configured_employees
        else {}
    )

    grouped: dict[str, tuple[Employee, list[NoticeEntry]]] = {}
    seen_configured: set[str] = set()
    # 仅当月有排班数据的配置员工走规则引擎；缺排班数据的回退旧口径。
    active_engine_ids = set(engine_days)
    for record, employee in rows:
        if employee.id in active_engine_ids:
            if no_shift_ids and str(employee.department_id or "") in no_shift_ids:
                continue
            if employee.id in seen_configured:
                continue
            day_judgment = engine_days.get(employee.id, {}).get(work_date)
            if day_judgment is None:
                continue
            types = tuple(
                value for value in _TYPE_ORDER if value in day_judgment.anomaly_types
            )
            if not types:
                continue
            # 把日级异常映射到当天首个非加班班段
            day_rows = [
                row
                for row, emp in rows
                if emp.id == employee.id and not row.task_shift_type
            ]
            if not day_rows:
                day_rows = [r for r, emp in rows if emp.id == employee.id]
            first = sorted(
                day_rows, key=lambda item: (item.task_shift_type, item.shift_seq)
            )[0]
            seen_configured.add(employee.id)
            grouped[employee.id] = (
                employee,
                [
                    NoticeEntry(
                        shift_seq=first.shift_seq,
                        task_shift_type=first.task_shift_type,
                        shift_label=_shift_label(first),
                        types=types,
                    )
                ],
            )
            continue
        if (
            legacy_no_shift_ids
            and str(employee.department_id or "") in legacy_no_shift_ids
        ):
            continue
        present = set(record.anomaly_types or [])
        types = tuple(value for value in _TYPE_ORDER if value in present)
        if not types:
            continue
        entry = NoticeEntry(
            shift_seq=record.shift_seq,
            task_shift_type=record.task_shift_type,
            shift_label=_shift_label(record),
            types=types,
        )
        if employee.id not in grouped:
            grouped[employee.id] = (employee, [])
        grouped[employee.id][1].append(entry)

    candidates: list[NoticeCandidate] = []
    for employee, entries in grouped.values():
        entries.sort(key=lambda item: (item.task_shift_type, item.shift_seq))
        candidates.append(
            NoticeCandidate(
                employee=employee,
                work_date=work_date,
                entries=tuple(entries),
            )
        )
    candidates.sort(key=lambda item: item.employee.id)
    return candidates


def _web_url(web_base_url: str) -> str:
    base = (web_base_url or "").strip().rstrip("/")
    return f"{base}/employee/dashboard" if base else ""


def build_notice_card(candidate: NoticeCandidate, *, web_base_url: str) -> dict[str, Any]:
    return build_attendance_anomaly_notice_card(
        work_date=candidate.work_date.isoformat(),
        entries=candidate.card_entries(),
        url=_web_url(web_base_url),
    )


RUN_PENDING = "pending"
RUN_RUNNING = "running"
RUN_DONE = "done"
RUN_SKIPPED = "skipped"

STATUS_PENDING = "pending"
STATUS_SENDING = "sending"
STATUS_SENT = "sent"
STATUS_FAILED = "failed"
STATUS_SKIPPED_NO_OPEN_ID = "skipped_no_open_id"
STATUS_SKIPPED_CORRECTED = "skipped_corrected"

_TERMINAL_LOG_STATUSES = frozenset(
    {STATUS_SENT, STATUS_FAILED, STATUS_SKIPPED_NO_OPEN_ID, STATUS_SKIPPED_CORRECTED}
)


def _max_attempts() -> int:
    return max(1, int(settings.attendance_anomaly_notice_max_attempts))


def _detail(candidate: NoticeCandidate) -> list[dict[str, Any]]:
    return candidate.card_entries()


def _get_or_create_run(db: Session, work_date: date, now: datetime) -> AttendanceAnomalyNoticeRun:
    run = db.scalar(
        select(AttendanceAnomalyNoticeRun).where(
            AttendanceAnomalyNoticeRun.work_date == work_date
        )
    )
    if run is not None:
        return run
    run = AttendanceAnomalyNoticeRun(
        work_date=work_date,
        status=RUN_PENDING,
        started_at=now,
    )
    try:
        with db.begin_nested():
            db.add(run)
            db.flush()
    except IntegrityError:
        run = db.scalar(
            select(AttendanceAnomalyNoticeRun).where(
                AttendanceAnomalyNoticeRun.work_date == work_date
            )
        )
        if run is None:
            raise
    return run


def _logs_for_date(db: Session, work_date: date) -> list[AttendanceAnomalyNoticeLog]:
    return list(
        db.execute(
            select(AttendanceAnomalyNoticeLog)
            .where(AttendanceAnomalyNoticeLog.work_date == work_date)
            .order_by(AttendanceAnomalyNoticeLog.id)
        ).scalars()
    )


def _needs_sync(logs: list[AttendanceAnomalyNoticeLog]) -> bool:
    if not logs:
        return True
    return any(log.status not in _TERMINAL_LOG_STATUSES for log in logs)


def _active_employee_ids(db: Session) -> list[str]:
    return [
        str(value)
        for value in db.execute(
            select(Employee.id)
            .where(Employee.employment_status == "active")
            .order_by(Employee.id)
        ).scalars()
    ]


def _pre_sync(db: Session, work_date: date, client: Any) -> tuple[str, str]:
    try:
        report = AttendanceSyncService(db, client).sync(
            work_date,
            work_date,
            employee_ids=_active_employee_ids(db),
            generate_evidence=True,
            need_overtime_result=True,
        )
        if report.errors:
            return "partial", "; ".join(str(item) for item in report.errors)[:500]
        return "ok", ""
    except Exception as exc:  # noqa: BLE001 - 同步失败不能阻塞本地已同步数据的发送
        db.rollback()
        return "failed", safe_exception_text(exc)[:500]


def _reserve_log(
    db: Session, candidate: NoticeCandidate
) -> AttendanceAnomalyNoticeLog | None:
    row = AttendanceAnomalyNoticeLog(
        work_date=candidate.work_date,
        employee_id=candidate.employee.id,
        status=STATUS_PENDING,
        attempts=0,
        anomaly_detail=_detail(candidate),
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        return None
    return row


def _close_stale_sending(
    db: Session, work_date: date, now: datetime
) -> None:
    cutoff = now - timedelta(minutes=10)
    rows = list(
        db.execute(
            select(AttendanceAnomalyNoticeLog).where(
                AttendanceAnomalyNoticeLog.work_date == work_date,
                AttendanceAnomalyNoticeLog.status == STATUS_SENDING,
                AttendanceAnomalyNoticeLog.updated_at < cutoff,
            )
        ).scalars()
    )
    changed = False
    for row in rows:
        row.status = STATUS_FAILED
        row.attempts = _max_attempts()
        row.next_attempt_at = None
        row.last_error = "unknown_outcome"
        changed = True
    if changed:
        db.commit()


def _send_one(
    db: Session,
    log: AttendanceAnomalyNoticeLog,
    candidate: NoticeCandidate,
    client: Any,
    *,
    now: datetime,
    web_base_url: str,
) -> None:
    log.attempts += 1
    log.status = STATUS_SENDING
    log.next_attempt_at = None
    db.commit()

    try:
        client.send_card_message(
            candidate.employee.feishu_open_id or "",
            build_notice_card(candidate, web_base_url=web_base_url),
        )
    except Exception as exc:  # noqa: BLE001 - 单人失败不能阻塞其余人
        # 逐人失败留一条 WARNING：只带业务 id 与重试次数，
        # 不进 open_id / 姓名 / 卡片正文 / 原始异常消息。
        logger.warning(
            "考勤异常提醒发送失败 employee_id=%s work_date=%s attempt=%s error=%s",
            log.employee_id,
            log.work_date,
            log.attempts,
            type(exc).__name__,
        )
        log.status = STATUS_FAILED
        log.last_error = safe_exception_text(exc)[:1000]
        max_attempts = _max_attempts()
        if log.attempts < max_attempts:
            delay = 2 if log.attempts == 1 else 10
            log.next_attempt_at = now + timedelta(minutes=delay)
        else:
            log.next_attempt_at = None
        db.commit()
        return

    log.status = STATUS_SENT
    log.sent_at = now
    log.last_error = None
    db.commit()


def _send_due(
    db: Session,
    work_date: date,
    *,
    now: datetime,
    client: Any,
    candidates: list[NoticeCandidate],
    web_base_url: str,
) -> None:
    candidate_map = {item.employee.id: item for item in candidates}
    max_attempts = _max_attempts()
    rows = list(
        db.execute(
            select(AttendanceAnomalyNoticeLog)
            .where(
                AttendanceAnomalyNoticeLog.work_date == work_date,
                AttendanceAnomalyNoticeLog.status.in_((STATUS_PENDING, STATUS_FAILED)),
                AttendanceAnomalyNoticeLog.attempts < max_attempts,
                or_(
                    AttendanceAnomalyNoticeLog.next_attempt_at.is_(None),
                    AttendanceAnomalyNoticeLog.next_attempt_at <= now,
                ),
            )
            .order_by(AttendanceAnomalyNoticeLog.id)
        ).scalars()
    )

    for log in rows:
        candidate = candidate_map.get(log.employee_id)
        if candidate is None:
            log.status = STATUS_SKIPPED_CORRECTED
            log.next_attempt_at = None
            db.commit()
            continue
        if not (candidate.employee.feishu_open_id or "").strip():
            log.status = STATUS_SKIPPED_NO_OPEN_ID
            log.next_attempt_at = None
            db.commit()
            continue
        _send_one(
            db,
            log,
            candidate,
            client,
            now=now,
            web_base_url=web_base_url,
        )


def _summarize_run(
    db: Session,
    run: AttendanceAnomalyNoticeRun,
    *,
    now: datetime,
    candidate_count: int,
    sync_status: str,
    sync_error: str,
) -> None:
    logs = _logs_for_date(db, run.work_date)
    max_attempts = _max_attempts()
    run.sync_status = sync_status
    run.candidate_count = candidate_count
    run.sent_count = sum(1 for log in logs if log.status == STATUS_SENT)
    run.failed_count = sum(1 for log in logs if log.status == STATUS_FAILED)
    run.skipped_count = sum(
        1
        for log in logs
        if log.status in (STATUS_SKIPPED_NO_OPEN_ID, STATUS_SKIPPED_CORRECTED)
    )
    run.error = sync_error or None

    retryable = any(
        log.status == STATUS_FAILED and log.attempts < max_attempts for log in logs
    )
    non_terminal = any(
        log.status in (STATUS_PENDING, STATUS_SENDING) for log in logs
    ) or retryable
    if non_terminal:
        run.status = RUN_RUNNING
    else:
        run.status = RUN_DONE
        run.finished_at = now


def _summary(run: AttendanceAnomalyNoticeRun) -> dict[str, Any]:
    return {
        "workDate": run.work_date.isoformat(),
        "status": run.status,
        "syncStatus": run.sync_status or "pending",
        "candidates": run.candidate_count,
        "sent": run.sent_count,
        "failed": run.failed_count,
        "skipped": run.skipped_count,
        "error": run.error or "",
    }


def process_date(
    db: Session,
    work_date: date,
    *,
    now: datetime,
    client: Any,
    sync_client: Any | None = None,
) -> dict[str, Any]:
    """处理一个 work_date；重复调用幂等。

    ``now`` 按业务本地时间（naive UTC+8）传入；落库前统一换算为 naive UTC，
    与 ``models._now`` 的全库约定一致。
    """
    now = to_utc_naive(now)
    run = _get_or_create_run(db, work_date, now)
    if run.status in (RUN_DONE, RUN_SKIPPED):
        return _summary(run)

    run.status = RUN_RUNNING
    if run.started_at is None:
        run.started_at = now
    db.commit()

    logs = _logs_for_date(db, work_date)
    sync_status = run.sync_status or "skipped"
    sync_error = ""
    if _needs_sync(logs):
        sync_status, sync_error = _pre_sync(db, work_date, sync_client or client)
        db.commit()

    candidates = collect_candidates(db, work_date)
    existing_ids = {log.employee_id for log in _logs_for_date(db, work_date)}
    for candidate in candidates:
        if candidate.employee.id not in existing_ids:
            _reserve_log(db, candidate)
    db.commit()

    candidate_ids = {candidate.employee.id for candidate in candidates}
    for log in _logs_for_date(db, work_date):
        if log.status == STATUS_PENDING and log.employee_id not in candidate_ids:
            log.status = STATUS_SKIPPED_CORRECTED
            log.next_attempt_at = None
    db.commit()

    _close_stale_sending(db, work_date, now)
    _send_due(
        db,
        work_date,
        now=now,
        client=client,
        candidates=candidates,
        web_base_url=_notice_web_base_url(),
    )
    try:
        from .attendance_early_warning import process_early_warnings

        process_early_warnings(db, work_date, now=now, client=client)
    except Exception:  # noqa: BLE001 - 工时预警失败不影响异常提醒主流程
        db.rollback()
        logger.exception(
            "考勤工时预警处理失败 work_date=%s", work_date
        )
    _summarize_run(
        db,
        run,
        now=now,
        candidate_count=len(candidates),
        sync_status=sync_status,
        sync_error=sync_error,
    )
    db.commit()
    return _summary(run)


def _notice_web_base_url() -> str:
    return (
        settings.attendance_anomaly_notice_web_base_url
        or settings.weekly_report_web_base_url
        or ""
    )
