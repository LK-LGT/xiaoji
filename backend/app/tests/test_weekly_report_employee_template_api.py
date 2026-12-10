"""员工周报模板配置 API 权限测试（2026-12-10）。

覆盖
----
1. 权限矩阵（员工模板）：
   - 部门负责人可读/写/发布**本部门**；
   - 部门负责人对他人部门 403；
   - 部门负责人改主管周报（reportType=department）仍 403；
   - 普通员工 403；
   - HR / 系统管理员可编辑任意部门。
2. 通用员工字段只有 HR / 管理员可改；部门负责人 403。
3. ``reportType`` 只接受 department / employee，其它值 400。
4. 员工模板与主管模板按 report_type 隔离，互不影响。
5. 前端权限串 ``weekly-report:employee-template:manage`` 挂在
   department_leader / hr / admin 上。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.domain.models import (
    Base,
    Department,
    Employee,
    HrDepartmentConfig,
    SystemAdmin,
)

PREFIX = "/v1/weekly-report-settings"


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
            Department(id="D_KEFU", name="客服部", active=True),
            Department(id="D_ZHIBO", name="直播部", active=True),
            Department(id="D_HR", name="人事行政部", active=True),
        ]
    )
    db.add_all(
        [
            Employee(
                id="E_KEFU_LEADER",
                name="客服主管",
                department_id="D_KEFU",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_ZHIBO_LEADER",
                name="直播主管",
                department_id="D_ZHIBO",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_KEFU_STAFF",
                name="客服专员",
                department_id="D_KEFU",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_HR",
                name="HR",
                department_id="D_HR",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_ADMIN",
                name="管理员",
                department_id="D_HR",
                employment_status="active",
                account_status="enabled",
            ),
        ]
    )
    db.flush()
    db.get(Department, "D_KEFU").leader_id = "E_KEFU_LEADER"
    db.get(Department, "D_ZHIBO").leader_id = "E_ZHIBO_LEADER"
    db.get(Department, "D_HR").leader_id = "E_HR"
    db.add(HrDepartmentConfig(department_id="D_HR", active=True))
    db.add(SystemAdmin(employee_id="E_ADMIN", active=True))
    db.commit()


@pytest.fixture()
def client(db):
    from backend.app.main import app
    from backend.app.routes import weekly_report_settings as routes

    current = {"user": None}

    def _override_user():
        return current["user"]

    def _override_db():
        yield db

    app.dependency_overrides[routes.get_current_user] = _override_user
    app.dependency_overrides[routes.get_db] = _override_db
    with TestClient(app) as c:
        c.current = current  # type: ignore[attr-defined]
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def as_user(client, db):
    def _set(user_id: str):
        emp = db.get(Employee, user_id)
        assert emp is not None
        client.current["user"] = emp  # type: ignore[attr-defined]
        return emp

    return _set


def _payload(metrics=(), extra=(), enabled=True):
    return {
        "extraColumns": list(extra),
        "metrics": list(metrics),
        "enabled": enabled,
    }


EMPLOYEE_QUERY = {"reportType": "employee"}


class TestEmployeeTemplatePermissions:
    def test_主管可编辑本部门员工模板(self, client, org, as_user):
        as_user("E_KEFU_LEADER")
        resp = client.put(
            f"{PREFIX}/departments/D_KEFU",
            params=EMPLOYEE_QUERY,
            json=_payload([{"name": "员工满意度", "target": "98", "unit": "%"}]),
        )
        assert resp.status_code == 200, resp.text
        assert [m["name"] for m in resp.json()["item"]["metrics"]] == ["员工满意度"]

        got = client.get(
            f"{PREFIX}/departments/D_KEFU", params=EMPLOYEE_QUERY
        )
        assert got.status_code == 200, got.text
        assert len(got.json()["item"]["metrics"]) == 1

    def test_主管可发布本部门员工模板(self, client, org, as_user):
        as_user("E_KEFU_LEADER")
        client.put(
            f"{PREFIX}/departments/D_KEFU",
            params=EMPLOYEE_QUERY,
            json=_payload([{"name": "员工满意度"}]),
        )
        resp = client.post(
            f"{PREFIX}/departments/D_KEFU/publish", params=EMPLOYEE_QUERY
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["item"]["publishedVersion"] == 1

    def test_主管不能编辑他人部门员工模板(self, client, org, as_user):
        as_user("E_KEFU_LEADER")
        assert (
            client.put(
                f"{PREFIX}/departments/D_ZHIBO",
                params=EMPLOYEE_QUERY,
                json=_payload([{"name": "越权"}])
            ).status_code
            == 403
        )
        assert (
            client.get(
                f"{PREFIX}/departments/D_ZHIBO", params=EMPLOYEE_QUERY
            ).status_code
            == 403
        )

    def test_主管周报权限不因员工模板放行(self, client, org, as_user):
        """reportType=department 时主管仍是 403（旧行为不变）。"""
        as_user("E_KEFU_LEADER")
        assert (
            client.put(
                f"{PREFIX}/departments/D_KEFU", json=_payload([{"name": "越权"}])
            ).status_code
            == 403
        )
        assert (
            client.put(
                f"{PREFIX}/departments/D_KEFU",
                params={"reportType": "department"},
                json=_payload([{"name": "越权"}]),
            ).status_code
            == 403
        )
        assert client.get(f"{PREFIX}/departments/D_KEFU").status_code == 403

    def test_普通员工不能编辑员工模板(self, client, org, as_user):
        as_user("E_KEFU_STAFF")
        assert (
            client.put(
                f"{PREFIX}/departments/D_KEFU",
                params=EMPLOYEE_QUERY,
                json=_payload([{"name": "越权"}]),
            ).status_code
            == 403
        )
        assert (
            client.get(
                f"{PREFIX}/departments/D_KEFU", params=EMPLOYEE_QUERY
            ).status_code
            == 403
        )

    def test_HR可编辑任意部门员工模板(self, client, org, as_user):
        as_user("E_HR")
        resp = client.put(
            f"{PREFIX}/departments/D_ZHIBO",
            params=EMPLOYEE_QUERY,
            json=_payload([{"name": "直播员工指标"}]),
        )
        assert resp.status_code == 200, resp.text
        assert client.post(
            f"{PREFIX}/departments/D_ZHIBO/publish", params=EMPLOYEE_QUERY
        ).status_code == 200
        assert (
            client.get(
                f"{PREFIX}/departments/D_ZHIBO", params=EMPLOYEE_QUERY
            ).status_code
            == 200
        )

    def test_管理员可编辑任意部门员工模板(self, client, org, as_user):
        as_user("E_ADMIN")
        resp = client.put(
            f"{PREFIX}/departments/D_KEFU",
            params=EMPLOYEE_QUERY,
            json=_payload([{"name": "管理员配置"}]),
        )
        assert resp.status_code == 200, resp.text


class TestEmployeeGeneralTemplatePermissions:
    def test_主管不能读改员工通用字段(self, client, org, as_user):
        as_user("E_KEFU_LEADER")
        assert (
            client.get(f"{PREFIX}/general", params=EMPLOYEE_QUERY).status_code == 403
        )
        assert (
            client.put(
                f"{PREFIX}/general",
                params=EMPLOYEE_QUERY,
                json={"fields": [{"title": "越权字段"}]},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"{PREFIX}/general/publish", params=EMPLOYEE_QUERY
            ).status_code
            == 403
        )

    def test_HR可读改员工通用字段(self, client, org, as_user):
        as_user("E_HR")
        resp = client.put(
            f"{PREFIX}/general",
            params=EMPLOYEE_QUERY,
            json={"fields": [{"title": "员工通用字段", "type": "text"}]},
        )
        assert resp.status_code == 200, resp.text
        assert [f["title"] for f in resp.json()["item"]["fields"]] == [
            "员工通用字段"
        ]
        assert (
            client.get(f"{PREFIX}/general", params=EMPLOYEE_QUERY).status_code
            == 200
        )
        assert (
            client.post(
                f"{PREFIX}/general/publish", params=EMPLOYEE_QUERY
            ).status_code
            == 200
        )


class TestReportTypeResolution:
    def test_不支持的reportType返回400(self, client, org, as_user):
        as_user("E_HR")
        for method, url in (
            ("get", f"{PREFIX}/departments"),
            ("get", f"{PREFIX}/departments/D_KEFU"),
            ("get", f"{PREFIX}/general"),
            ("get", f"{PREFIX}/my"),
        ):
            resp = client.request(
                method.upper(), url, params={"reportType": "weekly"}
            )
            assert resp.status_code == 400, (url, resp.text)

    def test_不传reportType沿用主管周报(self, client, org, as_user):
        as_user("E_HR")
        assert (
            client.put(
                f"{PREFIX}/departments/D_KEFU",
                json=_payload([{"name": "主管指标"}]),
            ).status_code
            == 200
        )
        item = client.get(f"{PREFIX}/departments/D_KEFU").json()["item"]
        assert [m["name"] for m in item["metrics"]] == ["主管指标"]
        # 员工侧不受影响
        employee_item = client.get(
            f"{PREFIX}/departments/D_KEFU", params=EMPLOYEE_QUERY
        ).json()["item"]
        assert employee_item["metrics"] == []


class TestEmployeeTemplateIsolation:
    def test_员工模板保存不影响主管模板(self, client, org, as_user):
        as_user("E_HR")
        client.put(
            f"{PREFIX}/departments/D_KEFU",
            json=_payload([{"name": "主管指标"}]),
        )
        as_user("E_KEFU_LEADER")
        client.put(
            f"{PREFIX}/departments/D_KEFU",
            params=EMPLOYEE_QUERY,
            json=_payload([{"name": "员工指标"}]),
        )

        as_user("E_HR")
        dept_item = client.get(f"{PREFIX}/departments/D_KEFU").json()["item"]
        employee_item = client.get(
            f"{PREFIX}/departments/D_KEFU", params=EMPLOYEE_QUERY
        ).json()["item"]
        assert [m["name"] for m in dept_item["metrics"]] == ["主管指标"]
        assert [m["name"] for m in employee_item["metrics"]] == ["员工指标"]

    def test_my按reportType返回对应生效配置(self, client, org, as_user):
        as_user("E_HR")
        client.put(
            f"{PREFIX}/departments/D_KEFU",
            json=_payload([{"name": "主管指标"}]),
        )
        client.post(f"{PREFIX}/departments/D_KEFU/publish")
        client.put(
            f"{PREFIX}/departments/D_KEFU",
            params=EMPLOYEE_QUERY,
            json=_payload([{"name": "员工指标"}]),
        )
        client.post(f"{PREFIX}/departments/D_KEFU/publish", params=EMPLOYEE_QUERY)

        as_user("E_KEFU_LEADER")
        employee_cfg = client.get(
            f"{PREFIX}/my", params=EMPLOYEE_QUERY
        ).json()["item"]
        assert employee_cfg["published"] is True
        assert [m["name"] for m in employee_cfg["metrics"]] == ["员工指标"]

        dept_cfg = client.get(f"{PREFIX}/my").json()["item"]
        assert [m["name"] for m in dept_cfg["metrics"]] == ["主管指标"]


class TestEmployeeTemplatePermissionWiring:
    def test_权限串挂在主管HR与管理员上(self):
        from backend.app.routes.auth import ROLE_UI_PERMISSIONS

        for role in ("department_leader", "hr", "admin"):
            assert (
                "weekly-report:employee-template:manage"
                in ROLE_UI_PERMISSIONS[role]
            ), role
        for role in ("employee", "manager"):
            assert (
                "weekly-report:employee-template:manage"
                not in ROLE_UI_PERMISSIONS.get(role, [])
            ), role
