"""统一可观测性：关联 ID、入口请求日志、慢查询、异常脱敏。

设计约束（上线前审计结论）：

- **只用标准库**：``logging`` + ``contextvars`` + SQLAlchemy 事件钩子。
- **一个请求/一轮后台任务 = 一个关联 ID**：
  - HTTP 请求 → ``request_id``（接收 ``X-Request-Id``，否则生成）；
  - 后台任务 → ``run_id``（每轮生成，格式 ``<job>-<8位hex>``）。
  两者都通过 ``LogRecordFactory`` 注入**该上下文里的每一条日志**。
- **不记录敏感内容**：入口日志只记 method/path/status/耗时/用户；
  不记 query、header、body。慢查询只记 SQL 文本（截断），不记 bind 参数。
- **异常文本先脱敏再记录**：``privacy.redact_text`` + 凭据正则，
  避免异常消息/堆栈成为泄露通道。
"""

from __future__ import annotations

import contextvars
import functools
import logging
import re
import time
import traceback
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .config import settings

logger = logging.getLogger(__name__)

#: 当前 HTTP 请求的关联 ID；不在请求里时为空串（日志里显示 ``-``）。
request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "request_id", default="-"
)
#: 当前后台任务轮次的关联 ID。
run_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("run_id", default="-")

#: 只接受日志安全的 request id（防止换行注入 / 超长）。允许客户端传入
#: 常见格式（UUID / 带点分段的 trace id），但拒绝空白与控制字符。
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")

#: 慢查询 SQL 的截断上限（字符）。
SLOW_QUERY_SQL_MAX_CHARS = 500

_FACTORY_INSTALLED = False

#: 凭据类文本的正则 —— 用于异常日志脱敏。
_CREDENTIAL_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Authorization: Bearer xxx / Authorization=xxx
    (re.compile(r"(?i)(authorization\s*[:=]\s*)(?:bearer\s+)?\S+"), r"\1***"),
    # app_secret / access_token / token / api_key / password / signature ...
    # ⚠️ 2026-12-03：原先没有裸 ``token`` / ``signature`` / ``encrypt_key``，
    # 导致 ``token=SECRET-xxx`` 原样进日志（飞书/网盘异常里很常见）。
    (
        re.compile(
            r"(?i)((?:app[_-]?secret|tenant[_-]?access[_-]?token|access[_-]?token"
            r"|refresh[_-]?token|token|api[_-]?key|secret[_-]?key|encrypt[_-]?key"
            r"|password|secret|signature)\s*[:=]\s*)\S+"
        ),
        r"\1***",
    ),
    # 裸 Bearer xxx
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer ***"),
)


def _install_log_record_factory() -> None:
    """让每条日志自动带 ``request_id`` / ``run_id``。

    ⚠️ 用 ``LogRecordFactory`` 而不是 ``Logger`` 上的 Filter：
    Filter 只作用于被挂载的那个 logger，不会作用于子 logger；
    而本项目大量用 ``logging.getLogger(__name__)``。
    Factory 是全局的，能保证所有来源的日志都有字段。
    """
    global _FACTORY_INSTALLED
    if _FACTORY_INSTALLED:
        return

    previous = logging.getLogRecordFactory()

    def factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        if not hasattr(record, "request_id"):
            record.request_id = request_id_var.get()
        if not hasattr(record, "run_id"):
            record.run_id = run_id_var.get()
        return record

    logging.setLogRecordFactory(factory)
    _FACTORY_INSTALLED = True


