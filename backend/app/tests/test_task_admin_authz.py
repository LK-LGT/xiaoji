"""🔴 **/api/tasks 的越权回归**（2026-12-03，P0-3）。

⚠️ **本文件锁住的缺陷**
------------------------------------------------------------------
``POST /api/tasks`` 与 ``POST /api/tasks/{task_id}/open-records``
在 ``main.py`` 里只挂了「已登录」，任意普通员工都能：

- 给任意部门 / 任意 owner 建考核任务（并冻结配置快照）；
- 给任意任务批量开通考核记录 ⇒ 给全公司刷出待填记录。

审计里它「经 nginx 不可达」，但 ``docker-compose.yml`` 把后端 8000
端口映射到宿主机，直连即可。⇒ 新口径与 ``/v1/assessment/tasks`` 一致：
**只有 HR / 管理员（``MANAGE_SYSTEM_CONFIG``）能建任务、开记录。**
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


def _create_task(client, employee_id: str):
    return client.post(
        "/api/tasks",
        json={"name": "2026-11 考核", "period": "202611", "department_id": "D_A"},
        headers=_headers(employee_id),
    )


def test_普通员工不能建考核任务(client, org):
    assert _create_task(client, "E_EMP").status_code == 403


def test_部门负责人不能建考核任务(client, org):
    assert _create_task(client, "E_A_LEAD").status_code == 403


def test_普通员工不能开通考核记录(client, org):
    resp = client.post("/api/tasks/T1/open-records", headers=_headers("E_EMP"))
    assert resp.status_code == 403, resp.text


def test_HR可以建考核任务(client, org, monkeypatch):
    class _Task:
        id = "T1"
        snapshot_id = "S1"
        status = "draft"

    import backend.app.main as main_module

    def fake_create_task(db, **kwargs):
        assert kwargs["department_id"] == "D_A"
        return _Task()

    monkeypatch.setattr(main_module.review_service, "create_task", fake_create_task)

    resp = _create_task(client, "E_HR")
    assert resp.status_code == 200, resp.text
    assert resp.json()["task_id"] == "T1"


def test_HR可以开通考核记录(client, org, monkeypatch):
    class _Rec:
        def __init__(self, rid: str) -> None:
            self.id = rid

    import backend.app.main as main_module

    monkeypatch.setattr(
        main_module.review_service, "open_records", lambda db, tid: [_Rec("R1"), _Rec("R2")]
    )

    resp = client.post("/api/tasks/T1/open-records", headers=_headers("E_HR"))
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"count": 2, "record_ids": ["R1", "R2"]}
