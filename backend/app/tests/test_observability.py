"""上线前可观测性验收测试。

覆盖：
1. 入口请求日志：method/path/status/duration/request_id/user/role
2. X-Request-Id 接收与回传；请求内其它日志共享同一 request_id
3. 慢查询日志：>阈值记录 duration + SQL，且**不含参数值**
4. 后台任务 run_id：同一轮所有日志共享 run_id
5. 未处理异常：日志带 request_id/path/status，并对凭据/手机号脱敏
6. 日志不出现 Authorization token
"""

from __future__ import annotations

import logging
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core import observability
from backend.app.core.config import settings
from backend.app.core.db import get_db
from backend.app.domain.models import Base, Department, Employee, SystemAdmin

# 导入即向 Base.metadata 注册 weekly_report* 表，供 app_client 建表使用。
from backend.app.domain.weekly_report_models import REPORT_TYPE_EMPLOYEE
from backend.app.main import app
from backend.app.routes.auth import _generate_token
from backend.app.services.weekly_report_config import publish_dept_config

OBS_LOGGER = "backend.app.core.observability"


@pytest.fixture()
def app_client():
    """带独立内存库 + 已登录员工的 TestClient。"""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add(
        Employee(
            id="E_OBS",
            name="张三",
            login_account="e_obs",
            employment_status="active",
            account_status="enabled",
            token_version=1,
        )
    )
    session.commit()

    def _session():
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise

    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _session
    client = TestClient(app, raise_server_exceptions=False)
    try:
        yield client, session
    finally:
        client.close()
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous
        session.close()
        engine.dispose()


def _auth_headers() -> dict[str, str]:
    token, _refresh = _generate_token("E_OBS", "e_obs", 1)
    return {"Authorization": f"Bearer {token}"}


def _obs_messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == OBS_LOGGER]


# ─────────────────────────────────────────────────────────────
# 1. 入口请求日志
# ─────────────────────────────────────────────────────────────


def test_resolve_request_roles_distinguishes_manager_leader_and_admin():
    from backend.app.dependencies import resolve_request_roles

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        db.add_all(
            [
                Department(id="D_LEAD", name="直播部", leader_id="LEAD", active=True),
                Employee(
                    id="LEAD",
                    name="主管",
                    department_id="D_LEAD",
                    employment_status="active",
                    account_status="enabled",
                ),
                Employee(
                    id="SUB",
                    name="下属",
                    manager_id="LEAD",
                    employment_status="active",
                    account_status="enabled",
                ),
                Employee(
                    id="ADM",
                    name="管理员",
                    employment_status="active",
                    account_status="enabled",
                ),
                SystemAdmin(employee_id="ADM", active=True),
                Employee(
                    id="PLAIN",
                    name="普通员工",
                    employment_status="active",
                    account_status="enabled",
                ),
            ]
        )
        db.commit()

        lead_roles = resolve_request_roles(db, db.get(Employee, "LEAD")).split(",")
        assert "manager" in lead_roles
        assert "department_leader" in lead_roles

        admin_roles = resolve_request_roles(db, db.get(Employee, "ADM")).split(",")
        assert "admin" in admin_roles

        assert resolve_request_roles(db, db.get(Employee, "PLAIN")) == "employee"
    finally:
        db.close()
        engine.dispose()


def test_request_log_records_core_fields_and_echoes_request_id(app_client, caplog):
    client, _ = app_client
    caplog.set_level(logging.INFO)

    resp = client.get(
        "/api/employees",
        headers={**_auth_headers(), "X-Request-Id": "req-obs-0001"},
    )

    assert resp.status_code == 200, resp.text
    assert resp.headers.get("X-Request-Id") == "req-obs-0001"

    line = next(m for m in _obs_messages(caplog) if m.startswith("request "))
    assert "request_id=req-obs-0001" in line
    assert "method=GET" in line
    assert "path=/api/employees" in line
    assert "status=200" in line
    assert "duration_ms=" in line
    assert "user=E_OBS" in line
    assert "role=employee" in line


def test_request_without_incoming_id_generates_and_returns_one(app_client, caplog):
    client, _ = app_client
    caplog.set_level(logging.INFO)

    resp = client.get("/v1/health")

    assert resp.status_code == 200
    request_id = resp.headers.get("X-Request-Id", "")
    assert len(request_id) >= 8
    line = next(m for m in _obs_messages(caplog) if m.startswith("request "))
    assert f"request_id={request_id}" in line


def test_request_id_propagates_to_logs_emitted_inside_the_request(app_client, caplog):
    client, _ = app_client
    caplog.set_level(logging.INFO)

    resp = client.get(
        "/api/employees",
        headers={**_auth_headers(), "X-Request-Id": "req-obs-0003"},
    )
    assert resp.status_code == 200

    auth_records = [r for r in caplog.records if "Auth success" in r.getMessage()]
    assert auth_records, "缺少鉴权成功日志，无法验证 request_id 贯穿"
    assert all(r.request_id == "req-obs-0003" for r in auth_records)