def configure_logging() -> None:
    """统一日志格式（保留项目原有的 stdout 输出约定）。"""
    _install_log_record_factory()
    logging.basicConfig(
        level=logging.INFO,
        format=(
            "%(asctime)s %(levelname)s [%(name)s] "
            "[req=%(request_id)s run=%(run_id)s] %(message)s"
        ),
    )
    # 访问日志由本模块的中间件统一输出（含耗时/关联 ID/用户角色），
    # 关闭 uvicorn 自带 access log，避免同一请求两行、且两行口径不一致。
    logging.getLogger("uvicorn.access").disabled = True

    # 第三方 HTTP 库压到 WARNING：httpx / httpcore 在 INFO 会原样打印
    # 请求 URL，百度网盘等接口把 access_token 放在 query 里，会绕开
    # safe_message 的脱敏直接进日志（2026-12-05 实测泄漏）。
    # 本项目自己的出站日志走 log_outbound（已剥离 query），不依赖这些库日志。
    for noisy in ("httpx", "httpcore", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def new_request_id(incoming: str | None = None) -> str:
    """客户端传入合法 ID 则复用，否则生成 12 位 hex。"""
    if incoming and _REQUEST_ID_PATTERN.match(incoming):
        return incoming
    return uuid.uuid4().hex[:12]


def new_run_id(job_name: str) -> str:
    safe_name = re.sub(r"[^A-Za-z0-9_-]", "-", job_name)[:32] or "job"
    return f"{safe_name}-{uuid.uuid4().hex[:8]}"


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
    """记录一次出站调用（不记 header/body/参数值）。

    ``attempt`` 从 0 开始；``retry`` 缺省等于 ``attempt``（第几次重试）。
    失败（无状态码 / >=400 / 有 error）用 WARNING，成功用 INFO。
    """
    retry_count = attempt if retry is None else retry
    safe_path = (path or "").split("?", 1)[0][:200]
    safe_error = safe_message(error, 200) if error else ""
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


#: 异常日志里允许带出的业务主键路径参数（避免把任意 path 参数当主键）。
_BUSINESS_KEY_PARAMS = (
    "record_id",
    "task_id",
    "result_id",
    "plan_id",
    "employee_id",
    "owner_id",
    "event_id",
    "period",
    "tool",
    "id",
)


def business_key_from_request(request: Any, limit: int = 200) -> str:
    """取业务主键：优先 ``request.state.business_key``，否则取常见 path 参数。

    ⚠️ 只取白名单参数名，且只记值本身（不带 query/body）。
    """
    explicit = getattr(getattr(request, "state", None), "business_key", None)
    if explicit:
        return str(explicit)[:limit]
    params = getattr(request, "path_params", None) or {}
    parts = [
        f"{key}={params[key]}"
        for key in _BUSINESS_KEY_PARAMS
        if key in params and params[key] is not None
    ]
    return (",".join(parts) or "-")[:limit]


def truncate_sql(sql: str, limit: int = SLOW_QUERY_SQL_MAX_CHARS) -> str:
    """压成单行并截断；**不处理参数**（参数由调用方保证不传进来）。"""
    text = " ".join((sql or "").split())
    if len(text) <= limit:
        return text
    return text[:limit] + "…"


def safe_exception_text(exc: BaseException, limit: int = 4000) -> str:
    """把异常格式化成可记录的文本，并脱敏。

    ⚠️ 不能直接用 ``logger.exception``：``exc_info`` 会输出**原始**异常消息，
    而异常消息里可能带 token / 手机号（实测飞书 SDK 的错误会带请求上下文）。
    ⇒ 先格式化，再脱敏，再作为普通消息记录。
    """
    text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    try:
        from ..services.privacy import redact_text

        text = redact_text(text)
    except Exception:  # pragma: no cover - 脱敏失败不能反过来影响日志
        pass
    for pattern, replacement in _CREDENTIAL_PATTERNS:
        text = pattern.sub(replacement, text)
    if len(text) > limit:
        text = text[:limit] + "…(truncated)"
    return text


def log_exception(
    logger: logging.Logger,
    msg: str,
    *args: object,
    exc: BaseException | None = None,
    level: int = logging.ERROR,
) -> None:
    """记录异常，**不用** ``exc_info``（2026-12-03）。

    等价于 ``logger.exception(msg, *args)``，但异常文本先过
    :func:`safe_exception_text`（格式化 + 脱敏 + 截断）再作为普通消息拼接。
    ⇒ 日志里仍然有完整堆栈（便于排障），但不会再出现 token / 手机号 / open_id。

    用法::

        except Exception as exc:
            log_exception(logger, "飞书同步失败", exc=exc)
    """
    detail = safe_exception_text(exc) if exc is not None else "unknown"
    try:
        rendered = msg % args if args else msg
    except (TypeError, ValueError):  # 消息里本来就有 % 字面量
        rendered = f"{msg} {args}"
    logger.log(level, "%s | error=%s", rendered, detail)


def safe_message(text: str | None, limit: int = 500) -> str:
    """普通错误消息的脱敏（不含堆栈）。"""
    value = str(text or "")
    try:
        from ..services.privacy import redact_text

        value = redact_text(value)
    except Exception:  # pragma: no cover
        pass
    for pattern, replacement in _CREDENTIAL_PATTERNS:
        value = pattern.sub(replacement, value)
    return value[:limit]


def _scope_state(scope: Scope) -> Any:
    return scope.get("state") or {}


def _state_value(scope: Scope, key: str, default: str = "-") -> str:
    state = _scope_state(scope)
    value = None
    if isinstance(state, dict):
        value = state.get(key)
    else:
        value = getattr(state, key, None)
    if value is None or value == "":
        return default
    return str(value)


class RequestContextMiddleware:
    """入口请求日志 + 关联 ID 贯穿。

    只记录 method/path/status/耗时/用户/角色；
    **不记录** query string、请求头、请求体。
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = None
        for raw_name, raw_value in scope.get("headers") or []:
            if raw_name.lower() == b"x-request-id":
                incoming = raw_value.decode("latin-1", errors="ignore")
                break

        request_id = new_request_id(incoming)
        token = request_id_var.set(request_id)
        # ⚠️ 同步写进 scope["state"]：FastAPI 的兜底 500 处理器在
        #    ServerErrorMiddleware 里，位于本中间件**外层**，读不到 ContextVar；
        #    但能读到同一个 scope 上的 request.state。
        scope.setdefault("state", {})
        try:
            scope["state"]["request_id"] = request_id
        except TypeError:  # pragma: no cover - scope state 非 dict 的极端实现
            pass
        started = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message.get("status", 500))
                headers = MutableHeaders(scope=message)
                headers["X-Request-Id"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            logger.info(
                "request method=%s path=%s status=%s duration_ms=%.1f "
                "request_id=%s user=%s role=%s",
                scope.get("method", "-"),
                scope.get("path", "-"),
                status_code,
                duration_ms,
                request_id,
                _state_value(scope, "user_id"),
                _state_value(scope, "user_role"),
            )
            request_id_var.reset(token)


@contextmanager
def job_context(job_name: str) -> Iterator[str]:
    """给一轮后台任务设置 ``run_id``，并记录开始/结束/失败。"""
    _install_log_record_factory()
    run_id = new_run_id(job_name)
    token = run_id_var.set(run_id)
    started = time.perf_counter()
    logger.info("job_start job=%s run_id=%s", job_name, run_id)
    try:
        yield run_id
    except Exception as exc:  # noqa: BLE001 - 记录后原样抛给调用方
        duration_ms = (time.perf_counter() - started) * 1000
        logger.error(
            "job_failed job=%s run_id=%s duration_ms=%.1f error=%s",
            job_name,
            run_id,
            duration_ms,
            safe_exception_text(exc),
        )
        raise
    else:
        duration_ms = (time.perf_counter() - started) * 1000
        logger.info(
            "job_done job=%s run_id=%s duration_ms=%.1f", job_name, run_id, duration_ms
        )
    finally:
        run_id_var.reset(token)


def observed_job(job_name: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """把后台任务函数包进 ``job_context``（保留原签名与返回值）。"""

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            with job_context(job_name):
                return func(*args, **kwargs)

        return wrapper

    return decorator


def install_slow_query_logging(engine: Any) -> None:
    """给 SQLAlchemy engine 安装慢查询日志。

    - 阈值取 ``settings.slow_query_threshold_ms``（默认 200ms），每次执行读取，
      便于测试/运行时调整。
    - 只记录 SQL 文本，**绝不记录 bind 参数值**。
    """
    from sqlalchemy import event

    if getattr(engine, "_observability_slow_query", False):
        return
    engine._observability_slow_query = True  # type: ignore[attr-defined]
    _install_log_record_factory()

    @event.listens_for(engine, "before_cursor_execute")
    def _before(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        context._observability_started = time.perf_counter()

    @event.listens_for(engine, "after_cursor_execute")
    def _after(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        started = getattr(context, "_observability_started", None)
        if started is None:
            return
        duration_ms = (time.perf_counter() - started) * 1000
        threshold = int(getattr(settings, "slow_query_threshold_ms", 200) or 0)
        if duration_ms < threshold:
            return
        logger.warning(
            "slow_query duration_ms=%.1f sql=%s",
            duration_ms,
            truncate_sql(statement),
        )
