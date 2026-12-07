"""工作台「考勤记录」可见范围测试（需求 2026-12-07）。

覆盖：
- 普通员工：仅本人；
- 主管（仅汇报线，不是部门负责人）：本人 + 汇报线全链下属；
- 部门负责人：所管理部门成员；
- HR / 管理员：全部在职员工；
- 越权按 employee_id 过滤 → 403；
- 时间区间过滤与分页。
"""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.core.db import get_db
from backend.app.domain.models import (
    AttendanceRecord,
    Base,
    Department,
    Employee,
    EmployeeDepartment,
    HrDepartmentConfig,
    SystemAdmin,
)
from backend.app.main import app

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def org(db):
    """最小组织：HR、管理员、部门负责人、主管、员工、外部门员工。

    汇报线：E_LEADER → E_EMP1 → E_EMP2（二层，用于验证闭包）。
    E_SOLO 与主管同部门但没有汇报关系。
    """
    for dept in (
        Department(id="D_HR", name="人力资源部", active=True),
        Department(id="D_BIZ", name="业务部", active=True, leader_id="E_LEADER"),
        Department(id="D_OTHER", name="其他部门", active=True),
    ):
        db.add(dept)
    db.flush()

    people = [
        Employee(id="E_HR", name="HR负责人", department_id="D_HR"),
        Employee(id="E_ADMIN", name="系统管理员"),
        Employee(id="E_LEADER", name="部门负责人", department_id="D_BIZ"),
        Employee(
            id="E_EMP1", name="主管甲", department_id="D_BIZ", manager_id="E_LEADER"
        ),
        Employee(
            id="E_EMP2", name="员工乙", department_id="D_BIZ", manager_id="E_EMP1"
        ),
        Employee(id="E_SOLO", name="员工丙", department_id="D_BIZ"),
        Employee(id="E_OTHER", name="外部门员工", department_id="D_OTHER"),
    ]
    for person in people:
        person.employment_status = "active"
        person.account_status = "enabled"
        db.add(person)
    db.flush()

    for emp_id, dept_id in (
        ("E_HR", "D_HR"),
        ("E_LEADER", "D_BIZ"),
        ("E_EMP1", "D_BIZ"),
        ("E_EMP2", "D_BIZ"),
        ("E_SOLO", "D_BIZ"),
        ("E_OTHER", "D_OTHER"),
    ):
        db.add(
            EmployeeDepartment(employee_id=emp_id, department_id=dept_id, is_primary=True)
        )
    db.add(HrDepartmentConfig(department_id="D_HR", active=True))
    db.add(SystemAdmin(employee_id="E_ADMIN", active=True))
    db.flush()

    for emp_id in ("E_HR", "E_LEADER", "E_EMP1", "E_EMP2", "E_SOLO", "E_OTHER"):
        db.add(
            AttendanceRecord(
                employee_id=emp_id,
                work_date=date(2026, 11, 10),
                shift_seq=0,
                task_shift_type=0,
                check_in_result="Normal",
                check_out_result="Normal",
                anomaly_types=[],
            )
        )
    db.flush()
    return db


@pytest.fixture()
def client(org):
    def override_get_db():
        yield org

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def auth(employee_id: str) -> dict[str, str]:
    from backend.app.routes.auth import _generate_token

    token, _refresh = _generate_token(employee_id, employee_id, 1)
    return {"Authorization": f"Bearer {token}"}


DATE_PARAMS = {"start_date": "2026-11-01", "end_date": "2026-11-30"}


def _ids(resp) -> set[str]:
    return {item["employee_id"] for item in resp.json()["data"]["records"]}


# ---------------------------------------------------------------------------
# 角色可见范围
# ---------------------------------------------------------------------------


