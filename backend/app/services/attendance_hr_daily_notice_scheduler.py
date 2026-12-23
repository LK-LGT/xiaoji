"""人事部每日考勤异常日报调度器（2026-12-18）。

- 60 秒 tick，业务本地 UTC+8；
- 每天 ``attendance_hr_daily_notice_hour:minute``（默认 09:00）之后处理**前一天**；
- 失败的在 ``max_attempts`` 内自动重试；``catchup_days`` 内补跑错过的日期；
- 分布式锁保证多实例只有一个在发；
- 开关关闭时 ``run_once`` 不会调用任何飞书接口。
"""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select

from ..core.config import settings
from ..core.db import get_sessionmaker
from ..core.observability import log_exception, observed_job
from ..domain.attendance_period_models import (
    NOTICE_HR_DAILY,
    NOTICE_REST_WORK,
    AttendancePeriodNoticeLog,
)
from .attendance_hr_daily_notice import process_date
from .attendance_rest_work_notice import process_date as process_rest_work_date
from .feishu_client import FeishuClient
from .weekly_report_reminder import local_now

logger = logging.getLogger(__name__)

JOB_NAME = "attendance_hr_daily_notice"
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


def get_scheduler_status() -> dict[str, Any]:
    return {
        "enabled": bool(settings.attendance_hr_daily_notice_enabled),
        "running": bool(_thread and _thread.is_alive()),
        "hour": int(settings.attendance_hr_daily_notice_hour),
        "minute": int(settings.attendance_hr_daily_notice_minute),
        "catchupDays": int(settings.attendance_hr_daily_notice_catchup_days),
        "maxAttempts": int(settings.attendance_hr_daily_notice_max_attempts),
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


def _type_done(db, work_date: date, notice_type: str) -> bool:
    rows = list(
        db.execute(
            select(AttendancePeriodNoticeLog).where(
                AttendancePeriodNoticeLog.notice_type == notice_type,
                AttendancePeriodNoticeLog.period_key == work_date.isoformat(),
            )
        ).scalars()
    )
    if not rows:
        return False
    max_attempts = int(settings.attendance_hr_daily_notice_max_attempts)
    for row in rows:
        if row.status in ("pending", "failed") and (row.attempts or 0) < max_attempts:
            return False
    return True


def _already_done(db, work_date: date) -> bool:
    """该日期的异常日报与排班打卡对冲提醒都已有终态日志才不再处理。"""
    return _type_done(db, work_date, NOTICE_HR_DAILY) and _type_done(
        db, work_date, NOTICE_REST_WORK
    )


def due_dates(now: datetime, *, db) -> list[date]:
    """当前时刻应处理的日期：每天到点后处理前一天，``catchup`` 补跑更早日期。"""
    hour = int(settings.attendance_hr_daily_notice_hour)
    minute = int(settings.attendance_hr_daily_notice_minute)
    catchup = max(1, int(settings.attendance_hr_daily_notice_catchup_days))
    dates: list[date] = []
    for offset in range(catchup):
        work_date = now.date() - timedelta(days=offset + 1)
        if offset == 0 and (now.hour, now.minute) < (hour, minute):
            continue
        if not _already_done(db, work_date):
            dates.append(work_date)
    return dates


def _build_client() -> FeishuClient | None:
    app_id = (settings.feishu_app_id or "").strip()
    app_secret = (settings.feishu_app_secret or "").strip()
    if not app_id or not app_secret:
        return None
    return FeishuClient(
        app_id=app_id,
        app_secret=app_secret,
        tenant_id=(settings.feishu_tenant_id or "").strip() or None,
    )


@observed_job("attendance-hr-daily-notice")
def run_once(
    *,
    now: datetime | None = None,
    db=None,
    client=None,
) -> dict[str, Any]:
    current = now or local_now()
    if client is None and not settings.attendance_hr_daily_notice_enabled:
        return {"status": "disabled", "dates": [], "results": []}

    own_session = db is None
    session = db or get_sessionmaker()()
    own_client = client is None
    feishu = client
    try:
        dates = due_dates(current, db=session)
        if not dates:
            return {"status": "skipped_no_jobs", "dates": [], "results": []}
        if feishu is None:
            feishu = _build_client()
        if feishu is None:
            return {
                "status": "error",
                "error": "feishu_not_configured",
                "dates": [day.isoformat() for day in dates],
                "results": [],
            }
        results = []
        rest_work_results = []
        for day in dates:
            results.append(process_date(session, day, now=current, client=feishu))
            rest_work_results.append(
                process_rest_work_date(session, day, now=current, client=feishu)
            )
        return {
            "status": "ok",
            "dates": [day.isoformat() for day in dates],
            "results": results,
            "restWorkResults": rest_work_results,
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
            return {"status": "skipped_locked", "dates": [], "results": []}
        locked = True
        return run_once(now=now, db=session, client=client)
    finally:
        if locked:
            try:
                release_job_lock(session, JOB_NAME, holder)
            except Exception as exc:  # pragma: no cover
                log_exception(logger, "释放考勤异常日报分布式锁失败", exc=exc)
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
                logger.error("考勤异常日报轮次失败: %s", result.get("error"))
                continue
            results = result.get("results") or []
            rest_work_results = result.get("restWorkResults") or []
            summary = {
                "dates": len(results),
                "sent": sum(int(item.get("sent") or 0) for item in results),
                "failed": sum(int(item.get("failed") or 0) for item in results),
                "skipped": sum(int(item.get("skipped") or 0) for item in results),
                "restWorkSent": sum(
                    int(item.get("sent") or 0) for item in rest_work_results
                ),
                "restWorkFailed": sum(
                    int(item.get("failed") or 0) for item in rest_work_results
                ),
                "restWorkSkipped": sum(
                    int(item.get("skipped") or 0) for item in rest_work_results
                ),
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
                logger.info("考勤异常日报轮次完成 dates=%s", result.get("dates"))
        except Exception as exc:  # noqa: BLE001 - 调度线程不能死
            log_exception(logger, "考勤异常日报轮次异常", exc=exc)
            from ..core.observability import safe_exception_text

            _state.update(
                last_finished_at=local_now(),
                last_result="error",
                last_error=safe_exception_text(exc)[:500],
                consecutive_failures=int(_state.get("consecutive_failures") or 0) + 1,
            )


def start() -> None:
    global _thread
    if not settings.attendance_hr_daily_notice_enabled:
        logger.info("考勤异常日报调度器已关闭（ATTENDANCE_HR_DAILY_NOTICE_ENABLED=false）")
        return
    if _thread and _thread.is_alive():
        return
    _stop_event.clear()
    _state["started"] = True
    _thread = threading.Thread(
        target=_loop, name="attendance-hr-daily-notice", daemon=True
    )
    _thread.start()
    logger.info(
        "考勤异常日报调度器已启动（每天 %02d:%02d 后）",
        int(settings.attendance_hr_daily_notice_hour),
        int(settings.attendance_hr_daily_notice_minute),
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
            "考勤异常日报线程未在 %.1f 秒内退出，将由 daemon 机制回收",
            _STOP_JOIN_TIMEOUT_SECONDS,
        )


__all__ = [
    "JOB_NAME",
    "due_dates",
    "get_scheduler_status",
    "run_once",
    "start",
    "stop",
]
