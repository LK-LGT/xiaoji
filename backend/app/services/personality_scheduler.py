"""四色性格测试飞书推送 outbox 重试调度器（并入喜又人力，2027-01-02）。

- 开关 ``PERSONALITY_OUTBOX_ENABLED``（默认 true）；
- 每 10 秒扫一轮到期的 pending 事件；
- 每轮带 ``@observed_job("personality-outbox")`` 的 run_id，日志里只记
  event_id / submission_id / 状态，不记姓名、手机号、webhook 地址。
"""

from __future__ import annotations

import logging
import threading

from ..core.config import settings
from ..core.db import get_sessionmaker
from ..core.observability import observed_job, safe_exception_text
from .personality.core import process_due

logger = logging.getLogger(__name__)

POLL_SECONDS = 10.0

_thread: threading.Thread | None = None
_stop_event = threading.Event()
_state: dict[str, object] = {"started": False, "processed": 0, "last_error": ""}


@observed_job("personality-outbox")
def run_once() -> int:
    db = get_sessionmaker()()
    try:
        count = process_due(db)
    finally:
        db.close()
    _state["processed"] = int(_state.get("processed", 0)) + count
    return count


def _loop() -> None:
    while not _stop_event.is_set():
        try:
            run_once()
        except Exception as exc:  # noqa: BLE001
            _state["last_error"] = safe_exception_text(exc)
            logger.warning("personality outbox tick failed error=%s", safe_exception_text(exc))
        _stop_event.wait(POLL_SECONDS)


def start() -> None:
    global _thread
    if not settings.personality_outbox_enabled:
        logger.info("personality outbox 调度器已关闭（PERSONALITY_OUTBOX_ENABLED=false）")
        return
    if _thread and _thread.is_alive():
        return
    _stop_event.clear()
    _state["started"] = True
    _thread = threading.Thread(target=_loop, name="personality-outbox", daemon=True)
    _thread.start()
    logger.info("personality outbox 调度器已启动（每 %.0f 秒）", POLL_SECONDS)


def stop() -> None:
    global _thread
    _stop_event.set()
    if _thread and _thread.is_alive():
        _thread.join(timeout=2.0)
    _thread = None
    _state["started"] = False


def status() -> dict[str, object]:
    return dict(_state)
