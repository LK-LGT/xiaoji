"""周期口径与考勤判定（2026-12-14）。

纯查询 + 纯判定的测试，不碰调度、不发飞书。
"""
from __future__ import annotations

from datetime import date

import pytest

from backend.app.domain.models import AttendanceRecord, Department
from backend.app.services.attendance_period_notice import (
    build_employee_period,
    build_periods,
    is_no_shift_employee,
    month_bounds,
    no_shift_department_ids,
    period_key,
    reconcile_bounds,
    week_bounds,
)
from backend.app.tests.attendance_notice_test_utils import add_employee, epoch


def add_dept(db, dept_id: str, name: str, parent_id: str | None = None) -> Department:
    dept = Department(id=dept_id, name=name, parent_id=parent_id, active=True)
    db.add(dept)
    db.commit()
    return dept


def add_record(
    db,
    *,
    employee_id: str,
    work_date: date,
    shift_seq: int = 0,
    task_shift_type: int = 0,
    anomaly_types: list[str] | None = None,
    check_in_time: int | None = None,
    check_out_time: int | None = None,
    check_in_result: str | None = "Normal",
    check_out_result: str | None = "Normal",
    check_in_shift_time: int | None = None,
    check_out_shift_time: int | None = None,
) -> AttendanceRecord:
    record = AttendanceRecord(
        id=f"{employee_id}-{work_date.isoformat()}-{shift_seq}",
        employee_id=employee_id,
        work_date=work_date,
        shift_seq=shift_seq,
        task_shift_type=task_shift_type,
        anomaly_types=anomaly_types or [],
        check_in_result=check_in_result,
        check_out_result=check_out_result,
        check_in_time=check_in_time,
        check_out_time=check_out_time,
        check_in_shift_time=check_in_shift_time or epoch(9, 0, work_date),
        check_out_shift_time=check_out_shift_time or epoch(18, 0, work_date),
    )
    db.add(record)
    db.commit()
    return record


# ---------------------------------------------------------------------------
# 周期边界
# ---------------------------------------------------------------------------


def test_week_bounds_monday_and_sunday():
    # 2026-11-23 是周一
    assert week_bounds(date(2026, 11, 23)) == (date(2026, 11, 16), date(2026, 11, 22))
    # 周中也指向前一周
    assert week_bounds(date(2026, 11, 26)) == (date(2026, 11, 16), date(2026, 11, 22))


def test_week_bounds_year_rollover():
    # 2026-01-01 是周四 → 上周 2025-12-22 ~ 2025-12-28
    assert week_bounds(date(2026, 1, 1)) == (date(2025, 12, 22), date(2025, 12, 28))
    # 2027-01-04 是周一 → 上周跨年 2026-12-28 ~ 2027-01-03
    assert week_bounds(date(2027, 1, 4)) == (date(2026, 12, 28), date(2027, 1, 3))


def test_month_bounds_uses_first_to_27():
    assert month_bounds(date(2026, 11, 28)) == (date(2026, 11, 1), date(2026, 11, 27))
    # 2 月没有 27 号以上问题；短月按月末收敛
    assert month_bounds(date(2027, 2, 28), end_day=30) == (
        date(2027, 2, 1),
        date(2027, 2, 28),
    )


def test_reconcile_bounds_is_last_month_full():
    assert reconcile_bounds(date(2026, 12, 2)) == (
        date(2026, 11, 1),
        date(2026, 11, 30),
    )
    # 1 月 → 上一年 12 月
    assert reconcile_bounds(date(2026, 1, 2)) == (
        date(2025, 12, 1),
        date(2025, 12, 31),
    )


def test_period_key_formats():
    assert period_key("weekly", date(2026, 11, 16)) == "2026-W47"
    assert period_key("monthly", date(2026, 11, 1)) == "2026-11"
    assert period_key("reconcile", date(2026, 11, 1)) == "2026-11"


# ---------------------------------------------------------------------------
# 无排班部门判定
# ---------------------------------------------------------------------------