def test_plain_employee_sees_only_self(client):
    resp = client.get(
        "/v1/attendance/visible-records",
        params=DATE_PARAMS,
        headers=auth("E_SOLO"),
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["scope"] == "self"
    assert data["scope_label"] == "仅本人"
    assert [item["id"] for item in data["employees"]] == ["E_SOLO"]
    assert _ids(resp) == {"E_SOLO"}


def test_manager_sees_reporting_line_closure(client):
    """主管只看汇报线（含间接下属），不看同部门无汇报关系的人。"""
    resp = client.get(
        "/v1/attendance/visible-records",
        params=DATE_PARAMS,
        headers=auth("E_EMP1"),
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["scope"] == "team"
    assert {item["id"] for item in data["employees"]} == {"E_EMP1", "E_EMP2"}
    assert _ids(resp) == {"E_EMP1", "E_EMP2"}


def test_department_leader_sees_department_members(client):
    resp = client.get(
        "/v1/attendance/visible-records",
        params=DATE_PARAMS,
        headers=auth("E_LEADER"),
    )
    assert resp.status_code == 200
    assert _ids(resp) == {"E_LEADER", "E_EMP1", "E_EMP2", "E_SOLO"}


def test_hr_sees_all_active_employees(client):
    resp = client.get(
        "/v1/attendance/visible-records",
        params=DATE_PARAMS,
        headers=auth("E_HR"),
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["scope"] == "all"
    assert data["can_view_all"] is True
    assert _ids(resp) == {
        "E_HR",
        "E_LEADER",
        "E_EMP1",
        "E_EMP2",
        "E_SOLO",
        "E_OTHER",
    }


def test_admin_sees_all_active_employees(client):
    resp = client.get(
        "/v1/attendance/visible-records",
        params=DATE_PARAMS,
        headers=auth("E_ADMIN"),
    )
    assert resp.status_code == 200
    assert _ids(resp) == {
        "E_HR",
        "E_LEADER",
        "E_EMP1",
        "E_EMP2",
        "E_SOLO",
        "E_OTHER",
    }


# ---------------------------------------------------------------------------
# 越权与参数
# ---------------------------------------------------------------------------


def test_employee_filtering_outsider_is_forbidden(client):
    resp = client.get(
        "/v1/attendance/visible-records",
        params={**DATE_PARAMS, "employee_id": "E_OTHER"},
        headers=auth("E_SOLO"),
    )
    assert resp.status_code == 403


def test_manager_filtering_outside_scope_is_forbidden(client):
    resp = client.get(
        "/v1/attendance/visible-records",
        params={**DATE_PARAMS, "employee_id": "E_OTHER"},
        headers=auth("E_LEADER"),
    )
    assert resp.status_code == 403


def test_filter_within_scope_returns_one_employee(client):
    resp = client.get(
        "/v1/attendance/visible-records",
        params={**DATE_PARAMS, "employee_id": "E_EMP2"},
        headers=auth("E_LEADER"),
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert _ids(resp) == {"E_EMP2"}
    target = next(item for item in data["employees"] if item["id"] == "E_EMP2")
    assert target["name"] == "员工乙"
    assert data["records"][0]["employee_name"] == "员工乙"
    assert data["records"][0]["department_name"] == "业务部"


def test_date_range_and_pagination(client):
    resp = client.get(
        "/v1/attendance/visible-records",
        params={
            "start_date": "2026-11-01",
            "end_date": "2026-11-30",
            "page": 1,
            "page_size": 2,
        },
        headers=auth("E_HR"),
    )
    data = resp.json()["data"]
    assert data["total"] == 6
    assert len(data["records"]) == 2
    assert data["page"] == 1
    assert data["page_size"] == 2

    outside = client.get(
        "/v1/attendance/visible-records",
        params={"start_date": "2026-10-01", "end_date": "2026-10-31"},
        headers=auth("E_HR"),
    )
    assert outside.json()["data"]["total"] == 0


def test_invalid_range_is_rejected(client):
    resp = client.get(
        "/v1/attendance/visible-records",
        params={"start_date": "2026-11-30", "end_date": "2026-11-01"},
        headers=auth("E_HR"),
    )
    assert resp.status_code == 400
