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
from backend.app.domain.shift_models import EmployeeShiftDay
from backend.app.domain.workday_models import WorkdayRule
from backend.app.main import app
from backend.app.routes.auth import ROLE_UI_PERMISSIONS
from backend.app.services.access_control import (
    PermissionAction,
    build_access_context,
)

DAY = date(2026, 12, 10)
DASHBOARD_URL = "/v1/attendance/management/dashboard"
UI_PERMISSION = "system:attendance-management:view"


def _epoch_on(day: date, hour: int, minute: int = 0) -> int:
    """本地时区指定日期 HH:MM 的 epoch 秒（与飞书打卡时间同单位）。"""
    local_tz = datetime.now().astimezone().tzinfo
    return int(
        datetime(day.year, day.month, day.day, hour, minute, tzinfo=local_tz).timestamp()
    )


def _epoch(hour: int, minute: int = 0) -> int:
    return _epoch_on(DAY, hour, minute)


def _shift_day(emp_id: str, day: date = DAY, *, work: bool = True) -> EmployeeShiftDay:
    return EmployeeShiftDay(
        employee_id=emp_id,
        work_date=day,
        shift_id="S1" if work else "0",
        is_workday=work,
    )


def _active_employee(emp_id: str, name: str, dept_id: str | None = "D_BIZ") -> Employee:
    emp = Employee(id=emp_id, name=name, department_id=dept_id)
    emp.employment_status = "active"
    emp.account_status = "enabled"
    return emp


