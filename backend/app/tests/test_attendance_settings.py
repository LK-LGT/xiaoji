"""考勤设置（人事部管理员工作台可配置，2027-01-02）。"""
from __future__ import annotations

from datetime import date

import pytest

from backend.app.domain.models import Department
from backend.app.services import attendance_period_notice as apn
from backend.app.services import attendance_settings as aset
from backend.app.services import attendance_template_export as bat
from backend.app.services.attendance_rule_config import no_shift_department_ids
from backend.app.tests.attendance_notice_test_utils import add_employee
from backend.app.tests.test_attendance_template_export import (
    _add_normal_day,
    _add_rest_day,
    _add_schedule,
)


def _depts(db):
    db.add(Department(id="D_BF", name="版房"))
    db.add(Department(id="D_AI", name="AI技术部"))
    db.add(Department(id="D_BF_SUB", name="版房二组", parent_id="D_BF"))
    db.commit()


def test_defaults_fall_back_to_code_and_env(db):
    _depts(db)
    data = aset.load_settings(db)
    assert data.rest_mode == "weekly"
    assert data.rest_weekday == 6
    assert data.default_daily_hours == 9.0
    assert data.no_shift_department_ids is None

    view = aset.serialize_settings(db)
    assert view["noShiftFromEnv"] is True
    assert "D_BF" in view["noShiftDepartmentIds"]


def test_save_settings_validates_payload(db):
    _depts(db)
    with pytest.raises(aset.AttendanceSettingError):
        aset.save_settings(db, {"restMode": "bad"})
    with pytest.raises(aset.AttendanceSettingError):
        aset.save_settings(db, {"restMode": "weekly", "restWeekday": 7})
    with pytest.raises(aset.AttendanceSettingError):
        aset.save_settings(db, {"restMode": "fixed", "fixedRestDays": 40})
    with pytest.raises(aset.AttendanceSettingError):
        aset.save_settings(db, {"restMode": "weekly", "defaultDailyHours": 0})
    with pytest.raises(aset.AttendanceSettingError):
        aset.save_settings(db, {"restMode": "weekly", "noShiftDepartmentIds": ["D_NOPE"]})


def test_no_shift_departments_override_env(db):
    _depts(db)
    assert "D_BF" in no_shift_department_ids(db)
    assert "D_BF_SUB" in no_shift_department_ids(db)
    assert "D_AI" not in no_shift_department_ids(db)

    aset.save_settings(db, {"restMode": "weekly", "noShiftDepartmentIds": []})
    assert no_shift_department_ids(db) == set()

    aset.save_settings(db, {"restMode": "weekly", "noShiftDepartmentIds": ["D_AI"]})
    assert "D_AI" in no_shift_department_ids(db)
    assert "D_BF" not in no_shift_department_ids(db)


def _seed_full_december(db):
    employee = add_employee(db, id="E_CFG", name="李凯", open_id="ou_cfg")
    db.commit()
    rest_days = {date(2026, 12, 6), date(2026, 12, 13), date(2026, 12, 20), date(2026, 12, 27)}
    for offset in range(31):
        day = date(2026, 12, 1 + offset)
        if day in rest_days:
            _add_schedule(db, employee.id, day, is_workday=False)
            _add_rest_day(db, employee.id, day)
        else:
            _add_schedule(db, employee.id, day, is_workday=True)
            _add_normal_day(db, employee.id, day, check_in=(10, 0), check_out=(19, 0))
    db.commit()
    return employee


