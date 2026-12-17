"""🕘 飞书考勤打卡每日同步调度器（2026-12-04）。

⚠️ **为什么要有**
----------------
``POST /v1/attendance/sync`` 只支持手动触发。没人点时，考勤记录会一直停在
上一次同步的日期，主管评分页看到的异常就是旧数据。

⚠️ **拉什么**
------------
- 每天固定时刻（默认 02:30）拉「昨天」以及往前 ``lookback_days`` 天；
- 只拉 **在职员工**；
- 回溯窗口用于补卡、请假审批回流、飞书考勤数据延迟；
- 单次最多 30 天、50 个 user_id 的限制由 ``AttendanceSyncService`` 内部切窗处理。

⚠️ **红线不变**
--------------
考勤异常仍只产出 ``reference_only`` 证据，**永不进入算分集**。

⚠️ **多实例部署**
----------------
用数据库分布式锁 ``job_lock_service`` 保证同一时刻只有一个实例在拉，
避免多实例重复消耗飞书频控配额。

⚠️ **失败必须可见**
----------------
任何窗口拉取失败都会体现在 ``lastError`` 与状态接口里；
调度线程本身不会因为一次失败退出。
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
from ..domain.models import Employee
from .attendance_sync import AttendanceSyncService
from .feishu_client import FeishuClient

logger = logging.getLogger(__name__)

JOB_NAME = "feishu_attendance_sync"

_stop_event = threading.Event()
_thread: threading.Thread | None = None

_STOP_JOIN_TIMEOUT_SECONDS = 5.0
_TICK_SECONDS = 60
#: 分布式锁 TTL：必须大于一轮同步的最坏耗时（90 人 × 7 天 ≈ 14 次飞书请求）。
_LOCK_TTL_SECONDS = 1800
#: 飞书单次查询日期跨度上限；配置超过时按上限截断。
_MAX_LOOKBACK_DAYS = 30

_state: dict[str, Any] = {
    "started": False,
    "last_run_at": None,
    "last_finished_at": None,
    "last_result": None,
    "last_error": "",
    "last_run_date": None,
    "run_count": 0,
    "skip_count": 0,
    "consecutive_failures": 0,
}


def _set_state(**kwargs: Any) -> None:
    _state.update(kwargs)


def get_scheduler_status() -> dict[str, Any]:
    """返回调度器运行态（camelCase，便于接口直接返回）。"""
    return {
        "enabled": bool(settings.feishu_attendance_sync_enabled),
        "running": bool(_thread and _thread.is_alive()),
        "hour": int(settings.feishu_attendance_sync_hour),
        "minute": int(settings.feishu_attendance_sync_minute),
        "lookbackDays": int(settings.feishu_attendance_sync_lookback_days),
        "intervalMinutes": _interval_minutes(),
        "started": bool(_state.get("started")),
        "lastRunAt": (
            _state["last_run_at"].isoformat() if _state.get("last_run_at") else None
        ),
        "lastFinishedAt": (
            _state["last_finished_at"].isoformat()
            if _state.get("last_finished_at")
            else None
        ),
        "lastResult": _state.get("last_result"),
        "lastError": _state.get("last_error") or "",
        "lastRunDate": _state.get("last_run_date"),
        "runCount": int(_state.get("run_count") or 0),
        "skipCount": int(_state.get("skip_count") or 0),
        "consecutiveFailures": int(_state.get("consecutive_failures") or 0),
    }


def _lookback_days() -> int:
    return max(1, min(_MAX_LOOKBACK_DAYS, int(settings.feishu_attendance_sync_lookback_days)))


def _interval_minutes() -> int:
    """轮询间隔（分钟）；<=0 表示每天固定时刻模式。"""
    return max(0, int(getattr(settings, "feishu_attendance_sync_interval_minutes", 0) or 0))


def _date_range(today: date) -> tuple[date, date]:
    """返回 (start, end)。

    - 每天固定时刻模式：end 是昨天（当天考勤尚未结算）；
    - 间隔轮询模式：end 是今天，便于当天数据近实时可见。
    """
    end = today if _interval_minutes() > 0 else today - timedelta(days=1)
    start = end - timedelta(days=_lookback_days() - 1)
    return start, end


@observed_job("feishu-attendance-sync")
def run_once(
    today: date | None = None,
    *,
    db=None,
    client=None,
) -> dict[str, Any]:
    """同步一个回溯窗口。失败窗口记录在 ``errors``，不抛出给调用方。

    参数 ``today`` / ``db`` / ``client`` 仅用于测试注入；生产路径不传。
    """
    today = today or date.today()
    start, end = _date_range(today)

    own_session = db is None
    session = db or get_sessionmaker()()
    own_client = client is None
    feishu = client
    try:
        employee_ids = [
            str(value)
            for value in session.execute(
                select(Employee.id)
                .where(Employee.employment_status == "active")
                .order_by(Employee.id)
            ).scalars()
        ]

        if not employee_ids:
            logger.info(
                "考勤同步跳过：没有在职员工 start=%s end=%s", start, end
            )
            return {
                "status": "ok",
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "employee_count": 0,
                "task_count": 0,
                "inserted": 0,
                "updated": 0,
                "anomaly_counts": {},
                "errors": [],
            }

        if feishu is None:
            if not settings.feishu_app_id or not settings.feishu_app_secret:
                raise RuntimeError("飞书应用配置未完成")
            feishu = FeishuClient(
                app_id=settings.feishu_app_id,
                app_secret=settings.feishu_app_secret,
                tenant_id=settings.feishu_tenant_id,
            )

        service = AttendanceSyncService(session, feishu)
        report = service.sync(
            start,
            end,
            employee_ids=employee_ids,
            generate_evidence=True,
            need_overtime_result=True,
        )
        session.commit()

        status = "partial" if report.errors else "ok"
        if report.errors:
            logger.warning(
                "考勤同步部分失败 start=%s end=%s employees=%s failed_windows=%s",
                start,
                end,
                report.employee_count,
                len(report.errors),
            )
        else:
            logger.info(
                "考勤同步完成 start=%s end=%s employees=%s tasks=%s inserted=%s updated=%s",
                start,
                end,
                report.employee_count,
                report.task_count,
                report.inserted,
                report.updated,
            )
        return {
            "status": status,
            "start_date": report.start_date,
            "end_date": report.end_date,
            "employee_count": report.employee_count,
            "task_count": report.task_count,
            "inserted": report.inserted,
            "updated": report.updated,
            "anomaly_counts": dict(report.anomaly_counts),
            "errors": list(report.errors),
        }
    except Exception:
        session.rollback()
        raise
    finally:
        if own_client and feishu is not None:
            feishu.close()
        if own_session:
            session.close()


def _run_once_with_lock(
    today: date | None = None,
    *,
    db=None,
    client=None,
) -> dict[str, Any]:
    """带分布式锁跑一轮。锁被占用时返回 ``skipped_locked``。"""
    from .job_lock_service import (
        acquire_job_lock,
        current_holder_id,
        release_job_lock,
    )

    session = db or get_sessionmaker()()
    holder_id = current_holder_id()
    locked = False
    try:
        if not acquire_job_lock(
            session, JOB_NAME, holder_id, ttl_seconds=_LOCK_TTL_SECONDS
        ):
            _set_state(
                last_result="skipped_locked",
                skip_count=int(_state.get("skip_count") or 0) + 1,
            )
            return {"status": "skipped_locked", "errors": []}
        locked = True
        return run_once(today, db=session, client=client)
    finally:
        if locked:
            try:
                release_job_lock(session, JOB_NAME, holder_id)
            except Exception as exc:  # pragma: no cover - 释放失败不能炸调度器
                log_exception(logger, "释放考勤同步分布式锁失败", exc=exc)
        if db is None:
            session.close()


def _should_run(now: datetime) -> bool:
    interval = _interval_minutes()
    if interval > 0:
        last_run = _state.get("last_run_at")
        if last_run is None:
            return True
        return now - last_run >= timedelta(minutes=interval)
    if _state.get("last_run_date") == now.date().isoformat():
        return False
    target_minutes = int(settings.feishu_attendance_sync_hour) * 60 + int(
        settings.feishu_attendance_sync_minute
    )
    return now.hour * 60 + now.minute >= target_minutes


def _loop() -> None:
    while not _stop_event.wait(_TICK_SECONDS):
        now = datetime.now()
        if not _should_run(now):
            continue
        _set_state(last_run_at=now)
        try:
            result = _run_once_with_lock(now.date())
            if result.get("status") == "skipped_locked":
                continue
            errors = result.get("errors") or []
            ok = result.get("status") == "ok"
            _set_state(
                last_finished_at=datetime.now(),
                last_result=result.get("status"),
                last_error="; ".join(str(item) for item in errors)[:500],
                last_run_date=now.date().isoformat(),
                run_count=int(_state.get("run_count") or 0) + 1,
                consecutive_failures=0 if ok else int(_state.get("consecutive_failures") or 0) + 1,
            )
        except Exception as exc:  # noqa: BLE001 - 调度线程不能死
            _set_state(
                last_finished_at=datetime.now(),
                last_result="error",
                last_error=str(exc)[:500],
                last_run_date=now.date().isoformat(),
                consecutive_failures=int(_state.get("consecutive_failures") or 0) + 1,
            )
            log_exception(logger, "飞书考勤同步调度失败", exc=exc)


def start() -> None:
    """启动调度线程；未启用时直接返回。"""
    global _thread
    if not settings.feishu_attendance_sync_enabled:
        logger.info("飞书考勤同步未启用")
        _set_state(started=False)
        return
    if _thread and _thread.is_alive():
        return
    _stop_event.clear()
    _thread = threading.Thread(
        target=_loop, name="feishu-attendance-sync", daemon=True
    )
    _thread.start()
    _set_state(started=True)
    if _interval_minutes() > 0:
        logger.info(
            "飞书考勤同步已启动（每 %s 分钟增量同步，窗口含今天，回溯 %s 天）",
            _interval_minutes(),
            _lookback_days(),
        )
    else:
        logger.info(
            "飞书考勤同步已启动（每天 %02d:%02d，回溯 %s 天）",
            int(settings.feishu_attendance_sync_hour),
            int(settings.feishu_attendance_sync_minute),
            _lookback_days(),
        )


def stop() -> None:
    """停止调度线程（幂等，有界等待）。"""
    _stop_event.set()
    _set_state(started=False)
    thread = _thread
    if thread is None or not thread.is_alive():
        return
    thread.join(timeout=_STOP_JOIN_TIMEOUT_SECONDS)
    if thread.is_alive():
        logger.warning(
            "飞书考勤同步线程未在 %.1f 秒内退出，将由 daemon 机制回收",
            _STOP_JOIN_TIMEOUT_SECONDS,
        )


__all__ = [
    "JOB_NAME",
    "get_scheduler_status",
    "run_once",
    "start",
    "stop",
]
