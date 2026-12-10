"""员工周报提醒调度器（2026-12-10，Task 8）。

设计
----
- **60 秒 tick** —— 每分钟读一次数据库配置，管理端改完下一轮即生效，
  不需要重启服务；
- **到点后 10 分钟窗口** —— 服务重启晚了、线程卡了一分钟都不会漏提醒；
- **按 ``(kind, week_key, employee_id)`` 唯一键去重** —— 多实例 / 重复 tick
  都只会发一次；发送失败也记一条 failed，**不重试**；
- **失败不阻塞** —— 某个人发送失败只影响他自己，本轮继续发后面的人。

⚠️ 星期口径：配置表是 ISO ``1=周一 … 7=周日``，``due_reminder`` 用
``date.isoweekday()``，不要改成 ``datetime.weekday()``。
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Any

from ..core.config import settings
from ..core.db import get_sessionmaker
from ..core.observability import log_exception, observed_job
from .weekly_report_reminder import (
    due_reminder,
    get_or_create_config,
    local_now,
    send_hr_digest,
    send_reminders,
)

logger = logging.getLogger(__name__)

#: 任务名（``@observed_job`` 的 run_id 前缀 + 状态查询标识）
JOB_NAME = "weekly_report_reminder"

_stop_event = threading.Event()
_thread: threading.Thread | None = None
_lock = threading.Lock()

_STOP_JOIN_TIMEOUT_SECONDS = 5.0

#: 轮询间隔（秒）—— 每分钟检查一次「到点没到」。
_TICK_SECONDS = 60

_state: dict[str, Any] = {
    "started": False,
    "last_run_at": None,
    "last_finished_at": None,
    "last_result": None,
    "last_error": "",
    "consecutive_failures": 0,
    "run_count": 0,
    "skip_count": 0,
}


def _set_state(**kwargs: Any) -> None:
    _state.update(kwargs)


def get_scheduler_status() -> dict[str, Any]:
    """返回调度器运行态（camelCase，供管理页/排障查看）。"""
    running = bool(_thread and _thread.is_alive())
    return {
        "running": running,
        "started": bool(_state.get("started")),
        "lastRunAt": _state["last_run_at"].isoformat() if _state.get("last_run_at") else None,
        "lastFinishedAt": (
            _state["last_finished_at"].isoformat() if _state.get("last_finished_at") else None
        ),
        "lastResult": _state.get("last_result"),
        "lastError": _state.get("last_error") or "",
        "consecutiveFailures": int(_state.get("consecutive_failures") or 0),
        "runCount": int(_state.get("run_count") or 0),
        "skipCount": int(_state.get("skip_count") or 0),
    }


def _build_client() -> Any | None:
    """飞书凭证没配时返回 ``None``（只记一条 info，不算错误）。"""
    if not settings.feishu_app_id or not settings.feishu_app_secret:
        logger.info("周报提醒已跳过：飞书应用凭证未配置")
        return None
    from .feishu_client import FeishuClient

    return FeishuClient(
        app_id=settings.feishu_app_id,
        app_secret=settings.feishu_app_secret,
        tenant_id=settings.feishu_tenant_id,
    )


# ⚠️ 约束要求任务名用连字符；``JOB_NAME`` 是状态查询标识（下划线）。
@observed_job("weekly-report-reminder")
def run_weekly_reminder(
    now: datetime | None = None,
    *,
    client: Any | None = None,
) -> dict[str, Any] | None:
    """执行一轮提醒检查。

    Args:
        now: 注入当前时间（测试用），留空取系统本地时间。
        client: 注入飞书 client（测试用假 client），留空按配置新建。

    Returns:
        不在提醒窗口 → ``None``；否则返回本轮摘要
        ``{"kind", "weekKey", "sent", "skipped", "failed",
           "digestSent", "digestSkipped", "digestFailed"}``；
        本轮失败 → ``{"error": 脱敏后的原因}``（由 ``_loop`` 统一记录日志）。
    """
    # ``_now()`` 是 UTC；提醒配置按业务本地时间（UTC+8）解释，默认取本地时间。
    current = now or local_now()
    db = get_sessionmaker()()
    try:
        config = get_or_create_config(db)
        due = due_reminder(config, current)
        if due is None:
            return None

        kind, week_key = due
        if client is None:
            client = _build_client()
        if client is None:
            return {
                "kind": kind,
                "weekKey": week_key,
                "sent": 0,
                "skipped": 0,
                "failed": 0,
                "digestSent": 0,
                "digestSkipped": 0,
                "digestFailed": 0,
                "skippedReason": "feishu_not_configured",
            }

        direct = send_reminders(db, client, kind=kind, week_key=week_key)
        digest = send_hr_digest(db, client, kind=kind, week_key=week_key)
        return {
            "kind": kind,
            "weekKey": week_key,
            "sent": direct["sent"],
            "skipped": direct["skipped"],
            "failed": direct["failed"],
            "digestSent": digest["sent"],
            "digestSkipped": digest["skipped"],
            "digestFailed": digest["failed"],
        }
    except Exception as exc:
        db.rollback()
        # 只返回失败原因；统一由 ``_loop`` 记录一次，避免同一异常打两条日志。
        reason = safe_error_text(exc)
        _set_state(last_result="error", last_error=reason)
        return {"error": reason}
    finally:
        db.close()


def safe_error_text(exc: BaseException) -> str:
    """保存到 state 的错误摘要（不落原始异常消息）。"""
    from ..core.observability import safe_exception_text

    return safe_exception_text(exc)[:500]


def _loop() -> None:
    while not _stop_event.wait(_TICK_SECONDS):
        try:
            with _lock:
                now = local_now()
                result = run_weekly_reminder(now=now)
                if result is None:
                    continue
                if result.get("error"):
                    logger.error("周报提醒轮次异常: %s", result["error"])
                    _set_state(
                        last_run_at=now,
                        last_finished_at=local_now(),
                        last_result="error",
                        last_error=result["error"],
                        consecutive_failures=int(
                            _state.get("consecutive_failures") or 0
                        )
                        + 1,
                    )
                    continue
                _set_state(
                    last_run_at=now,
                    last_finished_at=local_now(),
                    last_error="",
                    consecutive_failures=0,
                )
                if (
                    result["sent"]
                    or result["failed"]
                    or result["digestSent"]
                    or result["digestFailed"]
                ):
                    _set_state(
                        last_result="sent",
                        run_count=int(_state.get("run_count") or 0) + 1,
                    )
                    logger.info("周报提醒轮次完成: %s", result)
                else:
                    _set_state(
                        last_result="skipped",
                        skip_count=int(_state.get("skip_count") or 0) + 1,
                    )
        except Exception as exc:  # pragma: no cover - 兜底，调度线程不能死
            log_exception(logger, "周报提醒轮次异常", exc=exc)
            _set_state(
                last_result="error",
                last_error=safe_error_text(exc),
                consecutive_failures=int(_state.get("consecutive_failures") or 0) + 1,
            )


def start() -> None:
    """启动调度线程；已启动时不重复启动。

    这里是**部署级**总开关（``weekly_report_reminder_scheduler_enabled``，
    测试进程由根 conftest 关闭）；业务开关
    ``weekly_report_reminder_config.enabled`` 由线程每轮读取 ——
    管理端开启后无需重启。
    """
    global _thread
    if not settings.weekly_report_reminder_scheduler_enabled:
        logger.info(
            "员工周报提醒调度器已关闭（WEEKLY_REPORT_REMINDER_SCHEDULER_ENABLED=false）"
        )
        return
    if _thread and _thread.is_alive():
        return
    _stop_event.clear()
    _set_state(started=True)
    _thread = threading.Thread(
        target=_loop, name="weekly-report-reminder", daemon=True
    )
    _thread.start()
    logger.info("员工周报提醒调度器已启动")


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
            "周报提醒线程未在 %.1f 秒内退出，将由 daemon 机制回收",
            _STOP_JOIN_TIMEOUT_SECONDS,
        )


__all__ = [
    "JOB_NAME",
    "get_scheduler_status",
    "run_weekly_reminder",
    "start",
    "stop",
]
