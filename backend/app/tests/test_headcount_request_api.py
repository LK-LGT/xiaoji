"""增员需求模块 API 测试：权限、范围、审批流程与参数校验。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.db import get_db
from backend.app.domain.models import (
    Base,
    Department,
    Employee,
    HrDepartmentConfig,
    SystemAdmin,
)
from backend.app.domain.notification_models import Notification
from backend.app.main import app
from backend.app.routes.auth import ROLE_UI_PERMISSIONS, _generate_token

BASE = "/v1/headcount-requests"


def _headers(employee_id: str) -> dict:
    token, _ = _generate_token(employee_id, employee_id, 1)
    return {"Authorization": f"Bearer {token}"}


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
def client(db):
    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def org(db):
    db.add_all(
        [
            Department(id="D_HR", name="人事行政部", active=True),
            Department(id="D_BIZ", name="AI技术部", active=True, leader_id="E_LEADER"),
            Department(id="D_SUB", name="膳食组", active=True, parent_id="D_BIZ"),
            Department(id="D_OTHER", name="其他部门", active=True),
        ]
    )
    db.add_all(
        [
            Employee(id="E_HR", name="人事专员", department_id="D_HR"),
            Employee(id="E_ADMIN", name="系统管理员"),
            Employee(id="E_LEADER", name="部门负责人", department_id="D_BIZ"),
            Employee(id="E_EMP", name="普通员工", department_id="D_BIZ"),
            Employee(id="E_OTHER", name="其他员工", department_id="D_OTHER"),
        ]
    )
    db.flush()
    db.add(HrDepartmentConfig(department_id="D_HR", active=True))
    db.add(SystemAdmin(employee_id="E_ADMIN", active=True))
    db.commit()
    return db


def _create_payload(dept_id: str = "D_BIZ", **overrides) -> dict:
    payload = {
        "departmentId": dept_id,
        "position": "视频剪辑",
        "headcount": 2,
        "reason": "业务量增长，需要补充人手",
        "requirements": "有短视频剪辑经验",
        "expectedOn": "2027-01-10",
        "priority": "urgent",
    }
    payload.update(overrides)
    return payload


def test_only_hr_and_admin_have_headcount_access(client, org):
    assert "system:headcount-request:view" in ROLE_UI_PERMISSIONS["hr"]
    assert "system:headcount-request:view" in ROLE_UI_PERMISSIONS["admin"]
    for role in ("employee", "manager", "department_leader"):
        assert "system:headcount-request:view" not in ROLE_UI_PERMISSIONS.get(role, [])
        assert all("headcount-request" not in item for item in ROLE_UI_PERMISSIONS.get(role, []))

    for employee_id in ("E_EMP", "E_LEADER"):
        headers = _headers(employee_id)
        assert client.get(BASE, headers=headers).status_code == 403
        assert client.post(BASE, json=_create_payload(), headers=headers).status_code == 403
        assert client.get(f"{BASE}/options", headers=headers).status_code == 403


def test_hr_options_and_submit_approval_flow(client, org):
    hr_options = client.get(f"{BASE}/options", headers=_headers("E_HR")).json()["data"]
    assert {item["id"] for item in hr_options["departments"]} == {
        "D_HR",
        "D_BIZ",
        "D_SUB",
        "D_OTHER",
    }
    assert hr_options["canSubmit"] is True
    assert hr_options["canApprove"] is True

    created = client.post(BASE, json=_create_payload("D_SUB"), headers=_headers("E_HR"))
    assert created.status_code == 200
    row = created.json()["data"]
    assert row["status"] == "pending"
    assert row["requestNo"].startswith("HC-")
    assert row["departmentName"] == "膳食组"
    assert row["applicantName"] == "人事专员"
    assert row["canApprove"] is True
    assert row["canCancel"] is True
    assert [item["action"] for item in row["approvals"]] == ["submitted"]

    listing = client.get(BASE, params={"status": "pending"}, headers=_headers("E_HR"))
    assert listing.status_code == 200
    assert listing.json()["data"]["total"] == 1
    assert listing.json()["data"]["records"][0]["canApprove"] is True

    approved = client.post(
        f"{BASE}/{row['id']}/approve",
        json={"comment": "同意，尽快安排面试"},
        headers=_headers("E_ADMIN"),
    )
    assert approved.status_code == 200
    detail = approved.json()["data"]
    assert detail["status"] == "approved"
    assert detail["decidedByName"] == "系统管理员"
    assert [item["action"] for item in detail["approvals"]] == ["submitted", "approved"]
    assert detail["approvals"][-1]["comment"] == "同意，尽快安排面试"

    # 已处理不能重复审批，也不能撤销
    assert client.post(f"{BASE}/{row['id']}/approve", json={}, headers=_headers("E_HR")).status_code == 400
    assert client.post(f"{BASE}/{row['id']}/reject", json={"comment": "x"}, headers=_headers("E_HR")).status_code == 400
    assert client.post(f"{BASE}/{row['id']}/cancel", headers=_headers("E_HR")).status_code == 400


def test_reject_requires_comment_and_cancel_flow(client, org):
    created = client.post(BASE, json=_create_payload(), headers=_headers("E_HR"))
    row = created.json()["data"]

    # 驳回必须填写原因
    no_comment = client.post(f"{BASE}/{row['id']}/reject", json={}, headers=_headers("E_ADMIN"))
    assert no_comment.status_code == 400
    rejected = client.post(
        f"{BASE}/{row['id']}/reject",
        json={"comment": "编制已满"},
        headers=_headers("E_ADMIN"),
    )
    assert rejected.status_code == 200
    assert rejected.json()["data"]["status"] == "rejected"

    # 申请人可撤销自己待审批的申请
    hr_created = client.post(BASE, json=_create_payload("D_HR"), headers=_headers("E_HR"))
    cancelled = client.post(
        f"{BASE}/{hr_created.json()['data']['id']}/cancel", headers=_headers("E_HR")
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["data"]["status"] == "cancelled"
    assert client.get(
        f"{BASE}/{hr_created.json()['data']['id']}", headers=_headers("E_ADMIN")
    ).json()["data"]["approvals"][-1]["action"] == "cancelled"


def test_create_validation_and_detail_not_found(client, org):
    bad_dept = client.post(
        BASE, json=_create_payload("D_MISSING"), headers=_headers("E_HR")
    )
    assert bad_dept.status_code == 400
    assert (
        client.post(BASE, json=_create_payload(headcount=0), headers=_headers("E_HR")).status_code
        == 422
    )
    assert (
        client.post(BASE, json=_create_payload(priority="high"), headers=_headers("E_HR")).status_code
        == 400
    )
    assert client.get(f"{BASE}/not-exist", headers=_headers("E_HR")).status_code == 404
    assert client.get(BASE, params={"status": "unknown"}, headers=_headers("E_HR")).status_code == 400


def test_admin_can_submit_and_approve(client, org):
    created = client.post(
        BASE, json=_create_payload("D_OTHER"), headers=_headers("E_ADMIN")
    )
    assert created.status_code == 200
    row = created.json()["data"]
    approved = client.post(
        f"{BASE}/{row['id']}/approve", json={}, headers=_headers("E_ADMIN")
    )
    assert approved.status_code == 200
    assert approved.json()["data"]["status"] == "approved"


def test_message_summary_badges_for_todo_and_approval_center(client, org):
    org.add(Notification(
        id="N_TODO", employee_id="E_EMP", scene="T1", period="P", dedup_key="todo-1",
        title="待办事项", content="请处理", message_type="TODO", route="/employee/day-plans",
    ))
    org.commit()

    employee_summary = client.get("/v1/messages/summary", headers=_headers("E_EMP")).json()["data"]
    assert employee_summary["menuBadges"]["/system/todo"] == 1
    assert "/system/approval-center" not in employee_summary["menuBadges"]

    created = client.post(BASE, json=_create_payload(), headers=_headers("E_HR"))
    assert created.status_code == 200
    hr_summary = client.get("/v1/messages/summary", headers=_headers("E_HR")).json()["data"]
    assert hr_summary["menuBadges"]["/system/approval-center"] == 1

    request_id = created.json()["data"]["id"]
    assert client.post(f"{BASE}/{request_id}/approve", json={}, headers=_headers("E_HR")).status_code == 200
    after_approval = client.get("/v1/messages/summary", headers=_headers("E_HR")).json()["data"]
    assert "/system/approval-center" not in after_approval["menuBadges"]