def _attendance_record(
    emp_id: str,
    day: date,
    *,
    in_result: str | None = "Todo",
    out_result: str | None = "Todo",
    check_in: int | None = None,
    check_out: int | None = None,
    shift_in: int | None = None,
    shift_out: int | None = None,
    anomalies: list[str] | None = None,
) -> AttendanceRecord:
    return AttendanceRecord(
        employee_id=emp_id,
        work_date=day,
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
    for emp_id in (
        "E_HR",
        "E_ADMIN",
        "E_LEADER",
        "E_EMP1",
        "E_EMP2",
        "E_SOLO",
        "E_OTHER",
    ):
        db.add(_shift_day(emp_id))
    db.add(_shift_day("E_REST", work=False))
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


def test_summary_metrics_follow_schedule_based_status(client):
    data = _dashboard(client)
    summary = data["summary"]
    # 应出勤 = 当日有正式排班且非请假免打卡的在职员工（未排班/休息/离职不计）
    assert summary["expected_count"] == 7
    assert summary["actual_count"] == 6
    assert summary["late_count"] == 1
    assert summary["early_leave_count"] == 1
    assert summary["missing_punch_count"] == 1
    # 旷工 = 有排班但当天上下班均无实际打卡时间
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
# 按排班状态的互斥判定（2026-12-18 重做）
# ---------------------------------------------------------------------------


def test_unscheduled_employee_shows_unassigned_and_not_counted(client, org):
    org.add(_active_employee("E_UNSCHED", "未排班员工"))
    org.flush()
    org.add(_attendance_record("E_UNSCHED", DAY))
    org.flush()

    data = _dashboard(client)
    summary = data["summary"]
    assert summary["expected_count"] == 7
    assert summary["actual_count"] == 6
    assert summary["absent_count"] == 1
    assert summary["missing_punch_count"] == 1
    assert all(
        row["employee_id"] != "E_UNSCHED" for row in data["abnormal_employees"]
    )
    detail = {row["employee_id"]: row for row in data["records"]}
    assert detail["E_UNSCHED"]["status"] == "未排班"
    assert detail["E_UNSCHED"]["shift_time"] is None
    biz = {row["department_name"]: row for row in data["department_attendance_stats"]}
    assert biz["业务部"]["expected_count"] == 4
    assert biz["业务部"]["absent_count"] == 0
    all_expected = {
        row["employee_id"] for row in data["drilldowns"]["expected_count"]
    }
    assert "E_UNSCHED" not in all_expected


def test_explicit_rest_schedule_excluded_from_expected(client, org):
    org.add(_active_employee("E_REST2", "公休员工"))
    org.flush()
    org.add(
        EmployeeShiftDay(
            employee_id="E_REST2",
            work_date=DAY,
            shift_id="0",
            is_workday=True,
        )
    )
    org.add(
        _attendance_record(
            "E_REST2", DAY, in_result="NoNeedCheck", out_result="NoNeedCheck"
        )
    )
    org.flush()

    data = _dashboard(client)
    assert data["summary"]["expected_count"] == 7
    detail = {row["employee_id"]: row for row in data["records"]}
    assert detail["E_REST2"]["status"] == "休息"


def test_rest_schedule_with_punch_shows_attendance(client, org):
    """旧口径：排休但实际打卡上班，计入实际出勤并展示工时，不再隐藏为休息。"""
    org.add(_active_employee("E_REST3", "排休上班员工", "D_OTHER"))
    org.flush()
    org.add(
        EmployeeShiftDay(
            employee_id="E_REST3",
            work_date=DAY,
            shift_id="0",
            is_workday=False,
        )
    )
    org.add(
        _attendance_record(
            "E_REST3",
            DAY,
            in_result="Normal",
            out_result="Normal",
            check_in=_epoch(10),
            check_out=_epoch(18),
        )
    )
    org.flush()

    data = _dashboard(client)
    summary = data["summary"]
    assert summary["expected_count"] == 7
    assert summary["actual_count"] == 7
    assert summary["rest_day_count"] == 1
    detail = {row["employee_id"]: row for row in data["records"]}
    assert detail["E_REST3"]["status"] == "休息日上班"
    assert detail["E_REST3"]["work_hours"] == 8.0
    actual_ids = {row["employee_id"] for row in data["drilldowns"]["actual_count"]}
    assert "E_REST3" in actual_ids
    assert summary["leave_count"] == 1


def test_leave_on_formal_schedule_is_exempt_and_excluded(client, org):
    org.add(_active_employee("E_LEAVE", "请假员工"))
    org.flush()
    org.add(_shift_day("E_LEAVE"))
    org.add(
        _attendance_record(
            "E_LEAVE",
            DAY,
            in_result="NoNeedCheck",
            out_result="NoNeedCheck",
            shift_in=_epoch(9),
            shift_out=_epoch(18),
            anomalies=["leave"],
        )
    )
    org.flush()

    data = _dashboard(client)
    summary = data["summary"]
    assert summary["expected_count"] == 7
    assert summary["absent_count"] == 1
    assert summary["missing_punch_count"] == 1
    all_abnormal = {row["employee_id"] for row in data["abnormal_employees"]}
    assert "E_LEAVE" not in all_abnormal
    all_expected = {
        row["employee_id"] for row in data["drilldowns"]["expected_count"]
    }
    assert "E_LEAVE" not in all_expected
    detail = {row["employee_id"]: row for row in data["records"]}
    assert detail["E_LEAVE"]["status"] == "请假/免打卡"
    assert detail["E_LEAVE"]["shift_time"] == "09:00-18:00"


def test_today_incomplete_punch_is_pending_not_absent(org):
    from backend.app.services.attendance_management import build_management_dashboard

    today = date.today()
    org.add(_active_employee("E_TODAY0", "今日未打卡"))
    org.add(_active_employee("E_TODAY1", "今日只打上班卡"))
    org.flush()
    org.add(_shift_day("E_TODAY0", today))
    org.add(_shift_day("E_TODAY1", today))
    org.add(
        _attendance_record(
            "E_TODAY1",
            today,
            in_result="Normal",
            out_result="Todo",
            check_in=_epoch_on(today, 9),
            shift_in=_epoch_on(today, 9),
            shift_out=_epoch_on(today, 18),
        )
    )
    org.flush()

    data = build_management_dashboard(org, today)
    summary = data["summary"]
    assert summary["expected_count"] == 2
    assert summary["actual_count"] == 1
    assert summary["absent_count"] == 0
    assert summary["missing_punch_count"] == 0
    # 缺勤 = 应出勤但无任何打卡：当日尚未打卡也计入缺勤率与缺勤名单，但不计旷工
    assert summary["absence_rate"] == pytest.approx(0.5, abs=1e-4)
    assert {
        row["employee_id"] for row in data["drilldowns"]["absence_rate"]
    } == {"E_TODAY0"}
    assert data["drilldowns"]["absent_count"] == []
    dept_rows = {row["department_name"]: row for row in data["department_attendance_stats"]}
    dept_row = next(row for row in dept_rows.values() if row["expected_count"] == 2)
    assert dept_row["absent_count"] == 1
    assert dept_row["absence_rate"] == pytest.approx(0.5, abs=1e-4)
    assert data["abnormal_employees"] == []
    detail = {row["employee_id"]: row for row in data["records"]}
    assert detail["E_TODAY0"]["status"] == "待打上班卡"
    assert detail["E_TODAY0"]["id"] is None
    assert detail["E_TODAY1"]["status"] == "待打下班卡"
    pending_rows = {
        row["employee_id"]: row for row in data["drilldowns"]["expected_count"]
    }
    assert set(pending_rows) == {"E_TODAY0", "E_TODAY1"}
    assert pending_rows["E_TODAY0"]["anomaly_detail"] == "待打上班卡"
    assert pending_rows["E_TODAY1"]["anomaly_detail"] == "待打下班卡"


def test_legacy_classifier_splits_pending_and_respects_no_need_checkout():
    from backend.app.services.attendance_management import (
        classify_attendance_status,
        schedule_state,
    )

    today = date(2026, 12, 18)
    shift = _shift_day("E1", today)

    no_punch = classify_attendance_status(
        shift,
        [_attendance_record("E1", today)],
        target_date=today,
        today=today,
    )
    assert no_punch == "待打上班卡"

    checked_in = classify_attendance_status(
        shift,
        [
            _attendance_record(
                "E1",
                today,
                in_result="Normal",
                out_result="Todo",
                check_in=_epoch_on(today, 9),
                shift_in=_epoch_on(today, 9),
                shift_out=_epoch_on(today, 18),
            )
        ],
        target_date=today,
        today=today,
    )
    assert checked_in == "待打下班卡"

    # 下班端无需打卡：沿用原有 NoNeedCheck 规则处理，不强行显示待打下班卡
    out_waived = classify_attendance_status(
        shift,
        [
            _attendance_record(
                "E1",
                today,
                in_result="Normal",
                out_result="NoNeedCheck",
                check_in=_epoch_on(today, 9),
                shift_in=_epoch_on(today, 9),
                shift_out=_epoch_on(today, 18),
            )
        ],
        target_date=today,
        today=today,
    )
    assert out_waived == "请假/免打卡"
    assert schedule_state(shift) == "work"


def test_past_day_late_check_in_with_missing_checkout_is_late(client, org):
    org.add(_active_employee("E_LATE_MISSING", "迟到缺下班卡"))
    org.flush()
    org.add(_shift_day("E_LATE_MISSING"))
    org.add(
        _attendance_record(
            "E_LATE_MISSING",
            DAY,
            in_result="Late",
            out_result="Lack",
            check_in=_epoch(9, 20),
            check_out=None,
            shift_in=_epoch(9),
            shift_out=_epoch(18),
            anomalies=["late", "missing_punch"],
        )
    )
    org.flush()

    data = _dashboard(client)
    summary = data["summary"]
    assert summary["late_count"] == 2
    assert summary["missing_punch_count"] == 1
    detail = {row["employee_id"]: row for row in data["records"]}
    assert detail["E_LATE_MISSING"]["status"] == "迟到"
    abnormal = {row["employee_id"]: row for row in data["abnormal_employees"]}
    assert abnormal["E_LATE_MISSING"]["status"] == "迟到"


def test_past_day_early_leave_with_missing_checkin_is_early(client, org):
    org.add(_active_employee("E_EARLY_MISSING", "早退缺上班卡"))
    org.flush()
    org.add(_shift_day("E_EARLY_MISSING"))
    org.add(
        _attendance_record(
            "E_EARLY_MISSING",
            DAY,
            in_result="Lack",
            out_result="Early",
            check_in=None,
            check_out=_epoch(16),
            shift_in=_epoch(9),
            shift_out=_epoch(18),
            anomalies=["early_leave", "missing_punch"],
        )
    )
    org.flush()

    data = _dashboard(client)
    assert data["summary"]["early_leave_count"] == 2
    assert data["summary"]["missing_punch_count"] == 1
    detail = {row["employee_id"]: row for row in data["records"]}
    assert detail["E_EARLY_MISSING"]["status"] == "早退"


def test_scheduled_employee_without_record_is_absent_with_synthetic_row(client, org):
    org.add(_active_employee("E_NOREC", "有排班无记录"))
    org.flush()
    org.add(_shift_day("E_NOREC"))
    org.flush()

    data = _dashboard(client)
    summary = data["summary"]
    assert summary["expected_count"] == 8
    assert summary["actual_count"] == 6
    assert summary["absent_count"] == 2
    detail = {row["employee_id"]: row for row in data["records"]}
    assert detail["E_NOREC"]["status"] == "旷工"
    assert detail["E_NOREC"]["id"] is None
    assert detail["E_NOREC"]["shift_time"] is None
    abnormal = {row["employee_id"]: row for row in data["abnormal_employees"]}
    assert abnormal["E_NOREC"]["status"] == "旷工"
    absent_drill = {row["employee_id"]: row for row in data["drilldowns"]["absent_count"]}
    assert absent_drill["E_NOREC"]["anomaly_detail"] == "旷工"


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


def test_same_minute_with_extra_seconds_is_not_late_or_early(client, org):
    org.add(_active_employee("E_SECONDS", "秒级打卡员工"))
    org.flush()
    org.add(_shift_day("E_SECONDS"))
    org.add(
        _attendance_record(
            "E_SECONDS",
            DAY,
            in_result="Normal",
            out_result="Normal",
            check_in=_epoch(9) + 45,
            check_out=_epoch(18) + 30,
            shift_in=_epoch(9),
            shift_out=_epoch(18),
        )
    )
    org.flush()

    data = _dashboard(client)
    detail = {row["employee_id"]: row for row in data["records"]}
    assert detail["E_SECONDS"]["status"] == "正常"
    assert data["summary"]["late_count"] == 1
    assert data["summary"]["early_leave_count"] == 1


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
    assert {row["employee_id"] for row in drill["missing_punch_count"]} == {"E_SOLO"}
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


# ---------------------------------------------------------------------------
# 当日休假（休息日 / 事假 / 年假）
# ---------------------------------------------------------------------------


def _leave_rule(
    emp_id: str,
    description: str,
    *,
    day: date = DAY,
    status: int = 1,
    version_no: int = 1,
) -> WorkdayRule:
    return WorkdayRule(
        rule_date=day,
        rule_type="LEAVE",
        employee_id=emp_id,
        description=description,
        status=status,
        version_no=version_no,
    )


def test_leave_summary_counts_rest_day_personal_and_annual(client, org):
    baseline = _dashboard(client)["summary"]
    assert baseline["leave_count"] == 1
    assert baseline["rest_day_count"] == 1
    assert baseline["personal_leave_count"] == 0
    assert baseline["annual_leave_count"] == 0

    org.add(_active_employee("E_PERSONAL", "事假员工"))
    org.add(_active_employee("E_ANNUAL", "年假员工", dept_id="D_OTHER"))
    org.flush()
    org.add(_shift_day("E_PERSONAL"))
    org.add(_shift_day("E_ANNUAL"))
    org.add(_leave_rule("E_PERSONAL", "事假"))
    org.add(_leave_rule("E_ANNUAL", "带薪年假"))
    # 即使年假员工当天有迟到打卡，也不计入迟到/异常统计
    org.add(
        _attendance_record(
            "E_ANNUAL",
            DAY,
            in_result="Late",
            check_in=_epoch(9, 20),
            check_out=_epoch(18),
            shift_in=_epoch(9),
            shift_out=_epoch(18),
            anomalies=["late"],
        )
    )
    org.flush()

    data = _dashboard(client)
    summary = data["summary"]
    assert summary["leave_count"] == 3
    assert summary["rest_day_count"] == 1
    assert summary["personal_leave_count"] == 1
    assert summary["annual_leave_count"] == 1
    assert summary["expected_count"] == 7
    assert summary["actual_count"] == 6
    assert summary["late_count"] == 1
    assert summary["early_leave_count"] == 1
    assert summary["missing_punch_count"] == 1
    assert summary["absent_count"] == 1

    leave_rows = data["drilldowns"]["leave_count"]
    assert len(leave_rows) == 3
    by_type = {row["leave_type"]: row for row in leave_rows}
    assert set(by_type) == {"休息日", "事假", "年假"}
    assert by_type["休息日"]["employee_id"] == "E_REST"
    assert by_type["事假"]["employee_id"] == "E_PERSONAL"
    assert by_type["年假"]["employee_id"] == "E_ANNUAL"
    assert by_type["事假"]["department_name"] == "业务部"
    for row in leave_rows:
        for key in (
            "employee_name",
            "department_name",
            "position",
            "leave_type",
            "leave_time",
        ):
            assert key in row
        assert row["leave_time"] == "全天"

    detail = {row["employee_id"]: row for row in data["records"]}
    assert detail["E_PERSONAL"]["status"] == "请假/免打卡"
    assert detail["E_ANNUAL"]["status"] == "请假/免打卡"

    abnormal = {row["employee_id"] for row in data["abnormal_employees"]}
    assert "E_PERSONAL" not in abnormal
    assert "E_ANNUAL" not in abnormal
    for metric in (
        "late_count",
        "early_leave_count",
        "missing_punch_count",
        "absent_count",
    ):
        ids = {row["employee_id"] for row in data["drilldowns"][metric]}
        assert "E_PERSONAL" not in ids
        assert "E_ANNUAL" not in ids


def test_leave_counts_follow_department_and_date_filter(client, org):
    org.add(_active_employee("E_PERSONAL", "事假员工"))
    org.add(_active_employee("E_ANNUAL", "年假员工", dept_id="D_OTHER"))
    org.flush()
    org.add(_shift_day("E_PERSONAL"))
    org.add(_shift_day("E_ANNUAL"))
    org.add(_leave_rule("E_PERSONAL", "事假"))
    org.add(_leave_rule("E_ANNUAL", "年假"))
    org.flush()

    biz = _dashboard(client, department_id="D_BIZ")["summary"]
    assert biz["leave_count"] == 1
    assert biz["rest_day_count"] == 0
    assert biz["personal_leave_count"] == 1
    assert biz["annual_leave_count"] == 0

    other = _dashboard(client, department_id="D_OTHER")["summary"]
    assert other["leave_count"] == 2
    assert other["rest_day_count"] == 1
    assert other["personal_leave_count"] == 0
    assert other["annual_leave_count"] == 1

    empty_day = _dashboard(
        client,
        date=(DAY - timedelta(days=1)).isoformat(),
        department_id="D_BIZ",
    )
    assert empty_day["summary"]["leave_count"] == 0
    assert empty_day["summary"]["rest_day_count"] == 0
    assert empty_day["summary"]["personal_leave_count"] == 0
    assert empty_day["summary"]["annual_leave_count"] == 0
    assert empty_day["drilldowns"]["leave_count"] == []


def test_disabled_or_non_target_leave_rules_not_counted(client, org):
    org.add(_active_employee("E_DISABLED", "停用年假规则员工"))
    org.add(_active_employee("E_SICK", "病假员工"))
    org.flush()
    org.add(_shift_day("E_DISABLED"))
    org.add(_shift_day("E_SICK"))
    org.add(_leave_rule("E_DISABLED", "年假", status=0))
    org.add(_leave_rule("E_SICK", "病假"))
    org.flush()

    data = _dashboard(client)
    assert data["summary"]["leave_count"] == 1
    assert data["summary"]["rest_day_count"] == 1
    assert data["summary"]["personal_leave_count"] == 0
    assert data["summary"]["annual_leave_count"] == 0
    assert {
        row["employee_id"] for row in data["drilldowns"]["leave_count"]
    } == {"E_REST"}
