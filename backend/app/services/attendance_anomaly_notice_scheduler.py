"""考勤异常次日提醒调度器（2026-12-11）。

- 60 秒 tick，业务本地 UTC+8；
- 每天 10:00 后处理「上次已完成日 + 1 .. 昨天」；
- 批次表即状态，进程重启/当天错过都能补跑；
- 分布式锁保证多实例只有一个在发；
- 发送失败最多重试 3 次，最终失败留日志。
"""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from ..core.config import settings
from ..core.db import get_sessionmaker
from ..core.observability import log_exception, observed_job
from ..domain.attendance_notice_models import AttendanceAnomalyNoticeRun
from .attendance_anomaly_notice import (
    RUN_DONE,
    RUN_SKIPPED,
    process_date,
    to_utc_naive,
)
from .feishu_client import FeishuClient
from .weekly_report_reminder import local_now

logger = logging.getLogger(__name__)

JOB_NAME = "attendance_anomaly_notice"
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
    "last_work_date": None,
    "last_summary": {},
    "run_count": 0,
    "skip_count": 0,
    "consecutive_failures": 0,
}


def get_scheduler_status() -> dict[str, Any]:
    return {
        "enabled": bool(settings.attendance_anomaly_notice_enabled),
        "running": bool(_thread and _thread.is_alive()),
        "hour": int(settings.attendance_anomaly_notice_hour),
        "minute": int(settings.attendance_anomaly_notice_minute),
        "catchupDays": int(settings.attendance_anomaly_notice_catchup_days),
        "maxAttempts": int(settings.attendance_anomaly_notice_max_attempts),
        "started": bool(_state.get("started")),
        "lastRunAt": _state["last_run_at"].isoformat() if _state.get("last_run_at") else None,
        "lastFinishedAt": (
            _state["last_finished_at"].isoformat()
            if _state.get("last_finished_at")
            else None
        ),
        "lastResult": _state.get("last_result"),
        "lastError": _state.get("last_error") or "",
        "lastWorkDate": _state.get("last_work_date"),
        "lastSummary": _state.get("last_summary") or {},
        "consecutiveFailures": int(_state.get("consecutive_failures") or 0),
        "runCount": int(_state.get("run_count") or 0),
        "skipCount": int(_state.get("skip_count") or 0),
    }


def _should_run(now: datetime) -> bool:
    target = int(settings.attendance_anomaly_notice_hour) * 60 + int(
        settings.attendance_anomaly_notice_minute
    )
    return now.hour * 60 + now.minute >= target


def _mark_skipped(db, work_date: date, now: datetime) -> None:
    utc_now = to_utc_naive(now)
    run = db.scalar(
        select(AttendanceAnomalyNoticeRun).where(
            AttendanceAnomalyNoticeRun.work_date == work_date
        )
    )
    if run is None:
        db.add(
            AttendanceAnomalyNoticeRun(
                work_date=work_date,
                status=RUN_SKIPPED,
                error="超出补跑窗口",
                started_at=utc_now,
                finished_at=utc_now,
            )
        )
    else:
        run.status = RUN_SKIPPED
        run.error = "超出补跑窗口"
        run.finished_at = utc_now
    db.commit()


def _target_dates(db, today: date, now: datetime) -> list[date]:
    yesterday = today - timedelta(days=1)
    last_terminal = db.scalar(
        select(func.max(AttendanceAnomalyNoticeRun.work_date)).where(
            AttendanceAnomalyNoticeRun.status.in_((RUN_DONE, RUN_SKIPPED))
        )
    )
    if last_terminal is None:
        return [yesterday]
    start = last_terminal + timedelta(days=1)
    if start > yesterday:
        return []
    dates = [start + timedelta(days=offset) for offset in range((yesterday - start).days + 1)]
    catchup = max(1, int(settings.attendance_anomaly_notice_catchup_days))
    if len(dates) > catchup:
        for old in dates[:-catchup]:
            _mark_skipped(db, old, now)
        dates = dates[-catchup:]
    return dates


def _build_client() -> FeishuClient | None:
    if not settings.feishu_app_id or not settings.feishu_app_secret:
        logger.info("考勤异常提醒已跳过：飞书应用凭证未配置")
        return None
    return FeishuClient(
        app_id=settings.feishu_app_id,
        app_secret=settings.feishu_app_secret,
        tenant_id=settings.feishu_tenant_id,
    )