def test_rest_mode_switch_changes_report_immediately(db):
    employee = _seed_full_december(db)
    period = apn.build_employee_period(
        db, employee, date(2026, 12, 1), date(2026, 12, 31), no_shift=False
    )

    # 默认 weekly 周日 → 4 个周日，应出勤 27
    report = bat.collect_template_report(db, period, employee_name="李凯")
    assert report.scheduled_rest_count == 4
    assert report.expected_count == 27

    # 改成周四 → 12 月有 5 个周四 → 现月休 5，应出勤 26
    aset.save_settings(db, {"restMode": "weekly", "restWeekday": 3})
    db.commit()
    report = bat.collect_template_report(db, period, employee_name="李凯")
    assert report.scheduled_rest_count == 5
    assert report.expected_count == 26

    # 改成按排班表 → 排班休息 4 天
    aset.save_settings(db, {"restMode": "schedule"})
    db.commit()
    report = bat.collect_template_report(db, period, employee_name="李凯")
    assert report.scheduled_rest_count == 4

    # 改成固定 6 天
    aset.save_settings(db, {"restMode": "fixed", "fixedRestDays": 6})
    db.commit()
    report = bat.collect_template_report(db, period, employee_name="李凯")
    assert report.scheduled_rest_count == 6
    assert report.expected_count == 25


def test_default_daily_hours_setting_applies_when_no_shift_window(db):
    employee = add_employee(db, id="E_HRS", name="小王", open_id="ou_hrs")
    db.commit()
    # 无班次时段的记录（只有打卡时间），默认 9h → 改成 8h 后缺勤/班内时长随之变化
    from backend.app.domain.models import AttendanceRecord
    from backend.app.tests.test_attendance_template_export import _epoch

    for day in (date(2026, 12, 1), date(2026, 12, 2)):
        db.add(
            AttendanceRecord(
                id=f"E_HRS-{day.isoformat()}-0",
                employee_id=employee.id,
                work_date=day,
                shift_seq=0,
                check_in_result="Normal",
                check_out_result="Normal",
                check_in_time=_epoch(day, 9, 0),
                check_out_time=_epoch(day, 18, 0),
                anomaly_types=[],
            )
        )
    db.commit()
    period = apn.build_employee_period(
        db, employee, date(2026, 12, 1), date(2026, 12, 2), no_shift=False
    )
    report = bat.collect_template_report(db, period, employee_name="小王")
    assert report.daily_hours == 9.0
    assert report.in_shift_hours == 18.0

    aset.save_settings(db, {"restMode": "weekly", "defaultDailyHours": 8.0})
    db.commit()
    report = bat.collect_template_report(db, period, employee_name="小王")
    assert report.daily_hours == 8.0
    assert report.in_shift_hours == 16.0


def test_employee_alternating_big_small_week_override(db):
    """员工个人大小周：大周休周六+周日，小周休周日，按基准周交替。"""
    _depts(db)
    employee = _seed_full_december(db)
    employee.department_id = "D_AI"
    db.commit()
    # 2026-12-07 所在周（12-07~12-13）为大周：大周 12/12,12/13；小周 12/06、12/20；
    # 12/21~12/27 大周 12/26,12/27；12/28~01/03 大周但周末不在 12 月 → 合计 6 天
    aset.save_rest_rule(
        db,
        {
            "scopeType": "employee",
            "scopeId": employee.id,
            "restMode": "alternating",
            "bigRestWeekdays": [5, 6],
            "smallRestWeekdays": [6],
            "anchorDate": "2026-12-07",
            "anchorBig": True,
        },
    )
    db.commit()
    period = apn.build_employee_period(
        db, employee, date(2026, 12, 1), date(2026, 12, 31), no_shift=False
    )
    report = bat.collect_template_report(db, period, employee_name="李凯")
    assert report.scheduled_rest_count == 6
    assert report.expected_count == 25


