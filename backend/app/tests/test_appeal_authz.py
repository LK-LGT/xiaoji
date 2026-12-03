"""🔴 **申诉受理 / 裁决的越权回归**（2026-12-03）。

⚠️ **本文件锁住的缺陷（P0）**
------------------------------------------------------------------
``routes/department.py`` 的 ``accept_department_appeal`` /
``resolve_department_appeal`` 原先只校验「已登录」+「状态合法」：

- 不校验**申诉归属**（是不是我管的人）；
- 不校验**角色**（部门负责人 / 直属主管 / HR）；
- 不禁止**自己受理自己的申诉**；
- ``GET /appeals/{id}`` 与 ``/package`` 对任意登录用户开放
  ⇒ 任意员工可枚举 ``appeal_id`` 读取他人申诉理由与证据包，
  并伪造「受理人 / 裁决人 / 裁决结论」——HR 与员工看到的是**假结论**。

⚠️ **口径**
- 读：本人 / 直属主管 / 部门负责人（管理范围）/ HR；
- 写：同上但**排除本人**（自己不能受理自己的申诉）。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.db import get_db
from backend.app.domain.models import (
    Appeal,
    AssessmentRecord,
    AssessmentTask,
    Base,
    Department,
    Employee,
    HrDepartmentConfig,
)
from backend.app.main import app
from backend.app.routes.auth import _generate_token


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def org(db):
    db.add_all(
        [
            Department(id="D_HR", name="人事行政部", parent_id=None, active=True),
            Department(id="D_A", name="A 部门", parent_id=None, leader_id="E_A_LEAD", active=True),
            Department(id="D_B", name="B 部门", parent_id=None, leader_id="E_B_LEAD", active=True),
        ]
    )
    db.add_all(
        [
            Employee(id="E_HR", name="HR", department_id="D_HR",
                     employment_status="active", account_status="enabled", token_version=1),
            Employee(id="E_A_LEAD", name="A 负责人", department_id="D_A",
                     employment_status="active", account_status="enabled", token_version=1),
            Employee(id="E_A_EMP", name="员工甲", department_id="D_A", manager_id="E_A_LEAD",
                     employment_status="active", account_status="enabled", token_version=1),
            Employee(id="E_A_PEER", name="同部门同事", department_id="D_A", manager_id="E_A_LEAD",
                     employment_status="active", account_status="enabled", token_version=1),
            Employee(id="E_B_LEAD", name="B 负责人", department_id="D_B",
                     employment_status="active", account_status="enabled", token_version=1),
        ]
    )
    db.add(HrDepartmentConfig(department_id="D_HR", active=True))
    db.add(AssessmentTask(id="T1", name="2026-11 考核", period="202611"))
    db.add(AssessmentRecord(id="R1", task_id="T1", employee_id="E_A_EMP", status="appealing"))
    db.add(
        Appeal(
            id="A1",
            record_id="R1",
            reason="我认为 B 项评分偏低",
            status="submitted",
        )
    )
    db.commit()


@pytest.fixture()
def client(db):
    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.pop(get_db, None)


def _headers(employee_id: str) -> dict:
    token, _ = _generate_token(employee_id, "u", 1)
    return {"Authorization": f"Bearer {token}"}


def _accept(client, employee_id: str):
    return client.post("/v1/department/appeals/A1/accept", json={}, headers=_headers(employee_id))


def _resolve(client, employee_id: str):
    return client.post(
        "/v1/department/appeals/A1/resolve",
        json={"comment": "维持原判"},
        headers=_headers(employee_id),
    )


# ---------------------------------------------------------------------------
# 1. 写：受理
# ---------------------------------------------------------------------------


def test_同部门普通同事不能受理他人申诉(client, org):
    resp = _accept(client, "E_A_PEER")
    assert resp.status_code == 403, resp.text


def test_外部门负责人不能受理申诉(client, org):
    resp = _accept(client, "E_B_LEAD")
    assert resp.status_code == 403, resp.text


def test_申诉人不能受理自己的申诉(client, org):
    resp = _accept(client, "E_A_EMP")
    assert resp.status_code == 403, resp.text


def test_本部门负责人可以受理申诉(client, org, db):
    resp = _accept(client, "E_A_LEAD")
    assert resp.status_code == 200, resp.text
    db.expire_all()
    row = db.get(Appeal, "A1")
    assert row.status == "accepted"
    assert row.acceptor_id == "E_A_LEAD"


# ---------------------------------------------------------------------------
# 2. 写：裁决
# ---------------------------------------------------------------------------


def test_外部门负责人不能裁决申诉(client, org):
    resp = _resolve(client, "E_B_LEAD")
    assert resp.status_code == 403, resp.text


def test_申诉人不能裁决自己的申诉(client, org):
    resp = _resolve(client, "E_A_EMP")
    assert resp.status_code == 403, resp.text


def test_HR可以裁决申诉(client, org, db):
    resp = _resolve(client, "E_HR")
    assert resp.status_code == 200, resp.text
    db.expire_all()
    row = db.get(Appeal, "A1")
    assert row.status == "resolved"
    assert row.reviewer_id == "E_HR"
    assert row.conclusion == "维持原判"


def test_状态非法仍然返回422(client, org, db):
    """权限通过后，状态机校验不能被顺手改坏。"""
    row = db.get(Appeal, "A1")
    row.status = "resolved"
    db.commit()

    resp = _accept(client, "E_A_LEAD")
    assert resp.status_code == 422, resp.text


# ---------------------------------------------------------------------------
# 3. 读：详情与证据包同样不能裸奔
# ---------------------------------------------------------------------------


def test_外部门员工不能读取他人申诉详情(client, org):
    resp = client.get("/v1/department/appeals/A1", headers=_headers("E_B_LEAD"))
    assert resp.status_code == 403, resp.text


def test_本人可以读取自己的申诉详情(client, org):
    resp = client.get("/v1/department/appeals/A1", headers=_headers("E_A_EMP"))
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["reason"] == "我认为 B 项评分偏低"


def test_本部门负责人可以读取申诉证据包(client, org):
    resp = client.get("/v1/department/appeals/A1/package", headers=_headers("E_A_LEAD"))
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["appealId"] == "A1"


def test_外部门负责人不能读取申诉证据包(client, org):
    resp = client.get("/v1/department/appeals/A1/package", headers=_headers("E_B_LEAD"))
    assert resp.status_code == 403, resp.text