@observed_job("attendance-anomaly-notice")
def run_once(
    today: date | None = None,
    *,
    now: datetime | None = None,
    db=None,
    client=None,
) -> dict[str, Any]:
    current = now or local_now()
    today = today or current.date()
    # 开关关闭时，手动入口也必须拒绝发送；测试/脚本注入 client 时才允许穿透。
    if client is None and not settings.attendance_anomaly_notice_enabled:
        return {"status": "disabled", "dates": [], "results": []}
    own_session = db is None
    session = db or get_sessionmaker()()
    own_client = client is None
    feishu = client
    try:
        dates = _target_dates(session, today, current)
        if not dates:
            return {"status": "skipped_no_dates", "dates": [], "results": []}
        if feishu is None:
            feishu = _build_client()
        if feishu is None:
            return {
                "status": "error",
                "error": "feishu_not_configured",
                "dates": [day.isoformat() for day in dates],
                "results": [],
            }

        results: list[dict[str, Any]] = []
        for work_date in dates:
            result = process_date(
                session,
                work_date,
                now=current,
                client=feishu,
            )
            results.append(result)
            if result["status"] == "running":
                break
        return {
            "status": "ok",
            "dates": [day.isoformat() for day in dates],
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


def _run_once_with_lock(
    today: date | None = None,
    *,
    now: datetime | None = None,
    db=None,
    client=None,
) -> dict[str, Any]:
    from .job_lock_service import (
        acquire_job_lock,
        current_holder_id,
        release_job_lock,
    )

    session = db or get_sessionmaker()()
    holder = current_holder_id()
    locked = False
    try:
        if not acquire_job_lock(
            session, JOB_NAME, holder, ttl_seconds=_LOCK_TTL_SECONDS
        ):
            _state["skip_count"] = int(_state.get("skip_count") or 0) + 1
            return {"status": "skipped_locked", "dates": [], "results": []}
        locked = True
        return run_once(today, now=now, db=session, client=client)
    finally:
        if locked:
            try:
                release_job_lock(session, JOB_NAME, holder)
            except Exception as exc:  # pragma: no cover
                log_exception(logger, "释放考勤异常提醒分布式锁失败", exc=exc)
        if db is None:
            session.close()


def _loop() -> None:
    while not _stop_event.wait(_TICK_SECONDS):
        now = local_now()
        if not _should_run(now):
            continue
        _state["last_run_at"] = now
        try:
            result = _run_once_with_lock(now=now)
            if result.get("status") == "skipped_locked":
                continue
            if result.get("status") == "error":
                _state.update(
                    last_finished_at=local_now(),
                    last_result="error",
                    last_error=str(result.get("error") or ""),
                    consecutive_failures=int(_state.get("consecutive_failures") or 0) + 1,
                )
                logger.error("考勤异常提醒轮次失败: %s", result.get("error"))
                continue

            results = result.get("results") or []
            last = results[-1] if results else {}
            _state.update(
                last_finished_at=local_now(),
                last_result="sent" if last.get("sent") else "skipped",
                last_error="",
                last_work_date=last.get("workDate"),
                last_summary={
                    "candidates": last.get("candidates", 0),
                    "sent": last.get("sent", 0),
                    "failed": last.get("failed", 0),
                    "skipped": last.get("skipped", 0),
                },
                run_count=int(_state.get("run_count") or 0) + 1,
                consecutive_failures=0,
            )
            logger.info(
                "考勤异常提醒轮次完成 dates=%s last=%s",
                result.get("dates"),
                last,
            )
        except Exception as exc:  # noqa: BLE001 - 调度线程不能死
            log_exception(logger, "考勤异常提醒轮次异常", exc=exc)
            _state.update(
                last_finished_at=local_now(),
                last_result="error",
                last_error=safe_error_text(exc),
                consecutive_failures=int(_state.get("consecutive_failures") or 0) + 1,
            )


def safe_error_text(exc: BaseException) -> str:
    from ..core.observability import safe_exception_text

    return safe_exception_text(exc)[:500]


def start() -> None:
    global _thread
    if not settings.attendance_anomaly_notice_enabled:
        logger.info("考勤异常提醒调度器已关闭（ATTENDANCE_ANOMALY_NOTICE_ENABLED=false）")
        return
    if _thread and _thread.is_alive():
        return
    _stop_event.clear()
    _state["started"] = True
    _thread = threading.Thread(
        target=_loop, name="attendance-anomaly-notice", daemon=True
    )
    _thread.start()
    logger.info(
        "考勤异常提醒调度器已启动（每天 %02d:%02d）",
        int(settings.attendance_anomaly_notice_hour),
        int(settings.attendance_anomaly_notice_minute),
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
            "考勤异常提醒线程未在 %.1f 秒内退出，将由 daemon 机制回收",
            _STOP_JOIN_TIMEOUT_SECONDS,
        )


__all__ = [
    "JOB_NAME",
    "get_scheduler_status",
    "run_once",
    "start",
    "stop",
]