def test_request_log_does_not_contain_authorization_token(app_client, caplog):
    client, _ = app_client
    caplog.set_level(logging.DEBUG)
    secret = "OBS_SECRET_TOKEN_DO_NOT_LOG"

    resp = client.get(
        "/api/employees",
        headers={"Authorization": f"Bearer {secret}", "X-Request-Id": "req-obs-0004"},
    )

    assert resp.status_code in (401, 403)
    assert secret not in caplog.text


# ─────────────────────────────────────────────────────────────
# 2. 慢查询
# ─────────────────────────────────────────────────────────────


def test_slow_query_logs_duration_and_sql_without_parameter_values(monkeypatch, caplog):
    monkeypatch.setattr(settings, "slow_query_threshold_ms", 0, raising=False)
    engine = create_engine("sqlite:///:memory:")
    observability.install_slow_query_logging(engine)
    caplog.set_level(logging.WARNING, logger=OBS_LOGGER)

    try:
        with engine.connect() as conn:
            conn.execute(
                text("SELECT :mobile AS mobile"),
                {"mobile": "13800138000"},
            )
    finally:
        engine.dispose()

    line = next(
        (m for m in _obs_messages(caplog) if m.startswith("slow_query ")),
        None,
    )
    assert line is not None, f"未记录慢查询：{caplog.text}"
    assert "duration_ms=" in line
    assert "SELECT" in line
    assert "mobile" in line
    assert "13800138000" not in caplog.text


def test_slow_query_sql_is_truncated(monkeypatch, caplog):
    monkeypatch.setattr(settings, "slow_query_threshold_ms", 0, raising=False)
    engine = create_engine("sqlite:///:memory:")
    observability.install_slow_query_logging(engine)
    caplog.set_level(logging.WARNING, logger=OBS_LOGGER)
    long_sql = "SELECT 1 AS " + ("x" * 1200)

    try:
        with engine.connect() as conn:
            conn.execute(text(long_sql))
    finally:
        engine.dispose()

    line = next(m for m in _obs_messages(caplog) if m.startswith("slow_query "))
    assert len(line) < 900, "慢查询 SQL 未截断"


# ─────────────────────────────────────────────────────────────
# 3. 后台任务 run_id
# ─────────────────────────────────────────────────────────────


def test_observed_job_sets_run_id_for_all_logs_inside_it(caplog):
    caplog.set_level(logging.INFO)

    @observability.observed_job("pytest-job")
    def work():
        logging.getLogger("backend.app.tests.job").info("job body log")
        return "ok"

    assert work() == "ok"

    obs_records = [r for r in caplog.records if r.name == OBS_LOGGER]
    assert any("job_start" in r.getMessage() for r in obs_records)
    assert any("job_done" in r.getMessage() for r in obs_records)

    run_ids = {r.run_id for r in obs_records}
    assert len(run_ids) == 1
    run_id = next(iter(run_ids))
    assert run_id.startswith("pytest-job-")

    body = next(r for r in caplog.records if r.getMessage() == "job body log")
    assert body.run_id == run_id


def test_notification_scheduler_run_once_gets_run_id(monkeypatch, caplog):
    from backend.app.services import notification_scheduler, review_delivery

    class _Query:
        def join(self, *args, **kwargs):
            return self

        def filter(self, *args, **kwargs):
            return self

        def all(self):
            return []

    class _Session:
        def query(self, *args, **kwargs):
            return _Query()

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(notification_scheduler, "get_sessionmaker", lambda: lambda: _Session())
    monkeypatch.setattr(notification_scheduler, "dispatch_pending", lambda db: 0)
    monkeypatch.setattr(review_delivery, "reminders", lambda db: None)
    monkeypatch.setattr(review_delivery, "dispatch", lambda db: None)
    caplog.set_level(logging.INFO)

    notification_scheduler.run_once()

    start = next(
        (r for r in caplog.records if "job_start" in r.getMessage()),
        None,
    )
    assert start is not None, "通知后台任务没有 run_id 日志"
    assert "job=notification" in start.getMessage()
    assert start.run_id.startswith("notification-")


# ─────────────────────────────────────────────────────────────
# 4. 错误上下文 + 脱敏
# ─────────────────────────────────────────────────────────────


