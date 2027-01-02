"""试用期转正提醒调度器（2026-12-30）。

- 60 秒 tick，业务本地 UTC+8；
- 每天 ``hr_lifecycle_reminder_hour:minute``（默认 09:10）之后跑一次当天提醒；
  进程在时间点之后启动则当日补跑（当天只跑一次）；
- 分布式锁保证多实例只有一个在跑；
- ``hr_lifecycle_reminder_enabled``（默认 False）为总开关；关闭时不调任何飞书接口。
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Any

from ..core.config import settings
from ..core.db import get_sessionmaker
from ..core.observability import log_exception, observed_job
from .feishu_client import FeishuClient
from .hr_probation_reminder import run_probation_reminders
from .weekly_report_reminder import local_now

logger = logging.getLogger(__name__)

JOB_NAME = "hr_lifecycle_probation_reminder"
_TICK_SECONDS = 60
_LOCK_TTL_SECONDS = 1800
_STOP_JOIN_TIMEOUT_SECONDS = 5.0

_stop_event = threading.Event()
_thread: threading.Thread | None = None

_state: dict[str, Any] = {
    "started": False,
    "last_run_date": None,
    "last_run_at": None,
    "last_finished_at": None,
    "last_result": None,
    "last_error": "",
    "last_summary": {},
    "run_count": 0,
}


def get_scheduler_status() -> dict[str, Any]:
    return {
        "enabled": bool(settings.hr_lifecycle_reminder_enabled),
        "running": bool(_thread and _thread.is_alive()),
        "hour": int(settings.hr_lifecycle_reminder_hour),
        "minute": int(settings.hr_lifecycle_reminder_minute),
        "started": bool(_state.get("started")),
        "lastRunDate": _state.get("last_run_date"),
        "lastRunAt": _state["last_run_at"].isoformat() if _state.get("last_run_at") else None,
        "lastFinishedAt": (
            _state["last_finished_at"].isoformat()
            if _state.get("last_finished_at")
            else None
        ),
        "lastResult": _state.get("last_result"),
        "lastError": _state.get("last_error") or "",
        "lastSummary": _state.get("last_summary") or {},
        "runCount": int(_state.get("run_count") or 0),
    }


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


def is_due_today(now: datetime) -> bool:
    """当天是否已到点（未到点返回 False）。"""
    hour = int(settings.hr_lifecycle_reminder_hour)
    minute = int(settings.hr_lifecycle_reminder_minute)
    return (now.hour, now.minute) >= (hour, minute)


@observed_job("hr-lifecycle-probation-reminder")
def run_once(
    *,
    now: datetime | None = None,
    db=None,
    client=None,
    dry_run: bool = False,
) -> dict[str, Any]:
    current = now or local_now()
    if client is None and not settings.hr_lifecycle_reminder_enabled:
        return {"status": "disabled", "date": current.date().isoformat()}

    own_session = db is None
    session = db or get_sessionmaker()()
    own_client = client is None
    feishu = client
    try:
        if feishu is None and not dry_run:
            feishu = _build_client()
            if feishu is None:
                return {
                    "status": "error",
                    "error": "feishu_not_configured",
                    "date": current.date().isoformat(),
                }
        return run_probation_reminders(session, now=current, client=feishu, dry_run=dry_run)
    finally:
        if own_client and feishu is not None:
            try:
                feishu.close()
            except Exception:  # pragma: no cover - 关闭失败不影响调度
                pass
        if own_session:
            session.close()


def _run_once_with_lock(
    *, now: datetime | None = None, db=None, client=None
) -> dict[str, Any]:
    from .job_lock_service import acquire_job_lock, current_holder_id, release_job_lock

    session = db or get_sessionmaker()()
    holder = current_holder_id()
    locked = False
    try:
        if not acquire_job_lock(session, JOB_NAME, holder, ttl_seconds=_LOCK_TTL_SECONDS):
            return {"status": "skipped_locked"}
        locked = True
        return run_once(now=now, db=session, client=client)
    finally:
        if locked:
            try:
                release_job_lock(session, JOB_NAME, holder)
            except Exception as exc:  # pragma: no cover
                log_exception(logger, "释放转正提醒分布式锁失败", exc=exc)
        if db is None:
            session.close()


def _loop() -> None:
    while not _stop_event.wait(_TICK_SECONDS):
        now = local_now()
        today = now.date().isoformat()
        if not is_due_today(now) or _state.get("last_run_date") == today:
            continue
        _state["last_run_at"] = now
        try:
            result = _run_once_with_lock(now=now)
            if result.get("status") in ("skipped_locked", "disabled"):
                continue
            _state["last_run_date"] = today
            _state.update(
                last_finished_at=local_now(),
                last_result=result.get("status"),
                last_error=str(result.get("error") or ""),
                last_summary={
                    "candidates": result.get("candidates", 0),
                    "reminders": len(result.get("reminders") or []),
                    "sent": result.get("sent", 0),
                    "failed": result.get("failed", 0),
                    "skipped": result.get("skipped", 0),
                },
                run_count=int(_state.get("run_count") or 0) + 1,
            )
        except Exception as exc:  # noqa: BLE001 - 调度线程不能死
            from ..core.observability import safe_exception_text

            log_exception(logger, "转正提醒轮次异常", exc=exc)
            _state["last_run_date"] = today
            _state.update(
                last_finished_at=local_now(),
                last_result="error",
                last_error=safe_exception_text(exc)[:500],
            )


def start() -> None:
    global _thread
    if not settings.hr_lifecycle_reminder_enabled:
        logger.info("转正提醒调度器已关闭（HR_LIFECYCLE_REMINDER_ENABLED=false）")
        return
    if _thread and _thread.is_alive():
        return
    _stop_event.clear()
    _state["started"] = True
    _thread = threading.Thread(
        target=_loop, name="hr-lifecycle-reminder", daemon=True
    )
    _thread.start()
    logger.info(
        "转正提醒调度器已启动（每天 %02d:%02d 后）",
        int(settings.hr_lifecycle_reminder_hour),
        int(settings.hr_lifecycle_reminder_minute),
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
            "转正提醒线程未在 %.1f 秒内退出，将由 daemon 机制回收",
            _STOP_JOIN_TIMEOUT_SECONDS,
        )


__all__ = [
    "JOB_NAME",
    "get_scheduler_status",
    "is_due_today",
    "run_once",
    "start",
    "stop",
]
