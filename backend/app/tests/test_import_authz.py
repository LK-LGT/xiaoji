"""🔴 **CSV 导入端点的越权与数据校验回归**（2026-12-03）。

⚠️ **本文件锁住的缺陷（P0，可直接提权到 HR）**
------------------------------------------------------------------
``routes/import_data.py`` 原先只有路由级 ``Depends(get_current_user)``：

- ``POST /v1/import/employees-csv`` 按**客户端给的 id** 覆盖任意员工的
  ``department_id / position / manager_id / employment_status``；
- HR 身份是「所属部门命中启用中的 ``HrDepartmentConfig``」推导出来的，
  而部门列表 ``/v1/system/orgs`` 对全员开放
  ⇒ 普通员工先读 HR 部门 id，再把自己导入进 HR 部门
  ⇒ 获得 ``VIEW_ALL_SCORES / MANAGE_EMPLOYEES / CONFIRM_RATING``；
- 改 ``manager_id`` 还能凭空获得「直属下属」视角。

该端点还允许写入**不存在的部门/主管**、**任意在职状态字符串**，
把脏数据直接灌进组织树（权限推导、考勤、板块判定全部依赖它）。

⚠️ **断言策略**
每条都**同时**断言「无权时被拒」+「有权时能过」，
确保测的是权限差异，而不是端点坏了。
"""

from __future__ import annotations

import io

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
            Employee(
                id="E_HR", name="HR", department_id="D_HR",
                employment_status="active", account_status="enabled", token_version=1,
            ),
            Employee(
                id="E_A_LEAD", name="A 负责人", department_id="D_A",
                employment_status="active", account_status="enabled", token_version=1,
            ),
            Employee(
                id="E_A_EMP", name="员工甲", department_id="D_A", manager_id="E_A_LEAD",
                employment_status="active", account_status="enabled", token_version=1,
            ),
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


def _csv(rows: list[str]) -> dict:
    header = "id,name,email,department_id,position,manager_id,employment_status"
    body = "\n".join([header, *rows])
    return {"file": ("employees.csv", io.BytesIO(body.encode("utf-8")), "text/csv")}


def _dept_csv(rows: list[str]) -> dict:
    header = "id,name,parent_id,leader_id,active"
    body = "\n".join([header, *rows])
    return {"file": ("departments.csv", io.BytesIO(body.encode("utf-8")), "text/csv")}


# ---------------------------------------------------------------------------
# 1. 权限：普通员工不能导入，HR 可以
# ---------------------------------------------------------------------------


def test_普通员工不能导入员工(client, org):
    resp = client.post(
        "/v1/import/employees-csv",
        files=_csv(["E_A_EMP,员工甲,a@x.com,D_HR,员工,E_A_LEAD,active"]),
        headers=_headers("E_A_EMP"),
    )
    assert resp.status_code == 403, resp.text


def test_普通员工不能导入部门(client, org):
    resp = client.post(
        "/v1/import/departments-csv",
        files=_dept_csv(["D_X,新部门,,,true"]),
        headers=_headers("E_A_EMP"),
    )
    assert resp.status_code == 403, resp.text


def test_部门负责人也不能导入员工(client, org):
    """导入是「员工管理」动作，部门负责人不在授权范围内。"""
    resp = client.post(
        "/v1/import/employees-csv",
        files=_csv(["E_A_EMP,员工甲,a@x.com,D_A,员工,E_A_LEAD,active"]),
        headers=_headers("E_A_LEAD"),
    )
    assert resp.status_code == 403, resp.text


