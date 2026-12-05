"""agent-service 可观测性：入口日志、trace_id、LLM 出站日志。

agent-service 是**独立部署单元**（不共用 backend 的包），所以这里保留一份
极小的实现，只依赖标准库 + Starlette：
- 入口请求日志（method/path/status/耗时/trace_id），不记 header/body；
- Agent/LLM 出站逐次日志（target/status/耗时/重试/错误类），不记 API Key；
- 响应头回写 ``X-Trace-Id``，与 backend 的 ``X-Request-Id`` 对齐。
"""

from __future__ import annotations

import contextvars
import logging
import re
import time
import uuid
from typing import Any

# ⚠️ 不直接 import starlette ——
#    backend 的 `test_dependency_lock_guard` 要求 agent-service 代码里的第三方
#    import 都在 backend/requirements.txt 中声明；为一个日志模块扩大依赖不划算。
#    这里只用原始 ASGI message dict 改响应头，保持零新增依赖。
ASGIApp = Any
Message = dict[str, Any]
Receive = Any
Send = Any
Scope = dict[str, Any]

logger = logging.getLogger(__name__)

trace_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "trace_id", default="-"
)

_TRACE_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
_FACTORY_INSTALLED = False


def _install_log_record_factory() -> None:
    global _FACTORY_INSTALLED
    if _FACTORY_INSTALLED:
        return
    previous = logging.getLogRecordFactory()

    def factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        if not hasattr(record, "trace_id"):
            record.trace_id = trace_id_var.get()
        return record

    logging.setLogRecordFactory(factory)
    _FACTORY_INSTALLED = True


def configure_logging() -> None:
    _install_log_record_factory()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] [trace=%(trace_id)s] %(message)s",
    )
    # 入口日志由本模块中间件统一输出（含耗时/trace_id）。
    logging.getLogger("uvicorn.access").disabled = True
    # 第三方 HTTP 库压到 WARNING：它们会在 INFO 原样打印请求 URL/链路，
    # 可能带出 query 里的凭据；出站日志由 log_outbound 统一负责。
    for noisy in ("httpx", "httpcore", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def new_trace_id(incoming: str | None = None) -> str:
    if incoming and _TRACE_ID_PATTERN.match(incoming):
        return incoming
    return uuid.uuid4().hex[:12]


class RequestLogMiddleware:
    """记录 agent-service 入口请求，并把 trace_id 写回响应头。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = None
        for raw_name, raw_value in scope.get("headers") or []:
            name = raw_name.lower()
            if name in (b"x-request-id", b"x-agent-trace-id"):
                value = raw_value.decode("latin-1", errors="ignore")
                if value:
                    incoming = value
                    # 优先 X-Request-Id（跨服务透传），其次 X-Agent-Trace-Id。
                    if name == b"x-request-id":
                        break

        trace_id = new_trace_id(incoming)
        token = trace_id_var.set(trace_id)
        started = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message.get("status", 500))
                # ASGI 头的键必须是小写 bytes；先去掉同名旧值再追加，避免重复。
                raw_headers = [
                    (name, value)
                    for name, value in message.get("headers") or []
                    if name.lower() != b"x-trace-id"
                ]
                raw_headers.append((b"x-trace-id", trace_id.encode("latin-1")))
                message["headers"] = raw_headers
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            logger.info(
                "agent_request method=%s path=%s status=%s duration_ms=%.1f trace_id=%s",
                scope.get("method", "-"),
                scope.get("path", "-"),
                status_code,
                duration_ms,
                trace_id,
            )
            trace_id_var.reset(token)


def log_outbound(
    *,
    target: str,
    method: str,
    path: str,
    status: int | None,
    duration_ms: float,
    attempt: int = 0,
    retry: int | None = None,
    error: str | None = None,
) -> None:
    """记录一次出站调用；不记 header/body/API Key。"""
    retry_count = attempt if retry is None else retry
    safe_path = (path or "").split("?", 1)[0][:200]
    safe_error = str(error or "")[:200]
    level = (
        logging.WARNING
        if (status is None or status >= 400 or safe_error)
        else logging.INFO
    )
    logger.log(
        level,
        "outbound target=%s method=%s path=%s status=%s duration_ms=%.1f "
        "attempt=%s retry=%s error=%s",
        target,
        method,
        safe_path,
        "-" if status is None else status,
        duration_ms,
        attempt,
        retry_count,
        safe_error,
    )
