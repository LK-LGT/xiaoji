# 可观测性基线与验收（上线前）

> 2026-11-28。本文记录上线前可观测性审计、选定补齐项、验收证据。
> 结论以**真实日志样本 + 测试输出**为准，不以下面文字为准。

## 1. 审计（基线）

审计范围：`backend/app`（FastAPI + 11 个后台调度线程）、`agent-service`。

| # | 维度 | 已有 | 缺口 | 影响 | 优先级 |
|---|---|---|---|---|---|
| 1 | 入口请求 | uvicorn access log（method/path/status）；响应头脱敏中间件（`main.py`）；零散业务日志 | 无 request_id、无耗时、无用户角色；无 `X-Request-Id` 接收/回传 | 用户报错只能靠时间猜；慢请求无法定位 | P0 |
| 2 | 出站调用 | 飞书客户端有重试/退避/错误分类；AI 调用落 `ai_trace`；agent-service 工具有 trace_id + 错误分类 | 飞书成功调用无目标/状态/耗时/重试日志；backend→agent 无日志；LLM 探测仅错误日志 | 外部依赖故障无法区分慢/限流/网络/业务 bug | P1 |
| 3 | 数据库 | SQLite busy_timeout/WAL；组织同步批次 duration；规则引擎耗时 | 无慢查询事件监听；无 >200ms SQL 日志；无 SQL 截断 | 变慢时无法定位慢 SQL | P0 |
| 4 | 后台任务 | 11 个调度线程；飞书同步日志带 `batch_id`；通知发件箱有 id/event_key/status；组织事件有 event_id | 无统一 run_id；日志与业务记录不能按同一 ID 关联；通知逐条投递无日志 | 后台失败无法关联具体消息/批次 | P1 |
| 5 | 错误上下文 | `BaseAppError` JSON 处理器（不记录）；多处 `logger.exception` | 全局 500 无统一处理器/日志；异常日志无 request_id/path/状态码/业务主键 | 用户报 500 无法定位请求 | P0 |
| 6 | 脱敏 | `services/privacy.py`；组织同步 `_safe_error/_sanitize_payload`；agent-service `redact_obj`；`test_sensitive_data_leak.py` | 新日志无统一脱敏入口；异常 traceback 可能带凭据；请求日志可能误记 query/header | 日志成为泄露通道 | P0（横切） |

## 2. 本次补齐范围

### 2.1 入口请求 + 关联 ID（#1 / #5）

- 新增 `backend/app/core/observability.py`：
  - `request_id` / `run_id` 两个 `ContextVar`，通过 `LogRecordFactory` 注入每条日志。
  - ASGI 中间件：接收合法 `X-Request-Id`，否则生成 12 位 hex；
    回写响应头；记录 `method/path/status/duration_ms/request_id/user/role`。
  - **只记 path，不记 query / header / body**。
- `get_current_user` 把 `user_id` / 角色挂到 `request.state`，供中间件读取。
  角色由 `resolve_request_roles()` 按与 `derive_roles` 相同的口径推导
  （`employee` / `manager` / `department_leader` / `hr` / `admin`），
  只查「有无下属 / 是否部门负责人 / 是否管理员」三个条件，不构建完整 `AccessContext`。
- 全局未处理异常处理器：记录 `request_id/method/path/status=500/error_code` +
  **脱敏后的 traceback**；响应体返回 `requestId` 便于用户报障。

### 2.2 慢查询（#3）

- SQLAlchemy `before_cursor_execute` / `after_cursor_execute`：
  - 默认阈值 `SLOW_QUERY_THRESHOLD_MS=200`。
  - 超阈值 warning：`slow_query duration_ms=... sql=...`。
  - SQL 压成单行并截断到 500 字符；**绝不记录 bind 参数值**。

### 2.3 后台任务 run_id（#4）

- `job_context(name)` / `@observed_job(name)`：每轮生成 `run_id=<name>-<8位hex>`，
  贯穿该轮所有日志（含慢查询）。
- 应用到 11 个后台调度入口（通知、飞书同步、审批补偿、每日推送、排班、
  组织事件、考核周期、方案同步、网盘取数、剪辑工作量、飞书表格）。
- 通知投递逐条日志：`outbox_id / scene / recipient / status / reason`，
  不记录通知正文。

### 2.4 脱敏（#6）

