"""考勤异常提醒 API（2026-12-11）。"""
from __future__ import annotations

from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.db import get_db
from backend.app.domain.attendance_notice_models import AttendanceAnomalyNoticeLog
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
    resp = client.get("/v1/attendance/anomaly-notice/status", headers=auth("E_HR"))

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["hour"] == 10
    assert data["enabled"] is False
    assert "lastSummary" in data


def test_employee_cannot_read_status(client):
    resp = client.get("/v1/attendance/anomaly-notice/status", headers=auth("E_EMP"))

    assert resp.status_code == 403


def test_hr_can_filter_logs_and_sees_department(client, db):
    db.add(
        AttendanceAnomalyNoticeLog(
            work_date=date(2026, 12, 10),
            employee_id="E_EMP",
            status="sent",
            attempts=1,
            anomaly_detail=[
                {
                    "shiftSeq": 0,
                    "taskShiftType": 0,
                    "shift": "09:00-18:00",
                    "types": ["late"],
                }
            ],
        )
    )
    db.commit()

    resp = client.get(
        "/v1/attendance/anomaly-notice/logs",
        params={"workDate": "2026-12-10", "status": "sent"},
        headers=auth("E_HR"),
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] == 1
    item = data["items"][0]
    assert item["employeeName"] == "普通员工"
    assert item["departmentName"] == "业务部"
    assert item["anomalyDetail"][0]["types"] == ["late"]
    assert "feishu_open_id" not in item


def test_logs_sent_at_is_business_local(client, db):
    db.add(
        AttendanceAnomalyNoticeLog(
            work_date=date(2026, 12, 10),
            employee_id="E_EMP",
            status="sent",
            attempts=1,
            sent_at=datetime(2026, 12, 10, 2, 0),
            anomaly_detail=[],
        )
    )
    db.commit()

    resp = client.get(
        "/v1/attendance/anomaly-notice/logs",
        headers=auth("E_HR"),
    )

    assert resp.status_code == 200
    assert resp.json()["data"]["items"][0]["sentAt"] == "2026-12-10T10:00:00"


def test_employee_cannot_read_logs(client):
    resp = client.get("/v1/attendance/anomaly-notice/logs", headers=auth("E_EMP"))

    assert resp.status_code == 403


def test_invalid_status_is_400(client):
    resp = client.get(
        "/v1/attendance/anomaly-notice/logs",
        params={"status": "unknown"},
        headers=auth("E_HR"),
    )

    assert resp.status_code == 400


def test_logs_pagination(client, db):
    for day in (8, 9, 10):
        db.add(
            AttendanceAnomalyNoticeLog(
                work_date=date(2026, 12, day),
                employee_id="E_EMP",
                status="sent",
                attempts=1,
                anomaly_detail=[],
            )
        )
    db.commit()

    resp = client.get(
        "/v1/attendance/anomaly-notice/logs",
        params={"page": 1, "pageSize": 2},
        headers=auth("E_HR"),
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] == 3
    assert len(data["items"]) == 2
    assert data["page"] == 1
    assert data["pageSize"] == 2
