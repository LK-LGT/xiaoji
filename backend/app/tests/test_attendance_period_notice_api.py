"""周期提醒 / 月度核对 API（2026-12-14）。"""
from __future__ import annotations

from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.db import get_db
from backend.app.domain.attendance_period_models import (
    AttendanceMonthDispute,
    AttendanceMonthReconcile,
    AttendancePeriodNoticeLog,
)
from backend.app.domain.models import (
    Base,
    Department,
    Employee,
    EmployeeDepartment,
    HrDepartmentConfig,
    SystemAdmin,
)
from backend.app.main import app


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def org(db):
    db.add_all(
        [
            Department(id="D_HR", name="人力资源部", active=True),
            Department(id="D_BIZ", name="业务部", active=True),
        ]
    )
    db.flush()
    db.add_all(
        [
            Employee(
                id="E_HR",
                name="HR负责人",
                department_id="D_HR",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_ADMIN",
                name="系统管理员",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_EMP",
                name="普通员工",
                department_id="D_BIZ",
                employment_status="active",
                account_status="enabled",
            ),
        ]
    )
    db.flush()
    db.add(EmployeeDepartment(employee_id="E_HR", department_id="D_HR", is_primary=True))
    db.add(EmployeeDepartment(employee_id="E_EMP", department_id="D_BIZ", is_primary=True))
    db.add(HrDepartmentConfig(department_id="D_HR", active=True))
    db.add(SystemAdmin(employee_id="E_ADMIN", active=True))
    db.commit()


@pytest.fixture()
def client(db, org):
    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def auth(employee_id: str) -> dict[str, str]:
    from backend.app.routes.auth import _generate_token

    token, _refresh = _generate_token(employee_id, employee_id, 1)
    return {"Authorization": f"Bearer {token}"}


def test_hr_can_read_status(client):
    resp = client.get("/v1/attendance/period-notice/status", headers=auth("E_HR"))

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["enabled"] is False
    assert data["hour"] == 10
    assert data["weeklyWeekday"] == 0
    assert data["monthlyDay"] == 28


def test_employee_cannot_read_status(client):
    assert (
        client.get("/v1/attendance/period-notice/status", headers=auth("E_EMP")).status_code
        == 403
    )


def test_logs_filter_and_shape(client, db):
    db.add(
        AttendancePeriodNoticeLog(
            notice_type="weekly",
            period_key="2026-W47",
            period_start=date(2026, 11, 16),
            period_end=date(2026, 11, 22),
            employee_id="E_EMP",
            status="sent",
            attempts=1,
            sent_at=datetime(2026, 11, 23, 2, 0),
            summary={"absent_days": 2, "total_days": 7},
        )
    )
    db.commit()

    resp = client.get(
        "/v1/attendance/period-notice/logs",
        params={"noticeType": "weekly", "periodKey": "2026-W47"},
        headers=auth("E_HR"),
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] == 1
    item = data["items"][0]
    assert item["employeeName"] == "普通员工"
    assert item["periodKey"] == "2026-W47"
    assert item["absentDays"] == 2
    assert item["sentAt"] == "2026-11-23T10:00:00"
    assert "feishuOpenId" not in item


def test_logs_reject_bad_type_and_period(client):
    assert (
        client.get(
            "/v1/attendance/period-notice/logs",
            params={"noticeType": "daily"},
            headers=auth("E_HR"),
        ).status_code
        == 400
    )
    assert (
        client.get(
            "/v1/attendance/period-notice/logs",
            params={"periodKey": "2026-13"},
            headers=auth("E_HR"),
        ).status_code
        == 400
    )


def test_reconcile_summary_and_items(client, db):
    db.add_all(
        [
            AttendanceMonthReconcile(employee_id="E_EMP", period_key="2026-11", status="confirmed"),
            AttendanceMonthDispute(
                employee_id="E_EMP",
                period_key="2026-11",
                work_date=date(2026, 11, 3),
                reason="rest",
                source="chat",
            ),
        ]
    )
    db.commit()

    resp = client.get(
        "/v1/attendance/reconcile",
        params={"periodKey": "2026-11"},
        headers=auth("E_HR"),
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["summary"]["confirmed"] == 1
    assert data["items"][0]["employeeName"] == "普通员工"
    assert data["items"][0]["departmentName"] == "业务部"


def test_reconcile_manual_lock(client, db):
    db.add(AttendanceMonthReconcile(employee_id="E_EMP", period_key="2026-11", status="pending"))
    db.commit()

    resp = client.post(
        "/v1/attendance/reconcile/lock",
        json={"periodKey": "2026-11"},
        headers=auth("E_HR"),
    )

    assert resp.status_code == 200
    assert resp.json()["data"]["locked"] == 1
    db.expire_all()
    assert db.query(AttendanceMonthReconcile).one().status == "locked"


def test_employee_cannot_lock(client):
    resp = client.post(
        "/v1/attendance/reconcile/lock",
        json={"periodKey": "2026-11"},
        headers=auth("E_EMP"),
    )
    assert resp.status_code == 403


def test_disputes_list(client, db):
    db.add(
        AttendanceMonthDispute(
            employee_id="E_EMP",
            period_key="2026-11",
            work_date=date(2026, 11, 7),
            reason="forgot",
            note="7 号我忘了打卡",
            source="chat",
        )
    )
    db.commit()

    resp = client.get(
        "/v1/attendance/reconcile/disputes",
        params={"periodKey": "2026-11", "status": "pending"},
        headers=auth("E_HR"),
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] == 1
    assert data["items"][0]["workDate"] == "2026-11-07"
    assert data["items"][0]["source"] == "chat"


def test_reconcile_manual_remind_uses_configured_client(client, db, monkeypatch):
    """手动催办必须走 _build_client（曾直接 FeishuClient()，缺参数必 500）。"""
    from backend.app.routes.v1 import attendance as attendance_routes

    employee = db.get(Employee, "E_EMP")
    employee.feishu_open_id = "ou_emp"
    db.add(
        AttendanceMonthReconcile(
            employee_id="E_EMP", period_key="2026-11", status="pending"
        )
    )
    db.commit()

    class FakeClient:
        def __init__(self) -> None:
            self.sent: list[tuple[str, object]] = []

        def send_card_message(self, open_id, card):
            self.sent.append((open_id, card))
            return {"message_id": "m1"}

    fake = FakeClient()
    monkeypatch.setattr(attendance_routes, "_build_client", lambda: fake)

    resp = client.post(
        "/v1/attendance/reconcile/remind",
        json={"periodKey": "2026-11"},
        headers=auth("E_HR"),
    )

    assert resp.status_code == 200
    assert resp.json()["data"]["sent"] == 1
    assert fake.sent[0][0] == "ou_emp"