def test_no_shift_matches_subtree(db):
    add_dept(db, "D_WAREHOUSE", "仓储部")
    add_dept(db, "D_GZ", "广州分部", "D_WAREHOUSE")
    add_dept(db, "D_PACK", "包装小组", "D_GZ")
    add_dept(db, "D_SHIP", "发货分拣打包组", "D_GZ")
    add_dept(db, "D_NIGHT", "晚班发货小组", "D_SHIP")
    add_dept(db, "D_RD", "研发部")

    ids = no_shift_department_ids(db)

    assert {"D_WAREHOUSE", "D_GZ", "D_PACK", "D_SHIP", "D_NIGHT"} <= ids
    assert "D_RD" not in ids


def test_is_no_shift_employee(db):
    add_dept(db, "D_BANGFANG", "版房")
    add_dept(db, "D_ZY", "纸样组", "D_BANGFANG")
    e1 = add_employee(db, id="E1", department_id="D_ZY")
    e2 = add_employee(db, id="E2", open_id="ou_2", department_id=None)

    assert is_no_shift_employee(db, e1.department_id) is True
    assert is_no_shift_employee(db, e2.department_id) is False


# ---------------------------------------------------------------------------
# 有排班部门：迟到/早退/缺卡分钟数与文案
# ---------------------------------------------------------------------------


def test_late_minutes_from_shift_time(db):
    e = add_employee(db)
    add_record(
        db,
        employee_id=e.id,
        work_date=date(2026, 11, 16),
        anomaly_types=["late"],
        check_in_time=epoch(9, 18, date(2026, 11, 16)),
        check_out_time=epoch(19, 20, date(2026, 11, 16)),
    )

    period = build_employee_period(
        db, e, date(2026, 11, 16), date(2026, 11, 22), no_shift=False
    )

    day = period.days[0]
    assert day.abnormal is True
    assert day.label == "迟到 18 分钟"
    assert period.counts["late"] == 1


def test_early_leave_minutes(db):
    e = add_employee(db)
    add_record(
        db,
        employee_id=e.id,
        work_date=date(2026, 11, 16),
        anomaly_types=["early_leave"],
        check_in_time=epoch(8, 55, date(2026, 11, 16)),
        check_out_time=epoch(17, 10, date(2026, 11, 16)),
    )

    period = build_employee_period(
        db, e, date(2026, 11, 16), date(2026, 11, 22), no_shift=False
    )

    assert period.days[0].label == "早退 50 分钟"


def test_missing_punch_side_labels(db):
    e = add_employee(db)
    add_record(
        db,
        employee_id=e.id,
        work_date=date(2026, 11, 16),
        anomaly_types=["missing_punch"],
        check_in_result="Lack",
        check_out_result="Normal",
        check_out_time=epoch(19, 3, date(2026, 11, 16)),
    )
    add_record(
        db,
        employee_id=e.id,
        work_date=date(2026, 11, 17),
        anomaly_types=["missing_punch"],
        check_in_result="Normal",
        check_out_result="Lack",
        check_in_time=epoch(9, 5, date(2026, 11, 17)),
    )
    add_record(
        db,
        employee_id=e.id,
        work_date=date(2026, 11, 18),
        anomaly_types=["missing_punch"],
        check_in_result="Lack",
        check_out_result="Lack",
    )

    period = build_employee_period(
        db, e, date(2026, 11, 16), date(2026, 11, 22), no_shift=False
    )

    assert [d.label for d in period.days] == ["缺上班卡", "缺下班卡", "缺上下班卡"]


def test_normal_and_leave_day(db):
    e = add_employee(db)
    add_record(
        db,
        employee_id=e.id,
        work_date=date(2026, 11, 16),
        anomaly_types=[],
        check_in_time=epoch(8, 58, date(2026, 11, 16)),
        check_out_time=epoch(19, 1, date(2026, 11, 16)),
    )
    add_record(
        db,
        employee_id=e.id,
        work_date=date(2026, 11, 17),
        anomaly_types=["leave"],
        check_in_result="NoNeedCheck",
        check_out_result="NoNeedCheck",
    )

    period = build_employee_period(
        db, e, date(2026, 11, 16), date(2026, 11, 22), no_shift=False
    )

    assert [d.label for d in period.days] == ["正常", "休息（免打卡）"]
    assert period.absent_days == ()
    assert period.counts["normal"] == 1
    assert period.counts["rest"] == 1