def test_rest_rule_priority_employee_over_department_over_global(db):
    _depts(db)
    aset.save_rest_rule(
        db,
        {"scopeType": "department", "scopeId": "D_AI", "restMode": "weekly", "restWeekday": 0},
    )
    db.commit()
    e1 = add_employee(db, id="E_R1", name="甲", open_id="ou_r1")
    e1.department_id = "D_AI"
    e2 = add_employee(db, id="E_R2", name="乙", open_id="ou_r2")
    e2.department_id = "D_AI"
    db.commit()
    aset.save_rest_rule(
        db, {"scopeType": "employee", "scopeId": e1.id, "restMode": "fixed", "fixedRestDays": 8}
    )
    db.commit()

    r1 = aset.resolve_rest_rule(db, e1.id, e1.department_id)
    r2 = aset.resolve_rest_rule(db, e2.id, e2.department_id)
    assert r1.source == "employee"
    assert r1.rest_mode == "fixed" and r1.fixed_rest_days == 8
    assert r2.source == "department"
    # 2026-12 有 4 个周一 → 部门规则按周一单休 = 4 天
    from backend.app.services.attendance_settings import count_full_month_rest_days

    days = [date(2026, 12, 1) + __import__("datetime").timedelta(days=i) for i in range(31)]
    assert count_full_month_rest_days(r2, days, set(), schedule_rest_days=0, total_days=31) == 4
    assert count_full_month_rest_days(r1, days, set(), schedule_rest_days=0, total_days=31) == 8

    rules = aset.list_rest_rules(db)
    assert len(rules) == 2
    dept_rule = next(item for item in rules if item["scopeType"] == "department")
    assert aset.delete_rest_rule(db, dept_rule["id"]) is True
    db.commit()
    r2 = aset.resolve_rest_rule(db, e2.id, e2.department_id)
    assert r2.source == "global"


def test_rest_rule_requires_anchor_for_alternating(db):
    _depts(db)
    employee = add_employee(db, id="E_R3", name="丙", open_id="ou_r3")
    db.commit()
    with pytest.raises(aset.AttendanceSettingError):
        aset.save_rest_rule(
            db, {"scopeType": "employee", "scopeId": employee.id, "restMode": "alternating"}
        )


def test_rest_rule_position_scope_and_no_rest_fixed_zero(db):
    """支持按「岗位」配置不同休息制度，以及无休（固定 0 天）；优先级 员工 > 岗位 > 部门。"""
    _depts(db)
    aset.save_rest_rule(
        db,
        {"scopeType": "department", "scopeId": "D_AI", "restMode": "weekly", "restWeekday": 6},
    )
    a = add_employee(db, id="E_P1", name="分拣甲", open_id="ou_p1")
    a.department_id = "D_AI"
    a.position = "仓库-分拣"
    b = add_employee(db, id="E_P2", name="分拣乙", open_id="ou_p2")
    b.department_id = "D_AI"
    b.position = "仓库-分拣"
    c = add_employee(db, id="E_P3", name="财务主管丙", open_id="ou_p3")
    c.department_id = "D_AI"
    c.position = "财务主管"
    db.commit()

    saved = aset.save_rest_rule(
        db,
        {"scopeType": "position", "scopeId": "仓库-分拣", "restMode": "fixed", "fixedRestDays": 1},
    )
    assert saved["scopeType"] == "position"
    assert saved["scopeName"] == "仓库-分拣"
    aset.save_rest_rule(
        db,
        {"scopeType": "employee", "scopeId": a.id, "restMode": "fixed", "fixedRestDays": 0},
    )
    aset.save_rest_rule(
        db,
        {"scopeType": "position", "scopeId": "财务主管", "restMode": "alternating",
         "anchorDate": "2026-12-07", "anchorBig": True, "restWeekday": 6,
         "bigRestWeekdays": [5, 6], "smallRestWeekdays": [6]},
    )
    db.commit()

    ea = aset.resolve_rest_rule(db, a.id, a.department_id, a.position)
    eb = aset.resolve_rest_rule(db, b.id, b.department_id, b.position)
    ec = aset.resolve_rest_rule(db, c.id, c.department_id, c.position)
    assert ea.source == "employee" and ea.rest_mode == "fixed" and ea.fixed_rest_days == 0
    assert eb.source == "position" and eb.rest_mode == "fixed" and eb.fixed_rest_days == 1
    assert ec.source == "position" and ec.rest_mode == "alternating"
    # 岗位不存在时拒绝保存
    with pytest.raises(aset.AttendanceSettingError):
        aset.save_rest_rule(
            db, {"scopeType": "position", "scopeId": "不存在岗位", "restMode": "fixed", "fixedRestDays": 1}
        )