def test_feishu_client_logs_outbound_attempt_without_secret(caplog):
    from backend.app.services.feishu_client import FeishuClient, FeishuError, MockTransport

    secret = "OBS_FEISHU_APP_SECRET"
    transport = MockTransport(
        {
            "POST /auth/v3/tenant_access_token/internal": [
                {
                    "json": {
                        "code": 0,
                        "tenant_access_token": "OBS_TENANT_TOKEN",
                        "expire": 7200,
                    }
                }
            ],
            "GET /contact/v3/departments/0/children": [
                {"status_code": 500, "json": {"code": 500, "msg": "boom"}}
            ],
        }
    )
    client = FeishuClient(
        app_id="cli_obs",
        app_secret=secret,
        transport=transport,
        max_retries=0,
    )
    try:
        with pytest.raises(FeishuError):
            client.fetch_departments()
    finally:
        client.close()

    line = next(
        (
            m
            for m in _obs_messages(caplog)
            if m.startswith("outbound target=feishu")
            and "path=/contact/v3/departments/0/children" in m
        ),
        None,
    )
    assert line is not None, f"缺少飞书出站日志：{caplog.text}"
    assert "status=500" in line
    assert "duration_ms=" in line
    assert "attempt=0" in line
    assert "retry=0" in line
    assert secret not in caplog.text
    assert "OBS_TENANT_TOKEN" not in caplog.text


def test_agent_client_logs_outbound_and_forwards_request_id(monkeypatch, caplog):
    from backend.app.services.review_service import AgentClient

    captured: dict[str, object] = {}

    class _FakeResponse:
        status_code = 200
        content = b'{"ok": true}'

        def raise_for_status(self):
            return None

        def json(self):
            return {"ok": True}

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json=None, headers=None):
            captured["url"] = url
            captured["headers"] = headers
            return _FakeResponse()

    monkeypatch.setattr("backend.app.services.review_service.httpx.Client", _FakeClient)
    caplog.set_level(logging.INFO)
    client = AgentClient(base_url="http://agent.local", secret="OBS_AGENT_SECRET")
    token = observability.request_id_var.set("req-out-001")
    try:
        client.draft({"x": 1})
    finally:
        observability.request_id_var.reset(token)

    headers = captured["headers"]
    assert headers["X-Request-Id"] == "req-out-001"
    line = next(
        (
            m
            for m in _obs_messages(caplog)
            if m.startswith("outbound target=agent-service")
            and "path=/v1/agent/draft" in m
        ),
        None,
    )
    assert line is not None, f"缺少后端→agent 出站日志：{caplog.text}"
    assert "status=200" in line
    assert "duration_ms=" in line
    assert "retry=0" in line
    assert "OBS_AGENT_SECRET" not in caplog.text


def test_unhandled_exception_includes_business_key_from_path(caplog):
    async def _boom(record_id: str):
        raise RuntimeError("boom")

    app.add_api_route(
        "/__obs_boom/{record_id}", _boom, methods=["GET"], include_in_schema=False
    )
    try:
        caplog.set_level(logging.ERROR)
        with TestClient(app, raise_server_exceptions=False) as client:
            resp = client.get(
                "/__obs_boom/REC_123",
                headers={"X-Request-Id": "req-obs-biz"},
            )

        assert resp.status_code == 500
        line = next(
            (
                r.getMessage()
                for r in caplog.records
                if "unhandled_exception" in r.getMessage()
            ),
            None,
        )
        assert line is not None
        assert "business_key=record_id=REC_123" in line
    finally:
        app.router.routes[:] = [
            route
            for route in app.router.routes
            if getattr(route, "path", None) != "/__obs_boom/{record_id}"
        ]


def test_unhandled_exception_logs_context_and_redacts_secrets(caplog):
    secret = "SUPER_SECRET_42"
    phone = "13800138000"

    async def _boom():
        raise RuntimeError(f"boom Authorization: Bearer {secret} mobile={phone}")

    app.add_api_route("/__obs_boom", _boom, methods=["GET"], include_in_schema=False)
    try:
        caplog.set_level(logging.ERROR)
        with TestClient(app, raise_server_exceptions=False) as client:
            resp = client.get(
                "/__obs_boom",
                headers={"X-Request-Id": "req-obs-boom"},
            )

        assert resp.status_code == 500
        assert resp.json().get("requestId") == "req-obs-boom"

        line = next(
            (r.getMessage() for r in caplog.records if "unhandled_exception" in r.getMessage()),
            None,
        )
        assert line is not None, "未处理异常没有日志"
        assert "request_id=req-obs-boom" in line
        assert "path=/__obs_boom" in line
        assert "status=500" in line
        assert "error_code=" in line
        assert secret not in line
        assert phone not in line
    finally:
        app.router.routes[:] = [
            route for route in app.router.routes if getattr(route, "path", None) != "/__obs_boom"
        ]


