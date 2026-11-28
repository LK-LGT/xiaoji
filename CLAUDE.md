# CLAUDE.md — 绩效管理框架项目约定

## 仓库结构

- `backend/` —— FastAPI 业务后端（唯一事实源，分数只在这里产生）。
- `agent-service/` —— 智能体服务（独立 FastAPI 服务，模型只产建议）。
- `frontend/` —— Vue 3 + Vite + Element Plus。
- `docs/` —— 设计、交付、运维文档；待办见 `docs/23-待办快照-20261127.md`。
- `backend/migrations/` —— Alembic；生产 schema 只由迁移管理。

## 常用命令（在仓库根目录执行）

```bash
# 后端 + agent-service 全量测试（必须从仓库根跑，testpaths 含两边）
python -m pytest -q

# 单文件
python -m pytest backend/app/tests/test_observability.py -q

# 静态检查
ruff check backend/app agent-service/app

# 前端
cd frontend
npm run test:ci        # 源码/文本契约测试
npm run test:component # Vitest 组件测试
npm run build          # vue-tsc + vite build
```

## 日志与可观测性（上线前约定，2026-11-28）

基线、验收证据和剩余缺口见 `docs/observability.md`。改日志相关代码时必须遵守：

1. **统一入口**：日志用 `logging.getLogger(__name__)`；格式由
   `backend/app/core/observability.py::configure_logging()` 统一配置。
2. **关联 ID 自动注入，不要手写**：
   - HTTP 请求：`RequestContextMiddleware` 自动生成/接收 `X-Request-Id`，
     并注入 `request_id`；
   - 后台任务：入口函数加 `@observed_job("job-name")`，每轮自动生成
     `run_id`，本轮所有日志（含慢查询）共享。
   - 不要自己拼 `request_id=` / `run_id=` 到每条日志里；用现有上下文。
   - 后端出站调用（飞书/HTTP/agent-service）用
     `observability.log_outbound(target=..., method=..., path=..., status=...,
     duration_ms=..., attempt=..., error=...)`；只记目标/状态/耗时/重试/错误类，
     不记 header/body/参数值。agent-service 有同名实现。
3. **入口日志只记**：method、path（不含 query）、status、duration_ms、
   request_id、user、role。**禁止**记录 query string、header、body。
4. **禁止记录敏感信息**：Authorization、token、secret、api_key、password、
   完整手机号、身份证、邮箱、`open_id`、业务正文。
   - 异常不要直接 `logger.exception(...)`（`exc_info` 会输出原始异常消息）；
     用 `observability.safe_exception_text(exc)`。
   - 普通错误消息用 `observability.safe_message(text)`。
5. **慢查询**：引擎已自动安装 SQLAlchemy 事件监听；阈值
   `SLOW_QUERY_THRESHOLD_MS`（默认 200ms）。只记 SQL 文本（截断 500 字符），
   **绝不记 bind 参数值**。
6. **后台任务**：新增调度入口必须加 `@observed_job`；逐条消息日志只记
   业务 id（如 outbox_id / event_key / batch_id）与状态，不记正文/姓名。
7. **异常处理**：业务错误抛 `exceptions.BaseAppError` 子类；未处理异常由
   全局处理器记录 `request_id/method/path/status=500/error_code` 并回传
   `requestId`。新增关键路由可写 `request.state.business_key` 便于定位。
8. **不引入新日志框架**：只用标准库 `logging` + `contextvars` + SQLAlchemy
   事件；不要引入 structlog/loguru/OpenTelemetry 等，除非先单独评审。

## 测试约定

- 新功能先写失败测试（TDD）；日志相关改动必须补：
  - 正常日志字段存在；
  - 敏感值不出现；
  - 关联 ID 能贯穿（请求内 / 后台任务内）。
- 测试不要写死真实凭据；用 `TEST_ONLY_*` 假值。
- 本地 `backend/.env` 会泄漏进测试进程；测试进程的开关已在根 `conftest.py`
  强制关闭，不要绕过。

## 数据与部署

- 本地默认 SQLite `backend/data/perf.db`；`docker-compose.yml` 用 PostgreSQL。
- 生产必须 `AUTO_CREATE_TABLES=false`，由 Alembic 迁移建表。
- 不要提交 `.env`、数据库文件、备份、导出产物。