def test_HR可以导入员工并真正落库(client, org, db):
    resp = client.post(
        "/v1/import/employees-csv",
        files=_csv(["E_A_EMP,员工甲（改名）,a@x.com,D_A,员工,E_A_LEAD,active"]),
        headers=_headers("E_HR"),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["code"] == 0, body
    assert body["data"]["updated"] == 1
    assert body["data"]["errors"] == 0, body["data"]["error_details"]

    db.expire_all()
    assert db.get(Employee, "E_A_EMP").name == "员工甲（改名）"


def test_HR可以导入部门(client, org, db):
    resp = client.post(
        "/v1/import/departments-csv",
        files=_dept_csv(["D_X,新部门,D_A,,true"]),
        headers=_headers("E_HR"),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["imported"] == 1
    db.expire_all()
    assert db.get(Department, "D_X").name == "新部门"


# ---------------------------------------------------------------------------
# 2. 数据校验：不允许把脏数据灌进组织树
# ---------------------------------------------------------------------------


def _import_one(client, db, row: str) -> dict:
    resp = client.post(
        "/v1/import/employees-csv",
        files=_csv([row]),
        headers=_headers("E_HR"),
    )
    assert resp.status_code == 200, resp.text
    db.expire_all()
    return resp.json()["data"]


def test_导入拒绝不存在的部门(client, org, db):
    stats = _import_one(client, db, "E_NEW,新人,n@x.com,D_NOT_EXIST,员工,,active")
    assert stats["imported"] == 0
    assert stats["errors"] == 1
    assert "部门" in stats["error_details"][0]
    assert db.get(Employee, "E_NEW") is None, "脏部门引用的员工不应被创建"


def test_导入拒绝不存在的直属主管(client, org, db):
    stats = _import_one(client, db, "E_NEW,新人,n@x.com,D_A,员工,E_NOT_EXIST,active")
    assert stats["errors"] == 1
    assert "主管" in stats["error_details"][0]
    assert db.get(Employee, "E_NEW") is None


def test_导入拒绝把自己设为自己的主管(client, org, db):
    stats = _import_one(client, db, "E_A_EMP,员工甲,a@x.com,D_A,员工,E_A_EMP,active")
    assert stats["errors"] == 1
    assert "自己" in stats["error_details"][0]


def test_导入拒绝未定义的在职状态(client, org, db):
    stats = _import_one(client, db, "E_NEW,新人,n@x.com,D_A,员工,,on_vacation")
    assert stats["errors"] == 1
    assert "在职状态" in stats["error_details"][0]
    assert db.get(Employee, "E_NEW") is None


def test_导入部门拒绝不存在的父部门(client, org, db):
    resp = client.post(
        "/v1/import/departments-csv",
        files=_dept_csv(["D_X,新部门,D_NOT_EXIST,,true"]),
        headers=_headers("E_HR"),
    )
    assert resp.status_code == 200, resp.text
    stats = resp.json()["data"]
    assert stats["errors"] == 1
    assert "父部门" in stats["error_details"][0]
    assert db.get(Department, "D_X") is None


def test_导入部门拒绝不存在的负责人(client, org, db):
    resp = client.post(
        "/v1/import/departments-csv",
        files=_dept_csv(["D_X,新部门,,E_NOT_EXIST,true"]),
        headers=_headers("E_HR"),
    )
    assert resp.status_code == 200, resp.text
    stats = resp.json()["data"]
    assert stats["errors"] == 1
    assert "负责人" in stats["error_details"][0]
    assert db.get(Department, "D_X") is None


def test_导入允许同一批文件内引用前面的新员工(client, org, db):
    """同一份 CSV 里先建主管再建下属，不能被「主管不存在」误杀。"""
    resp = client.post(
        "/v1/import/employees-csv",
        files=_csv(
            [
                "E_LEAD_NEW,新主管,lead@x.com,D_A,主管,,active",
                "E_EMP_NEW,新员工,emp@x.com,D_A,员工,E_LEAD_NEW,active",
            ]
        ),
        headers=_headers("E_HR"),
    )
    assert resp.status_code == 200, resp.text
    stats = resp.json()["data"]
    assert stats["errors"] == 0, stats["error_details"]
    assert stats["imported"] == 2
    db.expire_all()
    assert db.get(Employee, "E_EMP_NEW").manager_id == "E_LEAD_NEW"


# ---------------------------------------------------------------------------
# 3. 失败时不泄漏内部异常文本（日志/响应脱敏约定）
# ---------------------------------------------------------------------------


def test_导入异常不回显内部异常文本(client, org, db, monkeypatch):
    from sqlalchemy.orm import Session

    def boom(self):
        raise RuntimeError("sqlite:////srv/secret/perf.db 连接失败")

    monkeypatch.setattr(Session, "commit", boom)
    resp = client.post(
        "/v1/import/employees-csv",
        files=_csv(["E_A_EMP,员工甲,a@x.com,D_A,员工,E_A_LEAD,active"]),
        headers=_headers("E_HR"),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["code"] == 500
    assert "secret" not in body["message"]
    assert "sqlite" not in body["message"]