- 所有新日志只记标识与数值，不记凭据、Authorization、完整手机号、open_id、正文。
- `safe_exception_text()`：`privacy.redact_text` + 凭据正则（Bearer/token/secret/password/api_key）
  后再记录 traceback，避免异常消息成为泄露通道。
- **第三方 HTTP 库降噪（2026-12-05 补）**：`httpx` / `httpcore` / `urllib3`
  在 INFO 级别会原样打印请求 URL，`access_token` 这类 query 参数会绕开
  `safe_message` 直接进日志。`configure_logging()`（backend 与 agent-service
  各一份）统一把这三个 logger 压到 `WARNING`；出站日志只由 `log_outbound`
  输出（path 已剥离 query）。回归测试：
  `test_noisy_http_library_loggers_are_quieted`、
  `test_httpx_info_request_log_with_token_is_suppressed`、
  agent-service `test_http_library_info_logs_with_token_are_suppressed`。

### 2.5 出站调用（#2）

统一入口 `core.observability.log_outbound()`：每次调用记录
`target / method / path / status / duration_ms / attempt / retry / error`，
path 去掉 query，失败或重试记 WARNING；**不记 header/body/参数值**。

| 出站目标 | 位置 | 关联 ID |
|---|---|---|
| 飞书 OpenAPI | `services/feishu_client.py`（每次 HTTP 尝试，含重试/限流/刷新 token） | 继承请求 `request_id` 或任务 `run_id` |
| 后端 → agent-service | `services/review_service.py::AgentClient`（qa/draft/plan） | 透传 `X-Request-Id` 给下游 |
| LLM（OpenAI 兼容） | `agent-service/app/openai_client.py`（每次尝试） | agent-service 内部 `trace_id` |

agent-service 是独立部署单元，保留一份极小实现
`agent-service/app/observability.py`（只用标准库 + 原始 ASGI message，
**不直接 import starlette**，避免触发跨服务依赖声明护栏）：
入口 `agent_request` 日志 + 回写 `X-Trace-Id`，并优先接收 `X-Request-Id`
与 backend 串联。

## 3. 不引入新框架

只使用 Python 标准库 `logging`、`contextvars`、`sqlalchemy` 事件钩子、FastAPI 现有中间件机制。

## 4. 验收结果（2026-11-28）

### 4.1 测试

```bash
# 可观测性专项（backend）
python -m pytest backend/app/tests/test_observability.py -q
# 15 passed（2026-12-05 新增 2 条 HTTP 库降噪用例）

# agent-service 专项
python -m pytest agent-service/tests/test_agent_observability.py -q
# 3 passed（2026-12-05 新增 1 条）

# 全量（后端 + agent-service）
python -m pytest -q
# 4627 passed, 68 skipped, 77 warnings in 296.35s（2026-12-05）
```

专项测试覆盖：

| 验收点 | 测试 |
|---|---|
| 入口日志字段完整（method/path/status/duration/request_id/user/role） | `test_request_log_records_core_fields_and_echoes_request_id` |
| 无入站 ID 时生成并回传 | `test_request_without_incoming_id_generates_and_returns_one` |
| request_id 贯穿请求内其它日志 | `test_request_id_propagates_to_logs_emitted_inside_the_request` |
| 日志不含 Authorization token | `test_request_log_does_not_contain_authorization_token` |
| 慢查询记录耗时 + SQL，且不含参数值 | `test_slow_query_logs_duration_and_sql_without_parameter_values` |
| 慢查询 SQL 截断 | `test_slow_query_sql_is_truncated` |
| run_id 贯穿同一轮后台任务 | `test_observed_job_sets_run_id_for_all_logs_inside_it` |
| 真实通知调度入口带 run_id | `test_notification_scheduler_run_once_gets_run_id` |
| 角色推导覆盖 manager / department_leader / admin / employee | `test_resolve_request_roles_distinguishes_manager_leader_and_admin` |
| 飞书出站尝试日志，且不含 app_secret / tenant token | `test_feishu_client_logs_outbound_attempt_without_secret` |
| 后端→agent 出站日志 + `X-Request-Id` 透传 | `test_agent_client_logs_outbound_and_forwards_request_id` |
| 未处理异常带业务主键（path 参数白名单） | `test_unhandled_exception_includes_business_key_from_path` |
| 未处理异常带上下文且脱敏 | `test_unhandled_exception_logs_context_and_redacts_secrets` |
| agent-service 入口日志 / `X-Trace-Id` 回写 / 无 Authorization（agent-service 测试） | `test_request_log_has_trace_id_and_does_not_leak_authorization` |
| agent-service LLM 出站日志无 API Key（agent-service 测试） | `test_llm_outbound_logs_attempt_without_api_key` |

