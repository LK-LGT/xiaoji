"""人事台账定时同步调度器（2026-12-21）。

- 60 秒 tick，业务本地时间；按 ``hr_ledger_sync_interval_minutes`` 间隔执行；
- 启动后首轮立即同步一次，之后按间隔重跑；
- 分布式锁防止多实例重复同步；
- 开关 ``hr_ledger_sync_enabled`` 默认关闭；手动同步不依赖该开关。
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta
from typing import Any

from ..core.config import settings
from ..core.db import get_sessionmaker
from ..core.observability import log_exception, observed_job, safe_exception_text
from .feishu_table import FeishuTableReader
from .hr_ledger_apply import apply_hr_ledger_changes
from .hr_ledger_approval import sync_approval_ledger
from .hr_ledger_sync import build_reader_from_settings, sync_hr_ledger
from .weekly_report_reminder import local_now

logger = logging.getLogger(__name__)

JOB_NAME = "hr_ledger_sync"
APPROVAL_JOB_NAME = "hr_ledger_approval"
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
    "last_approval_at": None,
    "last_approval_result": None,
    "last_approval_summary": {},
}


def get_scheduler_status() -> dict[str, Any]:
    return {
        "enabled": bool(settings.hr_ledger_sync_enabled),
        "running": bool(_thread and _thread.is_alive()),
        "intervalMinutes": int(settings.hr_ledger_sync_interval_minutes),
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
        "approvalIntervalSeconds": int(settings.hr_ledger_approval_interval_seconds),
        "lastApprovalAt": (
            _state["last_approval_at"].isoformat()
            if _state.get("last_approval_at")
            else None
        ),
        "lastApprovalResult": _state.get("last_approval_result"),
        "lastApprovalSummary": _state.get("last_approval_summary") or {},
    }


@observed_job("hr-ledger-sync")
def run_once(
    *,
    now: datetime | None = None,
    db=None,
    reader=None,
    app_token: str | None = None,
) -> dict[str, Any]:
    if reader is None and not settings.hr_ledger_sync_enabled:
        return {"status": "disabled", "tables": []}
    token = (app_token if app_token is not None else settings.hr_ledger_app_token or "").strip()
    if not token:
        return {
            "status": "error",
            "error": "hr_ledger_app_token_not_configured",
            "tables": [],
        }

    own_session = db is None
    session = db or get_sessionmaker()()
    own_client = None
    active_reader = reader
    try:
        if active_reader is None:
            own_client, active_reader = build_reader_from_settings()
        result = sync_hr_ledger(
            session, app_token=token, reader=active_reader, now=now
        )
        active_client = getattr(active_reader, "client", None)
        if active_client is not None:
            try:
                result["approval"] = sync_approval_ledger(
                    session, client=active_client, now=now
                )
            except Exception as exc:  # noqa: BLE001 - 穿透失败不影响主同步结果
                session.rollback()
                log_exception(logger, "人事台账审批实例穿透异常", exc=exc)
                result["approval"] = {
                    "status": "error",
                    "error": safe_exception_text(exc)[:500],
                }
        if settings.hr_ledger_apply_enabled:
            try:
                result["apply"] = apply_hr_ledger_changes(
                    session, app_token=token, reader=active_reader, now=now
                )
            except Exception as exc:  # noqa: BLE001 - 回写失败不影响同步结果返回
                session.rollback()
                log_exception(logger, "人事台账自动回写异常", exc=exc)
                result["apply"] = {
                    "status": "error",
                    "error": safe_exception_text(exc)[:500],
                }
        try:
            from .hr_roster_sync import reconcile_local_employees

            result["rosterSync"] = reconcile_local_employees(
                session, app_token=token, reader=active_reader, now=now
            )
        except Exception as exc:  # noqa: BLE001 - 对账失败不影响同步结果
            session.rollback()
            log_exception(logger, "员工花名册对账同步异常", exc=exc)
            result["rosterSync"] = {
                "status": "error",
                "error": safe_exception_text(exc)[:500],
            }
        return result
    except Exception as exc:  # noqa: BLE001 - 调度入口返回错误摘要
        log_exception(logger, "人事台账同步失败", exc=exc)
        return {
            "status": "error",
            "error": safe_exception_text(exc)[:500],
            "tables": [],
        }
    finally:
        if own_client is not None:
            try:
                own_client.close()
            except Exception:  # pragma: no cover
                pass
        if own_session:
            session.close()


@observed_job("hr-ledger-approval")
def run_approval_once(
    *,
    now: datetime | None = None,
    db=None,
    client=None,
) -> dict[str, Any]:
    """轻量刷新转正/离职审批实例（约每 60 秒），并在有已通过申请时触发回写。"""
    if client is None and not settings.hr_ledger_sync_enabled:
        return {"status": "disabled", "tables": []}
    own_session = db is None
    session = db or get_sessionmaker()()
    own_client = None
    try:
        if client is None:
            own_client, _reader = build_reader_from_settings()
            client = own_client
        result = sync_approval_ledger(session, client=client, now=now)
        if settings.hr_ledger_apply_enabled:
            reader = FeishuTableReader(client)
            try:
                result["apply"] = apply_hr_ledger_changes(
                    session,
                    app_token=(settings.hr_ledger_app_token or "").strip(),
                    reader=reader,
                    now=now,
                )
            except Exception as exc:  # noqa: BLE001 - 回写失败不影响穿透结果
                session.rollback()
                log_exception(logger, "人事台账审批穿透后自动回写异常", exc=exc)
                result["apply"] = {
                    "status": "error",
                    "error": safe_exception_text(exc)[:500],
                }
        return result
    except Exception as exc:  # noqa: BLE001 - 调度入口返回错误摘要
        log_exception(logger, "人事台账审批实例穿透失败", exc=exc)
        return {
            "status": "error",
            "error": safe_exception_text(exc)[:500],
            "tables": [],
        }
    finally:
        if own_client is not None:
            try:
                own_client.close()
            except Exception:  # pragma: no cover
                pass
        if own_session:
            session.close()


def _run_approval_once_with_lock(
    *, now: datetime | None = None, db=None, client=None
) -> dict[str, Any]:
    from .job_lock_service import acquire_job_lock, current_holder_id, release_job_lock

    session = db or get_sessionmaker()()
    holder = current_holder_id()
    locked = False
    try:
        if not acquire_job_lock(
            session, APPROVAL_JOB_NAME, holder, ttl_seconds=_LOCK_TTL_SECONDS
        ):
            return {"status": "skipped_locked", "tables": []}
        locked = True
        return run_approval_once(now=now, db=session, client=client)
    finally:
        if locked:
            try:
                release_job_lock(session, APPROVAL_JOB_NAME, holder)
            except Exception as exc:  # pragma: no cover
                log_exception(logger, "释放人事台账穿透分布式锁失败", exc=exc)
        if db is None:
            session.close()


def _run_once_with_lock(
    *, now: datetime | None = None, db=None, reader=None, app_token: str | None = None
) -> dict[str, Any]:
    from .job_lock_service import acquire_job_lock, current_holder_id, release_job_lock

    session = db or get_sessionmaker()()
    holder = current_holder_id()
    locked = False
    try:
        if not acquire_job_lock(session, JOB_NAME, holder, ttl_seconds=_LOCK_TTL_SECONDS):
            _state["skip_count"] = int(_state.get("skip_count") or 0) + 1
            return {"status": "skipped_locked", "tables": []}
        locked = True
        return run_once(now=now, db=session, reader=reader, app_token=app_token)
    finally:
        if locked:
            try:
                release_job_lock(session, JOB_NAME, holder)
            except Exception as exc:  # pragma: no cover
                log_exception(logger, "释放人事台账同步分布式锁失败", exc=exc)
        if db is None:
            session.close()


def _loop() -> None:
    last_attempt: datetime | None = None
    last_approval_attempt: datetime | None = None
    while not _stop_event.is_set():
        now = local_now()
        interval = max(5, int(settings.hr_ledger_sync_interval_minutes))
        due = last_attempt is None or now - last_attempt >= timedelta(minutes=interval)
        if due:
            last_attempt = now
            _state["last_run_at"] = now
            try:
                result = _run_once_with_lock(now=now)
                if result.get("status") == "skipped_locked":
                    continue
                if result.get("status") == "disabled":
                    return
                if result.get("status") == "error":
                    _state.update(
                        last_finished_at=local_now(),
                        last_result="error",
                        last_error=str(result.get("error") or ""),
                        consecutive_failures=int(_state.get("consecutive_failures") or 0) + 1,
                    )
                    logger.error("人事台账同步轮次失败: %s", result.get("error"))
                else:
                    apply_result = result.get("apply") or {}
                    summary = {
                        "okCount": int(result.get("okCount") or 0),
                        "failedCount": int(result.get("failedCount") or 0),
                        "totalRecords": int(result.get("totalRecords") or 0),
                        "applyStatus": apply_result.get("status") or "",
                        "applyApplied": int(apply_result.get("applied") or 0),
                        "applyFailed": int(apply_result.get("failed") or 0),
                    }
                    _state.update(
                        last_finished_at=local_now(),
                        last_result="ok" if result.get("status") == "ok" else "partial",
                        last_error="",
                        last_summary=summary,
                        run_count=int(_state.get("run_count") or 0) + 1,
                        consecutive_failures=0,
                    )
                    logger.info(
                        "人事台账同步轮次完成 ok=%s failed=%s records=%s",
                        summary["okCount"],
                        summary["failedCount"],
                        summary["totalRecords"],
                    )
            except Exception as exc:  # noqa: BLE001 - 调度线程不能死
                log_exception(logger, "人事台账同步轮次异常", exc=exc)
                _state.update(
                    last_finished_at=local_now(),
                    last_result="error",
                    last_error=safe_exception_text(exc)[:500],
                    consecutive_failures=int(_state.get("consecutive_failures") or 0) + 1,
                )
        approval_interval = max(30, int(settings.hr_ledger_approval_interval_seconds))
        approval_due = (
            last_approval_attempt is None
            or now - last_approval_attempt >= timedelta(seconds=approval_interval)
        )
        if approval_due:
            last_approval_attempt = now
            _state["last_approval_at"] = now
            try:
                ares = _run_approval_once_with_lock(now=now)
                if ares.get("status") == "disabled":
                    return
                if ares.get("status") != "skipped_locked":
                    apply_result = ares.get("apply") or {}
                    _state.update(
                        last_approval_result=(
                            "error"
                            if ares.get("status") == "error"
                            else str(ares.get("status") or "ok")
                        ),
                        last_approval_summary={
                            "pending": int(ares.get("pending") or 0),
                            "approved": int(ares.get("approved") or 0),
                            "created": int(ares.get("created") or 0),
                            "updated": int(ares.get("updated") or 0),
                            "removed": int(ares.get("removed") or 0),
                            "applyStatus": apply_result.get("status") or "",
                            "applyApplied": int(apply_result.get("applied") or 0),
                            "applyFailed": int(apply_result.get("failed") or 0),
                        },
                    )
                    if ares.get("status") == "error":
                        logger.error("人事台账审批穿透轮次失败: %s", ares.get("error"))
            except Exception as exc:  # noqa: BLE001 - 调度线程不能死
                log_exception(logger, "人事台账审批穿透轮次异常", exc=exc)
                _state.update(
                    last_approval_result="error",
                    last_approval_summary={},
                )
        _stop_event.wait(_TICK_SECONDS)


def start() -> None:
    global _thread
    if not settings.hr_ledger_sync_enabled:
        logger.info("人事台账同步调度器已关闭（HR_LEDGER_SYNC_ENABLED=false）")
        return
    if _thread and _thread.is_alive():
        return
    _stop_event.clear()
    _state["started"] = True
    _thread = threading.Thread(target=_loop, name="hr-ledger-sync", daemon=True)
    _thread.start()
    logger.info(
        "人事台账同步调度器已启动（每 %s 分钟）",
        int(settings.hr_ledger_sync_interval_minutes),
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
            "人事台账同步线程未在 %.1f 秒内退出，将由 daemon 机制回收",
            _STOP_JOIN_TIMEOUT_SECONDS,
        )


__all__ = [
    "APPROVAL_JOB_NAME",
    "JOB_NAME",
    "get_scheduler_status",
    "run_approval_once",
    "run_once",
    "start",
    "stop",
]
