"""考勤周期提醒调度器（2026-12-14）。

- 60 秒 tick，业务本地 UTC+8；
- 五个触发点：周一上周打卡、28 号月卡、2 号核对、5 号催办、5+3 号锁定；
- 触发日当天没跑完（进程重启/当天错过）在 ``catchup_days`` 内补跑；
- 分布式锁保证多实例只有一个在发；
- 开关关闭时 ``run_once`` 直接返回 ``disabled``，**不调用任何飞书接口**。
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select

from ..core.config import settings
from ..core.db import get_sessionmaker
from ..core.observability import log_exception, observed_job
from ..domain.attendance_period_models import (
    NOTICE_LOCK,
    NOTICE_MONTHLY,
    NOTICE_RECONCILE,
    NOTICE_REMIND,
    NOTICE_WEEKLY,
    AttendancePeriodNoticeLog,
)
from .attendance_period_notice import (
    month_bounds,
    notify_period,
    period_key,
    reconcile_bounds,
    week_bounds,
)
from .feishu_client import FeishuClient
from .weekly_report_reminder import local_now

logger = logging.getLogger(__name__)

JOB_NAME = "attendance_period_notice"
_TICK_SECONDS = 60
_LOCK_TTL_SECONDS = 1800
_STOP_JOIN_TIMEOUT_SECONDS = 5.0

_stop_event = threading.Event()
_thread: threading.Thread | None = None

_state: dict[str, Any] = {
    "started": False,
    "last_run_at": None,
    "last_finished_at": None,
    "last_result": None,
    "last_error": "",
    "last_summary": {},
    "run_count": 0,
    "skip_count": 0,
    "consecutive_failures": 0,
}


@dataclass(frozen=True)
class PlannedJob:
    """一次待发的周期任务；``period_key`` 与日志表唯一键一致。"""

    notice_type: str
    period_key: str
    start: date
    end: date

    def as_dict(self) -> dict[str, Any]:
        return {
            "noticeType": self.notice_type,
            "periodKey": self.period_key,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
        }


def get_scheduler_status() -> dict[str, Any]:
    return {
        "enabled": bool(settings.attendance_period_notice_enabled),
        "running": bool(_thread and _thread.is_alive()),
        "hour": int(settings.attendance_period_notice_hour),
        "weeklyWeekday": int(settings.attendance_weekly_notice_weekday),
        "monthlyDay": int(settings.attendance_monthly_notice_day),
        "reconcileDay": int(settings.attendance_reconcile_notice_day),
        "deadlineDay": int(settings.attendance_reconcile_deadline_day),
        "lockAfterDays": int(settings.attendance_reconcile_lock_after_days),
        "catchupDays": int(settings.attendance_period_notice_catchup_days),
        "started": bool(_state.get("started")),
        "lastRunAt": _state["last_run_at"].isoformat() if _state.get("last_run_at") else None,
        "lastFinishedAt": (
            _state["last_finished_at"].isoformat()
            if _state.get("last_finished_at")
            else None
        ),
        "lastResult": _state.get("last_result"),
        "lastError": _state.get("last_error") or "",
        "lastSummary": _state.get("last_summary") or {},
        "consecutiveFailures": int(_state.get("consecutive_failures") or 0),
        "runCount": int(_state.get("run_count") or 0),
        "skipCount": int(_state.get("skip_count") or 0),
    }


def _jobs_for_day(day: date) -> list[PlannedJob]:
    """``day`` 这一天该触发哪些周期任务。"""
    weekly_weekday = int(settings.attendance_weekly_notice_weekday)
    monthly_day = int(settings.attendance_monthly_notice_day)
    reconcile_day = int(settings.attendance_reconcile_notice_day)
    deadline_day = int(settings.attendance_reconcile_deadline_day)
    lock_day = deadline_day + int(settings.attendance_reconcile_lock_after_days)

    jobs: list[PlannedJob] = []
    if day.weekday() == weekly_weekday:
        start, end = week_bounds(day)
        jobs.append(PlannedJob(NOTICE_WEEKLY, period_key(NOTICE_WEEKLY, start), start, end))
    if day.day == monthly_day:
        start, end = month_bounds(day)
        jobs.append(
            PlannedJob(NOTICE_MONTHLY, period_key(NOTICE_MONTHLY, start), start, end)
        )
    if day.day == reconcile_day:
        start, end = reconcile_bounds(day)
        jobs.append(
            PlannedJob(NOTICE_RECONCILE, period_key(NOTICE_RECONCILE, start), start, end)
        )
    if day.day == deadline_day and deadline_day < lock_day:
        _, end = reconcile_bounds(day)
        jobs.append(
            PlannedJob(
                NOTICE_REMIND, period_key(NOTICE_REMIND, end.replace(day=1)), start_of_month(end), end
            )
        )
    if day.day >= lock_day:
        start, end = reconcile_bounds(day)
        jobs.append(
            PlannedJob(NOTICE_LOCK, period_key(NOTICE_LOCK, start), start, end)
        )
    return jobs


def start_of_month(day: date) -> date:
    return day.replace(day=1)


def _already_sent(db, job: PlannedJob) -> bool:
    """该周期已全部发完才不再排；有人失败且未达重试上限时仍要排。"""
    base = (
        AttendancePeriodNoticeLog.notice_type == job.notice_type,
        AttendancePeriodNoticeLog.period_key == job.period_key,
    )
    has_sent = db.scalar(
        select(AttendancePeriodNoticeLog.id).where(
            *base, AttendancePeriodNoticeLog.status == "sent"
        ).limit(1)
    )
    if has_sent is None:
        return False
    max_attempts = int(settings.attendance_period_notice_max_attempts)
    retryable = db.scalar(
        select(AttendancePeriodNoticeLog.id).where(
            *base,
            AttendancePeriodNoticeLog.status.in_(("pending", "failed")),
            AttendancePeriodNoticeLog.attempts < max_attempts,
        ).limit(1)
    )
    return retryable is None


def _needs_reconcile_stage(db, job: PlannedJob) -> bool:
    """催办/锁定任务只看该周期核对表里还有没有人待处理，避免空跑。"""
    from ..domain.attendance_period_models import AttendanceMonthReconcile

    base = (AttendanceMonthReconcile.period_key == job.period_key,)
    if job.notice_type == NOTICE_REMIND:
        stmt = select(AttendanceMonthReconcile.id).where(
            *base,
            AttendanceMonthReconcile.status.in_(("pending", "disputed")),
            AttendanceMonthReconcile.remind_sent_at.is_(None),
        )
    else:
        stmt = select(AttendanceMonthReconcile.id).where(
            *base,
            AttendanceMonthReconcile.status.in_(("pending", "disputed", "reminded")),
        )
    return db.scalar(stmt.limit(1)) is not None


def due_jobs(now: datetime, *, db=None) -> list[PlannedJob]:
    """当前时刻该跑哪些任务：只在 ``hour`` 后、含 ``catchup_days`` 补跑。"""
    if now.hour < int(settings.attendance_period_notice_hour):
        return []
    catchup = max(1, int(settings.attendance_period_notice_catchup_days))
    planned: dict[tuple[str, str], PlannedJob] = {}
    for offset in range(catchup):
        day = now.date() - timedelta(days=offset)
        for job in _jobs_for_day(day):
            planned.setdefault((job.notice_type, job.period_key), job)
    jobs = list(planned.values())
    if db is not None:
        jobs = [job for job in jobs if not _already_sent(db, job)]
        jobs = [
            job
            for job in jobs
            if job.notice_type not in (NOTICE_REMIND, NOTICE_LOCK)
            or _needs_reconcile_stage(db, job)
        ]
    jobs.sort(key=lambda job: (job.start, job.notice_type))
    return jobs


def _build_client() -> FeishuClient | None:
    if not settings.feishu_app_id or not settings.feishu_app_secret:
        logger.info("考勤周期提醒已跳过：飞书应用凭证未配置")
        return None
    return FeishuClient(
        app_id=settings.feishu_app_id,
        app_secret=settings.feishu_app_secret,
        tenant_id=settings.feishu_tenant_id,
    )


@observed_job("attendance-period-notice")
def run_once(
    *,
    now: datetime | None = None,
    db=None,
    client=None,
) -> dict[str, Any]:
    current = now or local_now()
    # 开关关闭时，手动入口也必须拒绝发送；测试/脚本注入 client 时才允许穿透。
    if client is None and not settings.attendance_period_notice_enabled:
        return {"status": "disabled", "jobs": [], "results": []}

    own_session = db is None
    session = db or get_sessionmaker()()
    own_client = client is None
    feishu = client
    try:
        jobs = due_jobs(current, db=session)
        if not jobs:
            return {"status": "skipped_no_jobs", "jobs": [], "results": []}
        if feishu is None:
            feishu = _build_client()
        if feishu is None:
            return {
                "status": "error",
                "error": "feishu_not_configured",
                "jobs": [job.as_dict() for job in jobs],
                "results": [],
            }

        results: list[dict[str, Any]] = []
        for job in jobs:
            if job.notice_type in (NOTICE_REMIND, NOTICE_LOCK):
                from .attendance_reconcile import run_reconcile_stage

                result = run_reconcile_stage(
                    session, job.notice_type, job.period_key, now=current, client=feishu
                )
            else:
                result = notify_period(
                    session,
                    job.notice_type,
                    job.period_key,
                    job.start,
                    job.end,
                    now=current,
                    client=feishu,
                )
            results.append({**job.as_dict(), **result})
        return {
            "status": "ok",
            "jobs": [job.as_dict() for job in jobs],
            "results": results,
        }
    finally:
        if own_client and feishu is not None:
            try:
                feishu.close()
            except Exception:  # pragma: no cover - 关闭失败不影响调度
                pass
        if own_session:
            session.close()


def _run_once_with_lock(*, now: datetime | None = None, db=None, client=None) -> dict[str, Any]:
    from .job_lock_service import acquire_job_lock, current_holder_id, release_job_lock

    session = db or get_sessionmaker()()
    holder = current_holder_id()
    locked = False
    try:
        if not acquire_job_lock(session, JOB_NAME, holder, ttl_seconds=_LOCK_TTL_SECONDS):
            _state["skip_count"] = int(_state.get("skip_count") or 0) + 1
            return {"status": "skipped_locked", "jobs": [], "results": []}
        locked = True
        return run_once(now=now, db=session, client=client)
    finally:
        if locked:
            try:
                release_job_lock(session, JOB_NAME, holder)
            except Exception as exc:  # pragma: no cover
                log_exception(logger, "释放考勤周期提醒分布式锁失败", exc=exc)
        if db is None:
            session.close()


def _loop() -> None:
    while not _stop_event.wait(_TICK_SECONDS):
        now = local_now()
        _state["last_run_at"] = now
        try:
            result = _run_once_with_lock(now=now)
            if result.get("status") in ("skipped_locked", "disabled"):
                continue
            if result.get("status") == "error":
                _state.update(
                    last_finished_at=local_now(),
                    last_result="error",
                    last_error=str(result.get("error") or ""),
                    consecutive_failures=int(_state.get("consecutive_failures") or 0) + 1,
                )
                logger.error("考勤周期提醒轮次失败: %s", result.get("error"))
                continue

            results = result.get("results") or []
            summary = {
                "jobs": len(results),
                "sent": sum(int(item.get("sent") or 0) for item in results),
                "failed": sum(int(item.get("failed") or 0) for item in results),
                "skipped": sum(int(item.get("skipped") or 0) for item in results),
            }
            _state.update(
                last_finished_at=local_now(),
                last_result="sent" if summary["sent"] else "skipped",
                last_error="",
                last_summary=summary,
                run_count=int(_state.get("run_count") or 0) + 1,
                consecutive_failures=0,
            )
            if results:
                logger.info("考勤周期提醒轮次完成 jobs=%s", result.get("jobs"))
        except Exception as exc:  # noqa: BLE001 - 调度线程不能死
            log_exception(logger, "考勤周期提醒轮次异常", exc=exc)
            from ..core.observability import safe_exception_text

            _state.update(
                last_finished_at=local_now(),
                last_result="error",
                last_error=safe_exception_text(exc)[:500],
                consecutive_failures=int(_state.get("consecutive_failures") or 0) + 1,
            )


def start() -> None:
    global _thread
    if not settings.attendance_period_notice_enabled:
        logger.info("考勤周期提醒调度器已关闭（ATTENDANCE_PERIOD_NOTICE_ENABLED=false）")
        return
    if _thread and _thread.is_alive():
        return
    _stop_event.clear()
    _state["started"] = True
    _thread = threading.Thread(target=_loop, name="attendance-period-notice", daemon=True)
    _thread.start()
    logger.info(
        "考勤周期提醒调度器已启动（每天 %02d:00 后）",
        int(settings.attendance_period_notice_hour),
    )


def stop() -> None:
    _stop_event.set()
    _state["started"] = False
    thread = _thread
    if thread is None or not thread.is_alive():
        return
    thread.join(timeout=_STOP_JOIN_TIMEOUT_SECONDS)
    if thread.is_alive():
        logger.warning(
            "考勤周期提醒线程未在 %.1f 秒内退出，将由 daemon 机制回收",
            _STOP_JOIN_TIMEOUT_SECONDS,
        )


__all__ = [
    "JOB_NAME",
    "PlannedJob",
    "due_jobs",
    "get_scheduler_status",
    "run_once",
    "start",
    "stop",
]