> ⚠️ 顺带修复：`test_qa_tool_flow.py::test_full_http_tool_roundtrip` 在 2026-11-28
> 的环境里因新装 `httpx2`（Starlette TestClient 使用）与测试的 legacy
> `httpx.MockTransport` 不兼容而失败；已在测试桥接处做响应类型转换。
> 该失败在上一提交 `67b8073` 上同样复现，**不是本次可观测性改动引入**。
>
> ⚠️ 另修：agent-service 日志模块初版直接 `import starlette`，触发
> `test_dependency_lock_guard`（跨服务第三方 import 必须在
> `backend/requirements.txt` 声明）。已改为直接操作原始 ASGI message 写响应头，
> **零新增依赖**。

### 4.2 真实日志样本

启动方式（本机 8010；关闭所有业务调度；为演示把慢查询阈值临时设为 0）：

```bash
cd backend
FEISHU_SYNC_ENABLED=false ... SLOW_QUERY_THRESHOLD_MS=0 \
  python -m uvicorn app.main:app --host 127.0.0.1 --port 8010
```

请求 1：`GET /v1/health`，带 `X-Request-Id: demo-req-001`

```
2026-11-28 14:25:13,637 INFO [app.core.observability] [req=demo-req-001 run=-] request method=GET path=/v1/health status=200 duration_ms=2.1 request_id=demo-req-001 user=- role=-
```

请求 2：`GET /api/employees`，真实员工 Token

```
2026-11-28 14:25:26,296 WARNING [app.core.observability] [req=demo-req-002 run=-] slow_query duration_ms=0.1 sql=SELECT employee.id, employee.name, employee.email, employee.mobile, ... employee.password_hash, ...
2026-11-28 14:25:26,298 INFO [app.core.observability] [req=demo-req-002 run=-] request method=GET path=/api/employees status=200 duration_ms=6.0 request_id=demo-req-002 user=17cd8645 role=ordinary_employee
```

后台任务（服务启动时飞书表格同步首轮；本轮无绑定，自动跳过）：

```
2026-11-28 14:25:12,573 INFO [app.core.observability] [req=- run=feishu-metric-sync-b98b838e] job_start job=feishu-metric-sync run_id=feishu-metric-sync-b98b838e
2026-11-28 14:25:12,576 WARNING [app.core.observability] [req=- run=feishu-metric-sync-b98b838e] slow_query duration_ms=0.1 sql=SELECT count(*) AS count_1 FROM (SELECT pan_feishu_metric_source.id ...
2026-11-28 14:25:12,576 INFO [app.services.feishu_metric_scheduler] [req=- run=feishu-metric-sync-b98b838e] 飞书表格同步已跳过：未配置表格绑定
2026-11-28 14:25:12,576 INFO [app.core.observability] [req=- run=feishu-metric-sync-b98b838e] job_done job=feishu-metric-sync run_id=feishu-metric-sync-b98b838e duration_ms=3.0
```

> 注意：慢查询 SQL 里的 `employee.mobile` 是**列名**，不是手机号值；
> 参数值（如 `13800138000`）不会出现在日志里（有专项测试断言）。

### 4.3 已知剩余缺口（不在本次范围）

| 缺口 | 说明 | 下一步 |
|---|---|---|
| 业务主键覆盖不全 | 全局异常已支持 `request.state.business_key` 与 path 参数白名单；目前显式设置的有 QA `/ask`（task_id），其余写路由未补 | 按需在创建/提交/审批路由补 |
| 后台任务跨服务串联 | 后台任务没有 HTTP 入口，不会带 `X-Request-Id`；agent-service 的 trace 也不回写 backend | 如需要，后续把 `run_id` 通过请求头传给 agent-service |
| 前端错误上报 | 用户侧报错仍靠人工提供 `requestId`，无统一上报入口 | 试点后评估 |
| 监控告警 / 日志采集 | 目前只落 stdout，无集中采集与告警规则 | 与部署方案一起定（见 `docs/25`） |

## 5. 运行约定

见仓库根目录 `CLAUDE.md` 的「日志与可观测性」一节。