# ─────────────────────────────────────────────────────────────
# 7. 第三方 HTTP 库日志不得泄露 URL 里的凭据
#
# 2026-12-05 实测发现：百度网盘同步任务经 httpx 的 INFO 日志把完整
# ``access_token=121.xxx`` 写进后台日志。httpx/httpcore 在 INFO 级别会
# 原样打印请求 URL，覆盖并绕过了本模块的异常脱敏；本项目出站调用已有
# ``log_outbound``（只记 target/path/status/耗时），因此直接把这些库
# 压到 WARNING，避免凭据随 URL 进日志。
# ─────────────────────────────────────────────────────────────


def test_noisy_http_library_loggers_are_quieted():
    observability.configure_logging()

    for name in ("httpx", "httpcore", "urllib3"):
        level = logging.getLogger(name).level
        assert level >= logging.WARNING, f"{name} 级别过低（{level}），URL 里的 token 会进日志"
        assert not logging.getLogger(name).isEnabledFor(logging.INFO)


def test_httpx_info_request_log_with_token_is_suppressed(caplog):
    observability.configure_logging()
    caplog.set_level(logging.INFO)
    secret = "121.OBS_ACCESS_TOKEN_DO_NOT_LOG"

    logging.getLogger("httpx").info(
        "HTTP Request: GET https://pan.baidu.com/rest/2.0/xpan/file?access_token=%s",
        secret,
    )
    logging.getLogger("httpcore.connection").info(
        "connect_tcp.started host='pan.baidu.com' token=%s", secret
    )

    assert secret not in caplog.text


# ─────────────────────────────────────────────────────────────
# 8. 员工周报：提醒任务的 run_id 与员工提交的 request_id
# ─────────────────────────────────────────────────────────────


def test_weekly_reminder_job_logs_share_run_id(monkeypatch, caplog):
    """提醒后台任务：job 日志与轮次内业务日志共享同一个 run_id。"""
    from backend.app.services import weekly_report_reminder_scheduler as scheduler

    def _fake_due(config, current):
        logging.getLogger("backend.app.tests.reminder").info("reminder body log")
        return None

    # get_or_create_config 仍走真实实现（需要 weekly_report* 表），
    # 只把「是否到点」换成会写日志的假实现，验证 run_id 贯穿。
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(scheduler, "get_sessionmaker", lambda: session_factory)
    monkeypatch.setattr(scheduler, "due_reminder", _fake_due)
    caplog.set_level(logging.INFO)

    try:
        assert (
            scheduler.run_weekly_reminder(now=datetime(2026, 12, 11, 16, 0)) is None
        )
    finally:
        engine.dispose()

    obs_records = [r for r in caplog.records if r.name == OBS_LOGGER]
    start = next(r for r in obs_records if "job_start" in r.getMessage())
    done = next(r for r in obs_records if "job_done" in r.getMessage())
    assert "job=weekly-report-reminder" in start.getMessage()

    run_id = start.run_id
    assert run_id.startswith("weekly-report-reminder-")
    assert done.run_id == run_id

    body = next(r for r in caplog.records if r.getMessage() == "reminder body log")
    assert body.run_id == run_id


def test_employee_submit_log_has_request_id_and_no_content(app_client, caplog):
    """员工提交：入口日志带 request_id，且不出现正文/token/open_id。"""
    client, session = app_client
    department = Department(id="D_OBS", name="观测部", active=True)
    session.add(department)
    employee = session.get(Employee, "E_OBS")
    employee.department_id = department.id
    employee.feishu_open_id = "ou_TEST_ONLY_OPENID_DO_NOT_LOG"
    session.commit()
    publish_dept_config(
        session,
        department,
        publisher_id=None,
        report_type=REPORT_TYPE_EMPLOYEE,
    )
    session.commit()

    caplog.set_level(logging.INFO)
    token = _generate_token("E_OBS", "e_obs", 1)[0]
    resp = client.put(
        "/v1/employee/weekly-reports/my",
        json={
            "weekKey": "2026-W50",
            "formType": "text",
            "textContent": {
                "done": "OBS_REPORT_BODY_DONE_DO_NOT_LOG",
                "next": "OBS_REPORT_BODY_NEXT_DO_NOT_LOG",
            },
            "metrics": [],
            "items": [],
            "submit": True,
        },
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-Id": "req-obs-submit",
        },
    )
    assert resp.status_code == 200, resp.text

    line = next(
        m
        for m in _obs_messages(caplog)
        if m.startswith("request ")
        and "path=/v1/employee/weekly-reports/my" in m
    )
    assert "request_id=req-obs-submit" in line
    assert "method=PUT" in line
    assert "status=200" in line
    assert "user=E_OBS" in line

    assert token not in caplog.text
    assert "ou_TEST_ONLY_OPENID_DO_NOT_LOG" not in caplog.text
    assert "OBS_REPORT_BODY_DONE_DO_NOT_LOG" not in caplog.text
    assert "OBS_REPORT_BODY_NEXT_DO_NOT_LOG" not in caplog.text
