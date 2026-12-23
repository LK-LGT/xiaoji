"""🕘 飞书排班每日同步调度器（2026-11-27）。

⚠️ **默认关闭**（``FEISHU_WORKDAY_SYNC_ENABLED=false``）。
开启后每天按 ``FEISHU_WORKDAY_SYNC_TIMES``（默认 ``02:00,10:30``）
同步「当月 + 下月」的排班：

- 当月/下月：按配置时刻各同步一次，主管临时改班后白天也能及时更新；
- 下月：提前拉取，未排满时状态 PARTIAL，不会把缺数据判定为“未排班”。

⚠️ **不自建锁表**：同步本身按 (employee_id, work_date) 幂等 upsert，
多实例同时跑只会重复请求飞书，不会写坏数据；如需严格单实例，
可在外层加部署级锁。
"""

from __future__ import annotations

import logging
import threading
from datetime import date, datetime
from typing import Any

from ..core.config import settings
from ..core.db import get_sessionmaker
from ..core.observability import log_exception, observed_job
from . import feishu_workday_sync

logger = logging.getLogger(__name__)

JOB_NAME = "feishu_workday_sync"
_DEFAULT_SYNC_SLOTS: list[tuple[int, int]] = [(2, 0), (10, 30)]

_stop_event = threading.Event()
_thread: threading.Thread | None = None

_STOP_JOIN_TIMEOUT_SECONDS = 5.0
_TICK_SECONDS = 60

_state: dict[str, Any] = {
    "started": False,
    "last_run_at": None,
    "last_finished_at": None,
    "last_result": None,
    "last_error": "",
    "last_run_slot": None,
    "run_count": 0,
    "skip_count": 0,
}


def _set_state(**kwargs: Any) -> None:
    _state.update(kwargs)


def sync_slots() -> list[tuple[int, int]]:
    """解析 ``FEISHU_WORKDAY_SYNC_TIMES``；格式不合法时回退默认两个时刻。"""
    raw = (settings.feishu_workday_sync_times or "").replace("，", ",")
    slots: set[tuple[int, int]] = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            hour_text, minute_text = part.split(":", 1)
            hour, minute = int(hour_text), int(minute_text)
        except ValueError:
            continue
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            slots.add((hour, minute))
    return sorted(slots) or list(_DEFAULT_SYNC_SLOTS)


def _slot_key(work_date: str, slot: tuple[int, int]) -> str:
    return f"{work_date}:{slot[0]:02d}:{slot[1]:02d}"


def _due_slot(now: datetime) -> tuple[int, int] | None:
    now_hm = (now.hour, now.minute)
    due = [slot for slot in sync_slots() if now_hm >= slot]
    return max(due) if due else None


def get_scheduler_status() -> dict[str, Any]:
    slots = sync_slots()
    return {
        "enabled": bool(settings.feishu_workday_sync_enabled),
        "running": bool(_thread and _thread.is_alive()),
        "times": [f"{hour:02d}:{minute:02d}" for hour, minute in slots],
        # 兼容旧字段：返回第一个同步时刻的时/分。
        "hour": slots[0][0],
        "minute": slots[0][1],
        "started": bool(_state.get("started")),
        "lastRunAt": _state["last_run_at"].isoformat() if _state.get("last_run_at") else None,
        "lastFinishedAt": (
            _state["last_finished_at"].isoformat() if _state.get("last_finished_at") else None
        ),
        "lastResult": _state.get("last_result"),
        "lastError": _state.get("last_error") or "",
        "lastRunSlot": _state.get("last_run_slot"),
        "runCount": int(_state.get("run_count") or 0),
        "skipCount": int(_state.get("skip_count") or 0),
    }


def _next_month(day: date) -> date:
    return date(day.year + (1 if day.month == 12 else 0), 1 if day.month == 12 else day.month + 1, 1)


@observed_job("feishu-workday-sync")
def run_once(today: date | None = None) -> dict[str, Any]:
    """同步当月 + 下月。失败只记录，不抛给调度线程。"""
    today = today or date.today()
    months = [today.strftime("%Y-%m"), _next_month(today).strftime("%Y-%m")]
    results: list[dict[str, Any]] = []
    session = get_sessionmaker()()
    try:
        for period in months:
            try:
                report = feishu_workday_sync.sync_month(
                    session, period, confirm=True
                )
                results.append(report)
            except Exception as exc:  # noqa: BLE001 - 单月失败不阻断另一月
                log_exception(logger, "飞书排班同步失败：%s", period, exc=exc)
                results.append({"period": period, "status": "FAILED", "error": str(exc)})
    finally:
        session.close()
    return {"today": today.isoformat(), "months": results}


def _tick(now: datetime) -> bool:
    """到点且该时刻今日尚未执行时同步一次；返回本轮是否执行。"""
    slot = _due_slot(now)
    if slot is None:
        return False
    key = _slot_key(now.date().isoformat(), slot)
    if _state.get("last_run_slot") == key:
        return False
    _set_state(last_run_at=now)
    try:
        result = run_once(now.date())
        _set_state(
            last_finished_at=datetime.now(),
            last_result=result,
            last_error="",
            last_run_slot=key,
            run_count=int(_state.get("run_count") or 0) + 1,
        )
    except Exception as exc:  # noqa: BLE001
        _set_state(
            last_finished_at=datetime.now(),
            last_result=None,
            last_error=str(exc),
            last_run_slot=key,
        )
        log_exception(logger, "飞书排班同步调度失败", exc=exc)
    return True


def _loop() -> None:
    while not _stop_event.is_set():
        _tick(datetime.now())
        _stop_event.wait(_TICK_SECONDS)


def start() -> None:
    global _thread
    if not settings.feishu_workday_sync_enabled:
        return
    if _thread and _thread.is_alive():
        return
    _stop_event.clear()
    _thread = threading.Thread(target=_loop, name="feishu-workday-sync", daemon=True)
    _thread.start()
    _set_state(started=True)
    slot_text = "、".join(f"{hour:02d}:{minute:02d}" for hour, minute in sync_slots())
    logger.info("飞书排班同步调度器已启动（每天 %s）", slot_text)


def stop() -> None:
    global _thread
    _stop_event.set()
    if _thread and _thread.is_alive():
        _thread.join(timeout=_STOP_JOIN_TIMEOUT_SECONDS)
    _thread = None
    _set_state(started=False)
