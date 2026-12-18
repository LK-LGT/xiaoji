"""【考勤管理】独立板块 —— 权限与数据口径测试（需求 2026-12-17）。

覆盖：
- 仅人事部（hr）与系统管理员（admin）可访问后端看板接口与前端权限位；
- 其他角色（员工 / 主管 / 部门负责人）菜单不可见 + 接口 403；
- 出勤口径：应出勤 / 实际出勤 / 出勤率 / 迟到 / 早退 / 缺卡 / 旷工 / 工时；
- 按部门筛选、日期非法返回 400；
- 部门工时分布、迟到统计、工时排行榜、明细记录。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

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
from backend.app.routes.auth import ROLE_UI_PERMISSIONS
from backend.app.services.access_control import (
    PermissionAction,
    build_access_context,
)

DAY = date(2026, 12, 10)
DASHBOARD_URL = "/v1/attendance/management/dashboard"
UI_PERMISSION = "system:attendance-management:view"


def _epoch(hour: int, minute: int = 0) -> int:
    """本地时区某天 HH:MM 的 epoch 秒（与飞书打卡时间同单位）。"""
    local_tz = datetime.now().astimezone().tzinfo
    return int(
        datetime(DAY.year, DAY.month, DAY.day, hour, minute, tzinfo=local_tz).timestamp()
    )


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
    for dept in (
        Department(id="D_HR", name="人力资源部", active=True),
        Department(id="D_BIZ", name="业务部", active=True, leader_id="E_LEADER"),
        Department(id="D_OTHER", name="其他部门", active=True),
    ):
        db.add(dept)
    db.flush()

    people = [
        Employee(id="E_HR", name="HR负责人", department_id="D_HR", position="HR专员"),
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
        Employee(id="E_REST", name="休息员工", department_id="D_OTHER"),
        Employee(id="E_LEFT", name="离职员工", department_id="D_BIZ"),
    ]
    for person in people:
        person.employment_status = "active"
        person.account_status = "enabled"
    people[-1].employment_status = "resigned"
    for person in people:
        db.add(person)
    db.flush()

    for emp_id, dept_id in (
        ("E_HR", "D_HR"),
        ("E_LEADER", "D_BIZ"),
        ("E_EMP1", "D_BIZ"),
        ("E_EMP2", "D_BIZ"),
        ("E_SOLO", "D_BIZ"),
        ("E_OTHER", "D_OTHER"),
        ("E_REST", "D_OTHER"),
    ):
        db.add(
            EmployeeDepartment(employee_id=emp_id, department_id=dept_id, is_primary=True)
        )
    db.add(HrDepartmentConfig(department_id="D_HR", active=True))
    db.add(SystemAdmin(employee_id="E_ADMIN", active=True))
    db.flush()

    def record(
        emp_id: str,
        *,
        in_result: str | None = "Normal",
        out_result: str | None = "Normal",
        check_in: int | None = None,
        check_out: int | None = None,
        shift_in: int | None = None,
        shift_out: int | None = None,
        anomalies: list[str] | None = None,
    ) -> AttendanceRecord:
        return AttendanceRecord(
            employee_id=emp_id,
            work_date=DAY,
            shift_seq=0,
            task_shift_type=0,
            check_in_result=in_result,
            check_out_result=out_result,
            check_in_time=check_in,
            check_out_time=check_out,
            check_in_shift_time=shift_in,
            check_out_shift_time=shift_out,
            anomaly_types=anomalies or [],
        )

    db.add_all(
        [
            record("E_HR", check_in=_epoch(9), check_out=_epoch(18), shift_in=_epoch(9), shift_out=_epoch(18)),
            record("E_ADMIN", check_in=_epoch(9), check_out=_epoch(17, 30)),
            record("E_LEADER", check_in=_epoch(9), check_out=_epoch(18)),
            record(
                "E_EMP1",
                in_result="Late",
                check_in=_epoch(9, 20),
                check_out=_epoch(18),
                shift_in=_epoch(9),
                shift_out=_epoch(18),
                anomalies=["late"],
            ),
            record(
                "E_EMP2",
                out_result="Early",
                check_in=_epoch(9),
                check_out=_epoch(16),
                shift_in=_epoch(9),
                shift_out=_epoch(18),
                anomalies=["early_leave"],
            ),
            record(
                "E_SOLO",
                out_result="Lack",
                check_in=_epoch(9),
                check_out=None,
                shift_in=_epoch(9),
                shift_out=_epoch(18),
                anomalies=["missing_punch"],
            ),
            record(
                "E_OTHER",
                in_result="Lack",
                out_result="Lack",
                check_in=None,
                check_out=None,
                anomalies=["missing_punch"],
            ),
            record(
                "E_REST",
                in_result="NoNeedCheck",
                out_result="NoNeedCheck",
                check_in=None,
                check_out=None,
                anomalies=[],
            ),
            record("E_LEFT", check_in=_epoch(9), check_out=_epoch(18)),
        ]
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


# ---------------------------------------------------------------------------
# 权限：仅 hr / admin
# ---------------------------------------------------------------------------


def test_hr_can_access_dashboard(client):
    resp = client.get(DASHBOARD_URL, params={"date": DAY.isoformat()}, headers=auth("E_HR"))
    assert resp.status_code == 200
    assert resp.json()["code"] == 0


def test_admin_can_access_dashboard(client):
    resp = client.get(
        DASHBOARD_URL, params={"date": DAY.isoformat()}, headers=auth("E_ADMIN")
    )
    assert resp.status_code == 200


@pytest.mark.parametrize("employee_id", ["E_SOLO", "E_EMP1", "E_LEADER", "E_OTHER"])
def test_non_hr_non_admin_roles_are_forbidden(client, employee_id):
    resp = client.get(
        DASHBOARD_URL, params={"date": DAY.isoformat()}, headers=auth(employee_id)
    )
    assert resp.status_code == 403


def test_only_hr_and_admin_have_ui_permission():
    assert UI_PERMISSION in ROLE_UI_PERMISSIONS["hr"]
    assert UI_PERMISSION in ROLE_UI_PERMISSIONS["admin"]
    for role in ("employee", "manager", "department_leader"):
        assert UI_PERMISSION not in ROLE_UI_PERMISSIONS[role]


def test_backend_permission_granted_only_to_hr_and_admin(org):
    assert build_access_context(org, org.get(Employee, "E_HR")).has_permission(
        PermissionAction.VIEW_ATTENDANCE_MANAGEMENT
    )
    assert build_access_context(org, org.get(Employee, "E_ADMIN")).has_permission(
        PermissionAction.VIEW_ATTENDANCE_MANAGEMENT
    )
    for emp_id in ("E_SOLO", "E_EMP1", "E_LEADER"):
        assert not build_access_context(
            org, org.get(Employee, emp_id)
        ).has_permission(PermissionAction.VIEW_ATTENDANCE_MANAGEMENT)


# ---------------------------------------------------------------------------
# 口径
# ---------------------------------------------------------------------------


def _dashboard(client, **params):
    resp = client.get(
        DASHBOARD_URL,
        params={"date": DAY.isoformat(), **params},
        headers=auth("E_HR"),
    )
    assert resp.status_code == 200
    return resp.json()["data"]


def test_summary_metrics_follow_existing_attendance_logic(client):
    data = _dashboard(client)
    summary = data["summary"]
    # 应出勤 = 当日有非休息记录的在职员工（排除休息 / 离职）
    assert summary["expected_count"] == 7
    assert summary["actual_count"] == 6
    assert summary["late_count"] == 1
    assert summary["early_leave_count"] == 1
    assert summary["missing_punch_count"] == 2
    # 旷工 = 应出勤但当天上下班均无实际打卡时间
    assert summary["absent_count"] == 1
    assert summary["attendance_rate"] == pytest.approx(6 / 7, abs=1e-4)


def test_department_hours_distribution_and_late_stats(client):
    data = _dashboard(client)
    by_name = {row["department_name"]: row for row in data["department_hours"]}
    assert by_name["业务部"]["total_hours"] == pytest.approx(24.67, abs=0.01)
    assert by_name["业务部"]["employee_count"] == 4
    assert by_name["人力资源部"]["total_hours"] == pytest.approx(9.0, abs=0.01)
    assert by_name["未分配部门"]["total_hours"] == pytest.approx(8.5, abs=0.01)

    late_by_name = {row["department_name"]: row for row in data["department_late_stats"]}
    assert late_by_name["业务部"]["late_count"] == 1
    assert late_by_name["人力资源部"]["late_count"] == 0


def test_work_hours_ranking_sorted_desc_and_excludes_zero_hours(client):
    ranking = _dashboard(client)["work_hours_ranking"]
    assert ranking
    hours = [row["work_hours"] for row in ranking]
    assert hours == sorted(hours, reverse=True)
    assert ranking[0]["work_hours"] == pytest.approx(9.0, abs=0.01)
    assert any(row["employee_id"] == "E_EMP1" for row in ranking)
    assert all(row["employee_id"] != "E_SOLO" for row in ranking)
    assert all(row["employee_id"] != "E_LEFT" for row in ranking)


def test_detail_records_and_status_labels(client):
    records = _dashboard(client)["records"]
    by_emp = {row["employee_id"]: row for row in records}
    assert by_emp["E_HR"]["status"] == "正常"
    assert by_emp["E_EMP1"]["status"] == "迟到"
    assert by_emp["E_EMP2"]["status"] == "早退"
    assert by_emp["E_SOLO"]["status"] == "缺卡"
    assert by_emp["E_OTHER"]["status"] == "旷工"
    assert by_emp["E_REST"]["status"] == "休息"
    assert by_emp["E_EMP1"]["work_hours"] == pytest.approx(8.67, abs=0.01)
    assert "E_LEFT" not in by_emp


def test_department_filter_limits_all_sections(client):
    data = _dashboard(client, department_id="D_BIZ")
    assert data["summary"]["expected_count"] == 4
    assert data["summary"]["actual_count"] == 4
    assert data["summary"]["late_count"] == 1
    assert data["summary"]["absent_count"] == 0
    assert {row["employee_id"] for row in data["records"]} == {
        "E_LEADER",
        "E_EMP1",
        "E_EMP2",
        "E_SOLO",
    }
    assert [row["department_name"] for row in data["department_hours"]] == ["业务部"]
    assert all(row["department_name"] == "业务部" for row in data["work_hours_ranking"])


def test_departments_list_for_filter(client):
    departments = _dashboard(client)["departments"]
    ids = {row["id"] for row in departments}
    assert {"D_HR", "D_BIZ", "D_OTHER"} <= ids


def test_invalid_date_returns_400(client):
    resp = client.get(
        DASHBOARD_URL,
        params={"date": "2026/12/10"},
        headers=auth("E_HR"),
    )
    assert resp.status_code == 400


def test_default_date_is_today(client):
    resp = client.get(DASHBOARD_URL, headers=auth("E_HR"))
    assert resp.status_code == 200
    assert resp.json()["data"]["date"] == date.today().isoformat()


# ---------------------------------------------------------------------------
# 部门出勤率 / 缺勤率 + 异常员工清单（需求补充 2026-12-17）
# ---------------------------------------------------------------------------


def test_summary_includes_absence_rate(client):
    summary = _dashboard(client)["summary"]
    assert summary["absence_rate"] == pytest.approx(1 / 7, abs=1e-4)


def test_department_attendance_stats_include_rates(client):
    rows = {row["department_name"]: row for row in _dashboard(client)["department_attendance_stats"]}
    biz = rows["业务部"]
    assert biz["expected_count"] == 4
    assert biz["actual_count"] == 4
    assert biz["absent_count"] == 0
    assert biz["attendance_rate"] == pytest.approx(1.0, abs=1e-4)
    assert biz["absence_rate"] == pytest.approx(0.0, abs=1e-4)
    assert biz["late_count"] == 1
    assert biz["early_leave_count"] == 1
    assert biz["missing_punch_count"] == 1
    assert biz["total_hours"] == pytest.approx(24.67, abs=0.01)

    other = rows["其他部门"]
    assert other["expected_count"] == 1
    assert other["actual_count"] == 0
    assert other["absent_count"] == 1
    assert other["attendance_rate"] == pytest.approx(0.0, abs=1e-4)
    assert other["absence_rate"] == pytest.approx(1.0, abs=1e-4)

    assert rows["人力资源部"]["attendance_rate"] == pytest.approx(1.0, abs=1e-4)
    assert rows["未分配部门"]["attendance_rate"] == pytest.approx(1.0, abs=1e-4)


def test_abnormal_employees_lists_only_anomalous_employees(client):
    rows = _dashboard(client)["abnormal_employees"]
    by_emp = {row["employee_id"]: row for row in rows}
    assert set(by_emp) == {"E_EMP1", "E_EMP2", "E_SOLO", "E_OTHER"}
    assert by_emp["E_EMP1"]["status"] == "迟到"
    assert by_emp["E_EMP1"]["department_name"] == "业务部"
    assert by_emp["E_EMP2"]["status"] == "早退"
    assert by_emp["E_SOLO"]["status"] == "缺卡"
    assert by_emp["E_OTHER"]["status"] == "旷工"
    assert by_emp["E_OTHER"]["anomaly_types"] == ["missing_punch"]
    assert by_emp["E_EMP1"]["check_in_time"] == _epoch(9, 20)
    for name in ("E_HR", "E_ADMIN", "E_LEADER", "E_REST", "E_LEFT"):
        assert name not in by_emp


def test_department_filter_limits_rates_and_abnormal_employees(client):
    data = _dashboard(client, department_id="D_BIZ")
    assert [row["department_name"] for row in data["department_attendance_stats"]] == ["业务部"]
    assert data["department_attendance_stats"][0]["expected_count"] == 4
    assert {row["employee_id"] for row in data["abnormal_employees"]} == {
        "E_EMP1",
        "E_EMP2",
        "E_SOLO",
    }


# ---------------------------------------------------------------------------
# 当日未结算（Todo）不计旷工（2026-12-17 修复：休息员工当日被误判旷工）
# ---------------------------------------------------------------------------


def test_todo_pending_records_are_not_counted_as_absent(client, org):
    """飞书当日未结算记录（Todo/Todo，含休息员工）不能判旷工/计入应出勤。"""
    from datetime import date as _date

    pending_emp = Employee(id="E_TODO", name="待结算员工", department_id="D_BIZ")
    pending_emp.employment_status = "active"
    pending_emp.account_status = "enabled"
    org.add(pending_emp)
    org.flush()
    org.add(
        AttendanceRecord(
            employee_id="E_TODO",
            work_date=DAY,
            shift_seq=0,
            task_shift_type=0,
            check_in_result="Todo",
            check_out_result="Todo",
            check_in_time=None,
            check_out_time=None,
            anomaly_types=[],
        )
    )
    org.flush()

    data = _dashboard(client)
    summary = data["summary"]
    assert summary["expected_count"] == 7
    assert summary["actual_count"] == 6
    assert summary["absent_count"] == 1
    assert all(row["employee_id"] != "E_TODO" for row in data["abnormal_employees"])
    detail = {row["employee_id"]: row for row in data["records"]}
    assert detail["E_TODO"]["status"] == "待打卡"
    biz = {row["department_name"]: row for row in data["department_attendance_stats"]}
    assert biz["业务部"]["expected_count"] == 4
    assert biz["业务部"]["absent_count"] == 0
    ranking = data["work_hours_ranking"]
    assert all(row["employee_id"] != "E_TODO" for row in ranking)


def test_lack_todo_without_punch_is_pending_not_absent(client, org):
    """当日 Lack/Todo 且无打卡（排班休息当日也可能是这种结果）不算旷工。"""
    emp = Employee(id="E_TODO2", name="休息待结算", department_id="D_BIZ")
    emp.employment_status = "active"
    emp.account_status = "enabled"
    org.add(emp)
    org.flush()
    org.add(
        AttendanceRecord(
            employee_id="E_TODO2",
            work_date=DAY,
            shift_seq=0,
            task_shift_type=0,
            check_in_result="Lack",
            check_out_result="Todo",
            check_in_time=None,
            check_out_time=None,
            anomaly_types=["missing_punch"],
        )
    )
    org.flush()

    data = _dashboard(client)
    assert data["summary"]["expected_count"] == 7
    assert data["summary"]["absent_count"] == 1
    assert all(row["employee_id"] != "E_TODO2" for row in data["abnormal_employees"])
    detail = {row["employee_id"]: row for row in data["records"]}
    assert detail["E_TODO2"]["status"] == "待打卡"


def test_detail_records_include_shift_time_column(client):
    records = _dashboard(client)["records"]
    by_emp = {row["employee_id"]: row for row in records}
    assert by_emp["E_HR"]["shift_time"] == "09:00-18:00"
    assert by_emp["E_SOLO"]["shift_time"] == "09:00-18:00"
    # 无排班/未配置班次时间：返回 null，前端显示「未排班」
    assert by_emp["E_LEADER"]["shift_time"] is None
    assert by_emp["E_REST"]["shift_time"] is None


def test_detail_shift_time_respects_department_filter(client):
    data = _dashboard(client, department_id="D_BIZ")
    by_emp = {row["employee_id"]: row for row in data["records"]}
    assert by_emp["E_SOLO"]["shift_time"] == "09:00-18:00"
    assert by_emp["E_LEADER"]["shift_time"] is None
    assert "E_HR" not in by_emp


def test_shift_time_only_one_end_present_returns_null(db, org):
    from backend.app.services.attendance_management import build_management_dashboard

    emp = db.query(Employee).filter(Employee.id == "E_EMP1").one()
    assert emp is not None
    rec = db.query(AttendanceRecord).filter(AttendanceRecord.employee_id == "E_EMP1").one()
    rec.check_in_shift_time = _epoch(9)
    rec.check_out_shift_time = None
    db.flush()
    data = build_management_dashboard(db, DAY)
    row = next(r for r in data["records"] if r["employee_id"] == "E_EMP1")
    assert row["shift_time"] is None


def test_drilldowns_match_card_counts(client):
    data = _dashboard(client)
    summary = data["summary"]
    drill = data["drilldowns"]
    assert len(drill["attendance_rate"]) == summary["actual_count"]
    assert len(drill["actual_count"]) == summary["actual_count"]
    assert len(drill["absence_rate"]) == summary["absent_count"]
    assert len(drill["absent_count"]) == summary["absent_count"]
    assert len(drill["expected_count"]) == summary["expected_count"]
    assert len(drill["late_count"]) == summary["late_count"]
    assert len(drill["early_leave_count"]) == summary["early_leave_count"]
    assert len(drill["missing_punch_count"]) == summary["missing_punch_count"]
    assert {row["employee_id"] for row in drill["late_count"]} == {"E_EMP1"}
    assert {row["employee_id"] for row in drill["early_leave_count"]} == {"E_EMP2"}
    assert {row["employee_id"] for row in drill["missing_punch_count"]} == {"E_SOLO", "E_OTHER"}
    assert {row["employee_id"] for row in drill["absent_count"]} == {"E_OTHER"}
    assert {row["employee_id"] for row in drill["attendance_rate"]} == {
        row["employee_id"] for row in drill["actual_count"]
    }


def test_drilldown_rows_include_required_fields_and_anomaly_detail(client):
    drill = _dashboard(client)["drilldowns"]
    late = drill["late_count"][0]
    assert late["employee_name"] == "主管甲"
    assert late["department_name"] == "业务部"
    assert "position" in late
    assert late["shift_time"] == "09:00-18:00"
    assert late["check_in_time"] == _epoch(9, 20)
    assert late["check_out_time"] == _epoch(18)
    assert "迟到 20 分钟" in late["anomaly_detail"]

    early = drill["early_leave_count"][0]
    assert "早退 120 分钟" in early["anomaly_detail"]

    missing = next(
        row for row in drill["missing_punch_count"] if row["employee_id"] == "E_SOLO"
    )
    assert "缺下班卡" in missing["anomaly_detail"]

    absent = drill["absent_count"][0]
    assert "旷工" in absent["anomaly_detail"]

    hr = next(row for row in drill["attendance_rate"] if row["employee_id"] == "E_HR")
    assert hr["position"] == "HR专员"
    assert hr["shift_time"] == "09:00-18:00"
    assert hr["anomaly_detail"] == "正常"


def test_drilldowns_respect_department_filter_and_empty_metrics(client):
    data = _dashboard(client, department_id="D_BIZ")
    summary = data["summary"]
    drill = data["drilldowns"]
    assert len(drill["late_count"]) == summary["late_count"] == 1
    assert {row["employee_id"] for row in drill["expected_count"]} == {
        "E_LEADER",
        "E_EMP1",
        "E_EMP2",
        "E_SOLO",
    }
    hr_data = _dashboard(client, department_id="D_HR")
    assert hr_data["summary"]["late_count"] == 0
    assert hr_data["drilldowns"]["late_count"] == []
    assert hr_data["drilldowns"]["absent_count"] == []
