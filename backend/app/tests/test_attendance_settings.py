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
