"""🔴 **工作日规则写操作的越权回归**（2026-12-03，P0-4）。

⚠️ **本文件锁住的缺陷**
------------------------------------------------------------------
``POST / PUT / DELETE /v1/system/workday-rules`` 原先只依赖 router 级的
「已登录」（``routes/v1/system.py:23``），任意员工都能改全公司的工作日规则：

- 把某天改成 ``HOLIDAY`` ⇒ 当天打卡不再算异常；
- 把周末改成 ``WORKDAY`` ⇒ 凭空多出一天应出勤；
- 改 ``forceReport`` ⇒ 周期截断与评分口径全变。

⇒ 新口径：写操作必须 ``MANAGE_SYSTEM_CONFIG``（HR / 管理员），
读接口不设闸（员工侧要看「今天算不算工作日」）。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.db import get_db
from backend.app.domain.models import Base, Department, Employee, HrDepartmentConfig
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
        ]
    )
    db.add_all(
        [
            Employee(id="E_HR", name="HR", department_id="D_HR",
                     employment_status="active", account_status="enabled", token_version=1),
            Employee(id="E_A_LEAD", name="A 负责人", department_id="D_A",
                     employment_status="active", account_status="enabled", token_version=1),
            Employee(id="E_EMP", name="员工", department_id="D_A", manager_id="E_A_LEAD",
                     employment_status="active", account_status="enabled", token_version=1),
        ]
    )
    db.add(HrDepartmentConfig(department_id="D_HR", active=True))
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


def _create(client, employee_id: str, rule_date: str = "2026-12-05"):
    return client.post(
        "/v1/system/workday-rules",
        json={"ruleDate": rule_date, "ruleType": "HOLIDAY", "forceReport": False},
        headers=_headers(employee_id),
    )


def test_普通员工不能新增工作日规则(client, org):
    assert _create(client, "E_EMP").status_code == 403


def test_部门负责人不能新增工作日规则(client, org):
    assert _create(client, "E_A_LEAD").status_code == 403


def test_普通员工不能修改工作日规则(client, org):
    resp = client.put(
        "/v1/system/workday-rules/not-exists",
        json={"description": "改一下"},
        headers=_headers("E_EMP"),
    )
    assert resp.status_code == 403, resp.text


def test_普通员工不能删除工作日规则(client, org):
    resp = client.delete("/v1/system/workday-rules/not-exists", headers=_headers("E_EMP"))
    assert resp.status_code == 403, resp.text


def test_HR可以新增工作日规则(client, org):
    resp = _create(client, "E_HR")
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["ruleType"] == "HOLIDAY"


def test_读接口对普通员工开放(client, org):
    resp = client.get("/v1/system/workday-rules?startDate=2026-12-01&endDate=2026-12-31",
                      headers=_headers("E_EMP"))
    assert resp.status_code == 200, resp.text