# ---------------------------------------------------------------------------
# 无排班部门：只看上下班卡是否存在
# ---------------------------------------------------------------------------


def test_no_shift_normal_only_checks_presence(db):
    e = add_employee(db)
    add_record(
        db,
        employee_id=e.id,
        work_date=date(2026, 11, 16),
        anomaly_types=["late"],
        check_in_time=epoch(10, 30, date(2026, 11, 16)),
        check_out_time=epoch(19, 40, date(2026, 11, 16)),
    )

    period = build_employee_period(
        db, e, date(2026, 11, 16), date(2026, 11, 22), no_shift=True
    )

    day = period.days[0]
    assert day.label == "正常"
    assert day.abnormal is False
    assert "迟到" not in day.label


def test_no_shift_missing_one_side(db):
    e = add_employee(db)
    add_record(
        db,
        employee_id=e.id,
        work_date=date(2026, 11, 16),
        check_in_time=epoch(9, 2, date(2026, 11, 16)),
        check_out_time=None,
    )
    add_record(
        db,
        employee_id=e.id,
        work_date=date(2026, 11, 17),
        check_in_time=None,
        check_out_time=epoch(18, 31, date(2026, 11, 17)),
    )

    period = build_employee_period(
        db, e, date(2026, 11, 16), date(2026, 11, 22), no_shift=True
    )

    assert [d.label for d in period.days] == ["缺下班卡", "缺上班卡"]
    assert len(period.absent_days) == 2
    assert period.counts["missing"] == 2


def test_no_shift_no_punch_record(db):
    e = add_employee(db)
    add_record(
        db,
        employee_id=e.id,
        work_date=date(2026, 11, 16),
        anomaly_types=["missing_punch"],
        check_in_result="Lack",
        check_out_result="Lack",
    )

    period = build_employee_period(
        db, e, date(2026, 11, 16), date(2026, 11, 22), no_shift=True
    )

    assert period.days[0].label == "无打卡记录"
    assert period.days[0].abnormal is True


def test_no_shift_noneedcheck_is_rest(db):
    e = add_employee(db)
    add_record(
        db,
        employee_id=e.id,
        work_date=date(2026, 11, 16),
        anomaly_types=["leave"],
        check_in_result="NoNeedCheck",
        check_out_result="NoNeedCheck",
    )

    period = build_employee_period(
        db, e, date(2026, 11, 16), date(2026, 11, 22), no_shift=True
    )

    assert period.days[0].label == "休息（免打卡）"
    assert period.days[0].abnormal is False


# ---------------------------------------------------------------------------
# 合并与候选
# ---------------------------------------------------------------------------


def test_multi_shift_same_day_merged(db):
    e = add_employee(db)
    add_record(
        db,
        employee_id=e.id,
        work_date=date(2026, 11, 16),
        shift_seq=0,
        anomaly_types=["late"],
        check_in_time=epoch(9, 12, date(2026, 11, 16)),
        check_out_time=epoch(19, 0, date(2026, 11, 16)),
    )
    add_record(
        db,
        employee_id=e.id,
        work_date=date(2026, 11, 16),
        shift_seq=1,
        task_shift_type=1,
        anomaly_types=["overtime"],
    )

    period = build_employee_period(
        db, e, date(2026, 11, 16), date(2026, 11, 22), no_shift=False
    )

    assert len(period.days) == 1
    assert period.days[0].label == "迟到 12 分钟"


def test_overtime_only_day_is_not_abnormal(db):
    e = add_employee(db)
    add_record(
        db,
        employee_id=e.id,
        work_date=date(2026, 11, 16),
        task_shift_type=1,
        anomaly_types=["overtime"],
    )

    period = build_employee_period(
        db, e, date(2026, 11, 16), date(2026, 11, 22), no_shift=False
    )

    assert period.absent_days == ()


