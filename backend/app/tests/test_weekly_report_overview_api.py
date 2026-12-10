"""周报汇总页 overview API 测试（2026-12-10）。

覆盖
----
1. 权限：HR / 管理员看全公司；部门主管只看本部门；普通员工 403
2. 主管周报（report_type=department）与员工周报（report_type=employee）隔离
3. 员工总数 / 已交 / 未交 / 未交名单口径
4. 未交名单只含有资格且该周无 SUBMITTED 报告的人
5. weekKey 默认本周
"""

from __future__ import annotations

from datetime import date, datetime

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
    WeeklyReport,
    WeeklyReportItem,
)

PREFIX = "/v1/weekly-reports"
WEEK_KEY = "2026-W50"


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
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_KEFU_STAFF2",
                name="客服专员二",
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
        ]
    )
    db.flush()
    db.get(Department, "D_KEFU").leader_id = "E_KEFU_LEADER"
    db.get(Department, "D_ZHIBO").leader_id = "E_ZHIBO_LEADER"
    db.get(Department, "D_HR").leader_id = "E_HR"
    db.add(HrDepartmentConfig(department_id="D_HR", active=True))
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

    app.dependency_overrides[routes.get_current_user] = _override_user
    app.dependency_overrides[routes.get_db] = _override_db
    with TestClient(app) as c:
        c.current = current  # type: ignore[attr-defined]
        yield c
    app.dependency_overrides.clear()


def _as(client, db, employee_id):
    client.current["user"] = db.get(Employee, employee_id)


def _employee_report(
    db,
    *,
    reporter_id: str,
    department_id: str = "D_KEFU",
    status: str = "SUBMITTED",
    week_key: str = WEEK_KEY,
) -> WeeklyReport:
    report = WeeklyReport(
        department_id=department_id,
        reporter_id=reporter_id,
        week_key=week_key,
        report_type=REPORT_TYPE_EMPLOYEE,
        form_type="text",
        status=status,
        text_content={"done": "本周完成"},
        submitted_at=datetime(2026, 12, 10, 9, 0, 0)
        if status == "SUBMITTED"
        else None,
    )
    db.add(report)
    db.commit()
    return report


def _department_report(
    db,
    *,
    reporter_id: str = "E_KEFU_LEADER",
    department_id: str = "D_KEFU",
    risks: tuple[str, ...] = (),
    week_key: str = WEEK_KEY,
) -> WeeklyReport:
    report = WeeklyReport(
        department_id=department_id,
        reporter_id=reporter_id,
        week_key=week_key,
        report_type=REPORT_TYPE_DEPARTMENT,
        form_type="sheet",
        status="SUBMITTED",
        text_content={"done": "主管本周完成"},
        submitted_at=datetime(2026, 12, 10, 8, 0, 0),
    )
    db.add(report)
    db.flush()
    for index, risk in enumerate(risks):
        db.add(
            WeeklyReportItem(
                report_id=report.id,
                seq=index + 1,
                title=f"事项{index + 1}",
                risk=risk,
            )
        )
    db.commit()
    return report


def _overview(client, week_key: str = WEEK_KEY) -> dict:
    response = client.get(f"{PREFIX}/overview", params={"weekKey": week_key})
    assert response.status_code == 200, response.text
    return response.json()


def _department(body: dict, department_id: str) -> dict:
    return next(d for d in body["departments"] if d["departmentId"] == department_id)


def test_overview_hr_sees_all_departments(client, org, db):
    """HR 看全公司，且主管报告与员工报告各自归位。"""
    _employee_report(db, reporter_id="E_KEFU_STAFF")
    leader_report = _department_report(db, risks=("人手不足", "", "排班紧张"))

    _as(client, db, "E_HR")
    body = _overview(client)

    assert body["weekKey"] == WEEK_KEY
    assert {d["departmentId"] for d in body["departments"]} == {
        "D_KEFU",
        "D_ZHIBO",
        "D_HR",
    }

    kefu = _department(body, "D_KEFU")
    assert kefu["leaderReport"] == {
        "submitted": True,
        "reporterName": "客服主管",
        "submittedAt": "2026-12-10T08:00:00",
        "riskCount": 2,
        "reportId": leader_report.id,
    }
    assert kefu["employeeReports"]["total"] == 3  # 组长 + 专员 + 专员二
    assert kefu["employeeReports"]["submitted"] == 1
    assert kefu["employeeReports"]["pending"] == 2
    assert [r["employeeId"] for r in kefu["employeeReports"]["reports"]] == [
        "E_KEFU_STAFF"
    ]
    submitted = kefu["employeeReports"]["reports"][0]
    assert submitted["status"] == "SUBMITTED"
    assert submitted["name"] == "客服专员"
    assert submitted["formType"] == "text"
    assert submitted["submittedAt"] == "2026-12-10T09:00:00"
    assert submitted["reportId"]

    zhibo = _department(body, "D_ZHIBO")
    assert zhibo["leaderReport"] == {
        "submitted": False,
        "reporterName": None,
        "submittedAt": None,
        "riskCount": 0,
        "reportId": None,
    }
    assert zhibo["employeeReports"]["total"] == 1
    assert zhibo["employeeReports"]["submitted"] == 0
    assert zhibo["employeeReports"]["pending"] == 1

    hr_dept = _department(body, "D_HR")
    # HR 本人走主管端，不算员工周报填报人
    assert hr_dept["employeeReports"]["total"] == 0


