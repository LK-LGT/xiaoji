"""月度考勤核对审核通过后的余休结转（天→小时）与次月抵扣（2027-01-02）。"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from backend.app.domain.attendance_period_models import AttendanceMonthReconcile
from backend.app.domain.models import AttendanceRecord
from backend.app.domain.shift_models import EmployeeShiftDay
from backend.app.domain.workday_models import RULE_TYPE_LEAVE, WorkdayRule
from backend.app.services import attendance_period_notice as apn
from backend.app.services import attendance_rest_balance as arb
from backend.app.services import attendance_template_export as bat
from backend.app.tests.attendance_notice_test_utils import add_employee

LOCAL_TZ = timezone(timedelta(hours=8))


def _epoch(day: date, hour: int, minute: int) -> int:
    return int(datetime(day.year, day.month, day.day, hour, minute, tzinfo=LOCAL_TZ).timestamp())


def _schedule(db, employee_id: str, day: date, *, workday: bool) -> None:
    db.add(
        EmployeeShiftDay(
            employee_id=employee_id,
            work_date=day,
            shift_id="7433807226931970052" if workday else "0",
            is_workday=workday,
            group_id="grp_1",
            source="feishu",
            synced_at=datetime(2026, 12, 16, 9, 0),
        )
    )


def _normal_day(db, employee_id: str, day: date) -> None:
    db.add(
        AttendanceRecord(
            id=f"{employee_id}-{day.isoformat()}-0",
            employee_id=employee_id,
            work_date=day,
            shift_seq=0,
            check_in_result="Normal",
            check_out_result="Normal",
            check_in_shift_time=_epoch(day, 10, 0),
            check_out_shift_time=_epoch(day, 19, 0),
            check_in_time=_epoch(day, 10, 0),
            check_out_time=_epoch(day, 19, 0),
            anomaly_types=[],
        )
    )


def _rest_day(db, employee_id: str, day: date, *, leave: bool = False) -> None:
    db.add(
        AttendanceRecord(
            id=f"{employee_id}-{day.isoformat()}-0",
            employee_id=employee_id,
            work_date=day,
            shift_seq=0,
            check_in_result="NoNeedCheck",
            check_out_result="NoNeedCheck",
            check_in_result_supplement="Leave" if leave else None,
            check_out_result_supplement="Leave" if leave else None,
            anomaly_types=["leave"],
        )
    )


def _seed_december(db, employee_id: str = "E_RB", name: str = "王五"):
    employee = add_employee(db, id=employee_id, name=name, open_id=f"ou_{employee_id}")
    rest_days = {date(2026, 12, 6), date(2026, 12, 25), date(2026, 12, 31)}
    for offset in range(31):
        day = date(2026, 12, 1 + offset)
        if day in rest_days:
            _schedule(db, employee.id, day, workday=False)
            _rest_day(db, employee.id, day)
        else:
            _schedule(db, employee.id, day, workday=True)
            _normal_day(db, employee.id, day)
    db.commit()
    return employee


def test_approved_month_carries_remaining_rest_days_to_hours(db):
    employee = _seed_december(db)
    db.add(
        AttendanceMonthReconcile(
            employee_id=employee.id,
            period_key="2026-12",
            period_start=date(2026, 12, 1),
            period_end=date(2026, 12, 31),
            status="confirmed",
        )
    )
    db.commit()

    result = arb.approve_and_carry(
        db, "2026-12", approved_by="hr_1", now=datetime(2027, 1, 3, 9, 0)
    )
    assert result["approved"] == 1
    assert result["skipped_unconfirmed"] == 0
    assert result["target_period_key"] == "2027-01"
    item = result["items"][0]
    # 12 月余休 1 天，每日 9 小时 → 结转 9 小时
    assert item["carry_days"] == 1.0
    assert item["daily_hours"] == 9.0
    assert item["carry_hours"] == 9.0

    # 重复审核幂等
    again = arb.approve_and_carry(
        db, "2026-12", approved_by="hr_1", now=datetime(2027, 1, 3, 10, 0)
    )
    assert again["approved"] == 0
    assert again["skipped_existing"] == 1
    rows = arb.list_balances(db, "2027-01")
    assert len(rows) == 1
    assert rows[0]["carry_hours"] == 9.0
    assert rows[0]["deducted_hours"] == 0.0
    assert rows[0]["remaining_hours"] == 9.0


def test_unconfirmed_employee_is_not_carried(db):
    employee = _seed_december(db)
    db.add(
        AttendanceMonthReconcile(
            employee_id=employee.id,
            period_key="2026-12",
            period_start=date(2026, 12, 1),
            period_end=date(2026, 12, 31),
            status="pending",
        )
    )
    db.commit()
    result = arb.approve_and_carry(
        db, "2026-12", approved_by="hr_1", now=datetime(2027, 1, 3, 9, 0)
    )
    assert result["approved"] == 0
    assert result["skipped_unconfirmed"] == 1
    assert arb.list_balances(db, "2027-01") == []


def test_next_month_leave_deducts_carried_hours(db):
    employee = _seed_december(db)
    db.add(
        AttendanceMonthReconcile(
            employee_id=employee.id,
            period_key="2026-12",
            period_start=date(2026, 12, 1),
            period_end=date(2026, 12, 31),
            status="confirmed",
        )
    )
    db.commit()
    arb.approve_and_carry(
        db, "2026-12", approved_by="hr_1", now=datetime(2027, 1, 3, 9, 0)
    )

    # 1 月：1 天请假（工作日规则 LEAVE），其余工作日正常出勤
    db.add(
        WorkdayRule(
            rule_date=date(2027, 1, 4),
            rule_type=RULE_TYPE_LEAVE,
            employee_id=employee.id,
            force_report=False,
            description="个人请假",
        )
    )
    for offset in range(31):
        day = date(2027, 1, 1 + offset)
        if day.weekday() == 6:
            _schedule(db, employee.id, day, workday=False)
            _rest_day(db, employee.id, day)
        elif day == date(2027, 1, 4):
            _schedule(db, employee.id, day, workday=True)
            _rest_day(db, employee.id, day, leave=True)
        else:
            _schedule(db, employee.id, day, workday=True)
            _normal_day(db, employee.id, day)
    db.commit()

    rows = arb.list_balances(db, "2027-01")
    assert rows[0]["leave_days"] == 1
    assert rows[0]["deducted_hours"] == 9.0
    assert rows[0]["remaining_hours"] == 0.0

    period = apn.build_employee_period(
        db, employee, date(2027, 1, 1), date(2027, 1, 31), no_shift=False
    )
    report = bat.collect_template_report(db, period, employee_name=employee.name)
    assert report.carry_hours == 9.0
    assert report.carry_deducted_hours == 9.0
    assert report.carry_remaining_hours == 0.0
    assert "上月结转余休 9 小时（1 天×9 小时）" in report.remark
    assert "本月请假抵扣 9 小时" in report.remark
    assert "余休结余 0 小时" in report.remark

    export = bat.build_template_export(db, period, employee_name=employee.name)
    from io import BytesIO

    from openpyxl import load_workbook

    sheet = load_workbook(BytesIO(export.content))["考勤"]
    assert "上月结转余休 9 小时" in sheet["AU3"].value
