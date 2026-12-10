"""员工周报 API 测试（2026-12-10）。

覆盖
----
1. 员工只能读写**自己**的报告；草稿可反复保存、提交置 SUBMITTED
2. 资格判定：主管 / HR / 无部门员工 403；直属 manager 合格
3. 未发布员工模板时提交 400，草稿不拦截
4. 历史列表只含本人报告，按周倒序
5. 与主管周报（report_type=department）隔离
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
)
from backend.app.domain.weekly_report_models import (
    REPORT_TYPE_DEPARTMENT,
    REPORT_TYPE_EMPLOYEE,
)

PREFIX = "/v1/employee/weekly-reports"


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
                id="E_KEFU_MGR",
                name="客服组长",
                department_id="D_KEFU",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_KEFU_STAFF",
                name="客服专员",
                department_id="D_KEFU",
                manager_id="E_KEFU_MGR",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_KEFU_STAFF2",
                name="客服专员二",
                department_id="D_KEFU",
                manager_id="E_KEFU_MGR",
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
                id="E_ZHIBO_STAFF",
                name="直播专员",
                department_id="D_ZHIBO",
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
                id="E_NO_DEPT",
                name="无部门员工",
                department_id=None,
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
    # 只给客服部发布员工模板；直播部保持「未发布」，用于 400 用例
    from backend.app.services.weekly_report_config import publish_dept_config

    publish_dept_config(
        db,
        db.get(Department, "D_KEFU"),
        publisher_id=None,
        report_type=REPORT_TYPE_EMPLOYEE,
    )
    db.commit()


@pytest.fixture()
def client(db):
    from backend.app.main import app
    from backend.app.routes import weekly_report as routes

    current = {"user": None}

    def _override_user():
        return current["user"]

    def _override_db():
        yield db

    # get_current_user / get_db 是同一批函数对象 ⇒ 覆盖对员工路由同样生效
    app.dependency_overrides[routes.get_current_user] = _override_user
    app.dependency_overrides[routes.get_db] = _override_db
    with TestClient(app) as c:
        c.current = current  # type: ignore[attr-defined]
        yield c
    app.dependency_overrides.clear()


def _as(client, db, employee_id):
    client.current["user"] = db.get(Employee, employee_id)


def _payload(week_key: str = "2026-W50", *, submit: bool = False) -> dict:
    return {
        "weekKey": week_key,
        "formType": "text",
        # 内置四段里「本周完成」「下周计划」必填
        "textContent": {
            "done": "完成客服排班与培训",
            "next": "下周复盘培训效果",
        },
        "metrics": [],
        "items": [],
        "submit": submit,
    }


def test_eligibility_service_filters_roles(org, db):
    """资格判定是唯一口径：员工/manager 合格，主管/HR/无部门不合格。"""
    from backend.app.services.weekly_report_eligibility import (
        eligible_employees,
        is_employee_reporter,
    )

    assert is_employee_reporter(db, db.get(Employee, "E_KEFU_STAFF")) is True
    assert is_employee_reporter(db, db.get(Employee, "E_KEFU_MGR")) is True
    for employee_id in ("E_KEFU_LEADER", "E_HR", "E_NO_DEPT"):
        assert (
            is_employee_reporter(db, db.get(Employee, employee_id)) is False
        ), employee_id

    assert {e.id for e in eligible_employees(db, "D_KEFU")} == {
        "E_KEFU_MGR",
        "E_KEFU_STAFF",
        "E_KEFU_STAFF2",
    }
    assert eligible_employees(db, None) == []


def test_employee_can_save_draft_and_submit_own_report(client, org, db):
    _as(client, db, "E_KEFU_STAFF")

    draft = client.put(f"{PREFIX}/my", json=_payload("2026-W50", submit=False))
    assert draft.status_code == 200, draft.text
    assert draft.json()["item"]["status"] == "DRAFT"
    assert draft.json()["item"]["reporterId"] == "E_KEFU_STAFF"

    submitted = client.put(f"{PREFIX}/my", json=_payload("2026-W50", submit=True))
    assert submitted.status_code == 200, submitted.text
    item = submitted.json()["item"]
    assert item["status"] == "SUBMITTED"
    assert item["submittedAt"]

    mine = client.get(f"{PREFIX}/my", params={"weekKey": "2026-W50"})
    assert mine.status_code == 200, mine.text
    body = mine.json()
    assert body["weekKey"] == "2026-W50"
    assert body["config"]["published"] is True
    assert body["report"]["status"] == "SUBMITTED"
    assert body["report"]["textContent"]["done"] == "完成客服排班与培训"


def test_employee_cannot_read_others_report(client, org, db):
    _as(client, db, "E_KEFU_STAFF2")
    other = client.put(f"{PREFIX}/my", json=_payload("2026-W50"))
    assert other.status_code == 200, other.text
    other_id = other.json()["item"]["id"]

    _as(client, db, "E_KEFU_STAFF")
    response = client.get(f"{PREFIX}/{other_id}")
    assert response.status_code == 403, response.text


def test_employee_can_read_own_report(client, org, db):
    _as(client, db, "E_KEFU_STAFF")
    saved = client.put(f"{PREFIX}/my", json=_payload("2026-W50"))
    report_id = saved.json()["item"]["id"]

    response = client.get(f"{PREFIX}/{report_id}")
    assert response.status_code == 200, response.text
    assert response.json()["item"]["id"] == report_id
    assert response.json()["item"]["reporterId"] == "E_KEFU_STAFF"


def test_leader_hr_and_departmentless_are_forbidden(client, org, db):
    for employee_id in ("E_KEFU_LEADER", "E_HR", "E_NO_DEPT"):
        _as(client, db, employee_id)
        response = client.put(f"{PREFIX}/my", json=_payload("2026-W50"))
        assert response.status_code == 403, f"{employee_id}: {response.text}"
        assert client.get(f"{PREFIX}/history").status_code == 403


def test_manager_is_eligible(client, org, db):
    _as(client, db, "E_KEFU_MGR")
    response = client.put(f"{PREFIX}/my", json=_payload("2026-W50"))
    assert response.status_code == 200, response.text
    assert response.json()["item"]["reporterId"] == "E_KEFU_MGR"


def test_submit_requires_published_employee_template(client, org, db):
    _as(client, db, "E_ZHIBO_STAFF")

    draft = client.put(f"{PREFIX}/my", json=_payload("2026-W50", submit=False))
    assert draft.status_code == 200, draft.text

    submitted = client.put(f"{PREFIX}/my", json=_payload("2026-W50", submit=True))
    assert submitted.status_code == 400, submitted.text
    assert "尚未发布" in submitted.json()["detail"]


def test_history_lists_only_own_reports_newest_first(client, org, db):
    _as(client, db, "E_KEFU_STAFF")
    client.put(f"{PREFIX}/my", json=_payload("2026-W49", submit=False))
    client.put(f"{PREFIX}/my", json=_payload("2026-W50", submit=True))

    _as(client, db, "E_KEFU_STAFF2")
    client.put(f"{PREFIX}/my", json=_payload("2026-W50", submit=True))

    _as(client, db, "E_KEFU_STAFF")
    response = client.get(f"{PREFIX}/history", params={"limit": 12})
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert [item["weekKey"] for item in items] == ["2026-W50", "2026-W49"]
    assert all(set(item) == {
        "reportId", "weekKey", "status", "submittedAt", "formType"
    } for item in items)
    assert all(item["status"] in ("DRAFT", "SUBMITTED") for item in items)


def test_employee_endpoints_ignore_department_reports(client, org, db):
    """主管周报（report_type=department）不出现在员工端。"""
    from backend.app.services import weekly_report_store
    from backend.app.services.weekly_report_config import (
        serialize_effective_config,
    )

    _as(client, db, "E_KEFU_STAFF")
    department = db.get(Department, "D_KEFU")
    config = serialize_effective_config(db, department)
    report = weekly_report_store.save_report(
        db,
        department_id="D_KEFU",
        reporter_id="E_KEFU_STAFF",
        week_key="2026-W50",
        form_type="text",
        text_content={"done": "主管口径的内容"},
        submit=False,
        config=config,
        report_type=REPORT_TYPE_DEPARTMENT,
    )

    mine = client.get(f"{PREFIX}/my", params={"weekKey": "2026-W50"})
    assert mine.status_code == 200, mine.text
    assert mine.json()["report"] is None

    detail = client.get(f"{PREFIX}/{report.id}")
    assert detail.status_code == 404, detail.text

    history = client.get(f"{PREFIX}/history")
    assert history.json()["items"] == []