def test_overview_leader_sees_own_department_only(client, org, db):
    _as(client, db, "E_KEFU_LEADER")
    body = _overview(client)
    assert [d["departmentId"] for d in body["departments"]] == ["D_KEFU"]


def test_overview_employee_forbidden(client, org, db):
    _as(client, db, "E_KEFU_STAFF")
    response = client.get(f"{PREFIX}/overview", params={"weekKey": WEEK_KEY})
    assert response.status_code == 403, response.text


def test_overview_totals_exclude_department_reports(client, org, db):
    """主管周报、非填报人的员工报告都不得混进员工周报统计。"""
    _department_report(db, risks=("人手不足",))
    # 主管自己有一条 employee 报告（脏数据 / 历史），也不算员工周报
    _employee_report(db, reporter_id="E_KEFU_LEADER")

    _as(client, db, "E_HR")
    kefu = _department(_overview(client), "D_KEFU")

    assert kefu["employeeReports"]["total"] == 3
    assert kefu["employeeReports"]["submitted"] == 0
    assert kefu["employeeReports"]["pending"] == 3
    assert kefu["employeeReports"]["reports"] == []
    assert {e["employeeId"] for e in kefu["employeeReports"]["pendingEmployees"]} == {
        "E_KEFU_MGR",
        "E_KEFU_STAFF",
        "E_KEFU_STAFF2",
    }
    # 没有主管报告时 leaderReport 不能把员工报告当主管报告
    zhibo = _department(_overview(client), "D_ZHIBO")
    assert zhibo["leaderReport"]["submitted"] is False
    assert zhibo["leaderReport"]["reportId"] is None


def test_overview_lists_pending_employee_names(client, org, db):
    """pendingEmployees 只列未交者；草稿也算未交；已交者不出现。"""
    _employee_report(db, reporter_id="E_KEFU_STAFF", status="SUBMITTED")
    _employee_report(db, reporter_id="E_KEFU_STAFF2", status="DRAFT")

    _as(client, db, "E_HR")
    kefu = _department(_overview(client), "D_KEFU")
    reports = kefu["employeeReports"]

    assert reports["submitted"] == 1
    assert reports["pending"] == 2
    assert [e["employeeId"] for e in reports["pendingEmployees"]] == [
        "E_KEFU_STAFF2",
        "E_KEFU_MGR",
    ]
    assert [e["name"] for e in reports["pendingEmployees"]] == ["客服专员二", "客服组长"]
    assert "E_KEFU_STAFF" not in {
        e["employeeId"] for e in reports["pendingEmployees"]
    }

    by_employee = {r["employeeId"]: r for r in reports["reports"]}
    assert by_employee["E_KEFU_STAFF"]["status"] == "SUBMITTED"
    assert by_employee["E_KEFU_STAFF2"]["status"] == "DRAFT"
    assert by_employee["E_KEFU_STAFF2"]["submittedAt"] is None


def test_overview_week_key_defaults_to_this_week(client, org, db):
    from backend.app.services.weekly_report_config import week_key_for

    _as(client, db, "E_HR")
    response = client.get(f"{PREFIX}/overview")
    assert response.status_code == 200, response.text
    assert response.json()["weekKey"] == week_key_for(date.today())


def test_overview_rejects_bad_week_key(client, org, db):
    _as(client, db, "E_HR")
    response = client.get(f"{PREFIX}/overview", params={"weekKey": "2026-50"})
    assert response.status_code == 400, response.text
