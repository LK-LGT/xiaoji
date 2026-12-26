"""业务数据 → 新飞书多维表格定时同步调度器（2026-12-26）。

- 60 秒 tick；按 ``work_bitable_sync_interval_seconds``（默认 600 秒）间隔执行；
- 启动后首轮立即同步一次，之后按间隔重跑；
- 分布式锁防止多实例重复同步；
- 开关 ``work_bitable_sync_enabled`` 默认开启（app_token 已配置）。
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta
from typing import Any

from ..core.config import settings
from ..core.db import get_sessionmaker
from ..core.observability import log_exception, observed_job, safe_exception_text
from .hr_ledger_sync import build_reader_from_settings
from .weekly_report_reminder import local_now
from .work_bitable_sync import sync_work_bitable

logger = logging.getLogger(__name__)

JOB_NAME = "work_bitable_sync"
_TICK_SECONDS = 60
_LOCK_TTL_SECONDS = 1200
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
        "enabled": bool(settings.work_bitable_sync_enabled),
        "running": bool(_thread and _thread.is_alive()),
        "intervalSeconds": int(settings.work_bitable_sync_interval_seconds),
        "appToken": (settings.work_bitable_app_token or "").strip(),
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


@observed_job("work-bitable-sync")
def run_once(*, now: datetime | None = None, db=None, reader=None, app_token: str | None = None) -> dict[str, Any]:
    if reader is None and not settings.work_bitable_sync_enabled:
        return {"status": "disabled"}
    token = (app_token if app_token is not None else settings.work_bitable_app_token or "").strip()
    if not token:
        return {"status": "error", "error": "work_bitable_app_token_not_configured"}
    own_session = db is None
    session = db or get_sessionmaker()()
    own_client = None
    active_reader = reader
    try:
        if active_reader is None:
            own_client, active_reader = build_reader_from_settings()
        return sync_work_bitable(session, reader=active_reader, app_token=token, now=now)
    except Exception as exc:  # noqa: BLE001 - 调度入口返回错误摘要
        log_exception(logger, "业务数据同步多维表格失败", exc=exc)
        return {"status": "error", "error": safe_exception_text(exc)[:500]}
    finally:
        if own_client is not None:
            try:
                own_client.close()
            except Exception:  # pragma: no cover
                pass
        if own_session:
            session.close()


def _run_once_with_lock(*, now: datetime | None = None, db=None, reader=None, app_token: str | None = None) -> dict[str, Any]:
    from .job_lock_service import acquire_job_lock, current_holder_id, release_job_lock

    session = db or get_sessionmaker()()
    holder = current_holder_id()
    locked = False
    try:
        if not acquire_job_lock(session, JOB_NAME, holder, ttl_seconds=_LOCK_TTL_SECONDS):
            _state["skip_count"] = int(_state.get("skip_count") or 0) + 1
            return {"status": "skipped_locked"}
        locked = True
        return run_once(now=now, db=session, reader=reader, app_token=app_token)
    except Exception as exc:  # noqa: BLE001
        log_exception(logger, "业务数据同步多维表格轮次异常", exc=exc)
        return {"status": "error", "error": safe_exception_text(exc)[:500]}
    finally:
        if locked:
            try:
                release_job_lock(session, JOB_NAME, holder)
            except Exception as exc:  # pragma: no cover
                log_exception(logger, "释放业务数据多维表格同步锁失败", exc=exc)
        if db is None:
            session.close()


def _loop() -> None:
    last_attempt: datetime | None = None
    while not _stop_event.is_set():
        now = local_now()
        interval = max(60, int(settings.work_bitable_sync_interval_seconds))
        due = last_attempt is None or now - last_attempt >= timedelta(seconds=interval)
        if due:
            last_attempt = now
            _state["last_run_at"] = now
            result = _run_once_with_lock(now=now)
            if result.get("status") == "disabled":
                return
            if result.get("status") == "skipped_locked":
                _stop_event.wait(_TICK_SECONDS)
                continue
            if result.get("status") == "error":
                _state.update(
                    last_finished_at=local_now(),
                    last_result="error",
                    last_error=str(result.get("error") or ""),
                    consecutive_failures=int(_state.get("consecutive_failures") or 0) + 1,
                )
                logger.error("业务数据同步多维表格轮次失败: %s", result.get("error"))
            else:
                tables = result.get("tables") or {}
                _state.update(
                    last_finished_at=local_now(),
                    last_result="ok",
                    last_error="",
                    last_summary={
                        "total": int(result.get("total") or 0),
                        "created": int(result.get("created") or 0),
                        "updated": int(result.get("updated") or 0),
                        "tables": {k: int((v or {}).get("total") or 0) for k, v in tables.items()},
                    },
                    run_count=int(_state.get("run_count") or 0) + 1,
                    consecutive_failures=0,
                )
                logger.info(
                    "业务数据同步多维表格轮次完成 total=%s created=%s updated=%s",
                    result.get("total"),
                    result.get("created"),
                    result.get("updated"),
                )
        _stop_event.wait(_TICK_SECONDS)


def start() -> None:
    global _thread
    if not settings.work_bitable_sync_enabled:
        logger.info("业务数据多维表格同步调度器已关闭（WORK_BITABLE_SYNC_ENABLED=false）")
        return
    if _thread and _thread.is_alive():
        return
    _stop_event.clear()
    _state["started"] = True
    _thread = threading.Thread(target=_loop, name="work-bitable-sync", daemon=True)
    _thread.start()
    logger.info(
        "业务数据多维表格同步调度器已启动 interval=%ss app_token=%s",
        settings.work_bitable_sync_interval_seconds,
        (settings.work_bitable_app_token or "")[-6:],
    )


def stop() -> None:
    _stop_event.set()
    _state["started"] = False
    thread = _thread
    if thread is None or not thread.is_alive():
        return
    thread.join(timeout=_STOP_JOIN_TIMEOUT_SECONDS)
    if thread.is_alive():
        logger.warning("业务数据多维表格同步线程未在 %.1f 秒内退出，将由 daemon 机制回收", _STOP_JOIN_TIMEOUT_SECONDS)


__all__ = ["JOB_NAME", "get_scheduler_status", "run_once", "start", "stop"]