def test_build_periods_only_active_with_records(db):
    active = add_employee(db, id="E1", name="张三")
    inactive = add_employee(
        db, id="E2", name="李四", open_id="ou_2", employment_status="inactive"
    )
    add_record(
        db,
        employee_id=active.id,
        work_date=date(2026, 11, 16),
        anomaly_types=["late"],
        check_in_time=epoch(9, 5, date(2026, 11, 16)),
        check_out_time=epoch(19, 0, date(2026, 11, 16)),
    )
    add_record(
        db,
        employee_id=inactive.id,
        work_date=date(2026, 11, 16),
        anomaly_types=["late"],
    )

    periods = build_periods(db, date(2026, 11, 16), date(2026, 11, 22))

    assert [p.employee.id for p in periods] == ["E1"]


def test_days_sorted_and_gaps_skipped(db):
    e = add_employee(db)
    add_record(
        db,
        employee_id=e.id,
        work_date=date(2026, 11, 20),
        anomaly_types=["late"],
        check_in_time=epoch(9, 30, date(2026, 11, 20)),
        check_out_time=epoch(19, 0, date(2026, 11, 20)),
    )
    add_record(
        db,
        employee_id=e.id,
        work_date=date(2026, 11, 18),
        anomaly_types=["late"],
        check_in_time=epoch(9, 10, date(2026, 11, 18)),
        check_out_time=epoch(19, 0, date(2026, 11, 18)),
    )

    period = build_employee_period(
        db, e, date(2026, 11, 16), date(2026, 11, 22), no_shift=False
    )

    assert [d.work_date.day for d in period.days] == [18, 20]
    assert period.days[0].weekday_label == "周三"


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2026, 11, 16), "周一"),
        (date(2026, 11, 22), "周日"),
    ],
)
def test_weekday_label(db, day, expected):
    e = add_employee(db)
    add_record(db, employee_id=e.id, work_date=day, anomaly_types=["late"])

    period = build_employee_period(db, e, day, day, no_shift=False)

    assert period.days[0].weekday_label == expected


def test_scheduled_missing_punch_counts_as_missing(db):
    """有排班缺卡按天计入 counts['missing']（卡片合计与日志 summary 都读这个键）。"""
    e = add_employee(db)
    add_record(
        db,
        employee_id=e.id,
        work_date=date(2026, 11, 16),
        anomaly_types=["missing_punch"],
        check_in_time=epoch(9, 5, date(2026, 11, 16)),
        check_out_time=None,
        check_in_result="Normal",
        check_out_result="Lack",
    )

    period = build_employee_period(
        db, e, date(2026, 11, 16), date(2026, 11, 22), no_shift=False
    )

    assert period.days[0].kind == "missing_punch"
    assert period.counts["missing"] == 1
    assert period.counts.get("missing_punch", 0) == 0


def test_scheduled_missing_punch_card_totals(db):
    from backend.app.services.feishu_card import _md_totals

    e = add_employee(db)
    add_record(
        db,
        employee_id=e.id,
        work_date=date(2026, 11, 16),
        anomaly_types=["missing_punch"],
        check_in_time=epoch(9, 5, date(2026, 11, 16)),
        check_out_time=None,
        check_in_result="Normal",
        check_out_result="Lack",
    )

    period = build_employee_period(
        db, e, date(2026, 11, 16), date(2026, 11, 22), no_shift=False
    )

    assert "缺卡 1 天" in _md_totals(period.counts, no_shift=False)


@pytest.mark.parametrize(
    ("judgment_status", "expected_label"),
    [("待打上班卡", "待打上班卡"), ("待打下班卡", "待打下班卡")],
)
def test_engine_day_status_keeps_pending_stage_label(judgment_status, expected_label):
    from backend.app.services.attendance_judgment import DayJudgment
    from backend.app.services.attendance_period_notice import _engine_day_status

    day = date(2026, 12, 18)
    status = _engine_day_status(day, DayJudgment(work_date=day, status=judgment_status), [])
    assert status.label == expected_label
    assert status.abnormal is False
    assert status.kind == "none"


def test_engine_day_status_shows_rest_work_label():
    from backend.app.services.attendance_judgment import DayJudgment
    from backend.app.services.attendance_period_notice import _engine_day_status

    day = date(2026, 12, 18)
    status = _engine_day_status(
        day,
        DayJudgment(work_date=day, status="休息日上班", actual=True, work_hours=8.0),
        [],
    )
    assert status.label == "休息日上班"
    assert status.abnormal is False
    assert status.kind == "normal"
