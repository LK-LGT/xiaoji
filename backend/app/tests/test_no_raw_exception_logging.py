"""护栏：**禁止** ``logger.exception`` / ``exc_info=True``（2026-12-03）。

``exc_info`` 会把**原始**异常消息写进日志，而飞书 SDK / SQLAlchemy 的异常
消息里可能带 token、请求 URL、open_id、手机号 —— 违反
``CLAUDE.md`` 日志约定第 4 条。

历史：本仓库曾有 **78 处**这样的写法（2026-12-03 全量审计），
分布在 36 个文件里；改法是统一的 ``observability.log_exception(...)`` ——
它仍然记录完整堆栈（排障不降级），但先过 ``safe_exception_text`` 脱敏。

⚠️ 这条测试扫描的是**源码文本**，故意用最笨的方式：
只要出现 ``logger.exception(`` 或 ``exc_info=True`` 就失败，
避免以后有人「就这一次」绕过约定。
"""

from __future__ import annotations

import pathlib
import re

BACKEND_APP = pathlib.Path(__file__).resolve().parents[1]

_PATTERN = re.compile(r"logger\.exception\s*\(|exc_info\s*=\s*True")
_ALLOWED = {
    # 帮助函数自己的 docstring 会提到这些名字
    BACKEND_APP / "core" / "observability.py",
}


def test_源码里没有_exc_info_裸写法():
    offenders: list[str] = []
    for path in BACKEND_APP.rglob("*.py"):
        if "tests" in path.parts or path in _ALLOWED:
            continue
        text = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if _PATTERN.search(line):
                rel = path.relative_to(BACKEND_APP.parent.parent)
                offenders.append(f"{rel}:{lineno}: {stripped}")
    assert not offenders, (
        "禁止 logger.exception / exc_info=True，请改用 "
        "observability.log_exception(logger, msg, exc=exc)：\n" + "\n".join(offenders)
    )


def test_log_exception_会脱敏异常文本():
    import logging

    from backend.app.core.observability import log_exception

    class _Capture(logging.Handler):
        def __init__(self) -> None:
            super().__init__()
            self.messages: list[str] = []

        def emit(self, record: logging.LogRecord) -> None:
            self.messages.append(record.getMessage())

    logger = logging.getLogger("test.log_exception")
    handler = _Capture()
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    try:
        try:
            raise RuntimeError("调用失败 token=SECRET-abc-123 手机号 13800001111")
        except RuntimeError as exc:
            log_exception(logger, "同步失败: %s", "org", exc=exc)
    finally:
        logger.removeHandler(handler)

    assert handler.messages, "必须写出一条日志"
    joined = "\n".join(handler.messages)
    assert "同步失败: org" in joined
    assert "SECRET-abc-123" not in joined
    assert "13800001111" not in joined
    assert "RuntimeError" in joined  # 堆栈摘要仍在，排障不降级
