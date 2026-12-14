"""考勤周期提醒（周/月/核对）模型与配置（2026-12-14）。"""
from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError

from backend.app.core.config import settings
from backend.app.domain.attendance_period_models import (
    AttendanceMonthDispute,
    AttendanceMonthReconcile,
    AttendancePeriodNoticeLog,
)
from backend.app.domain.models import Employee


def _employee(db, emp_id: str = "E1", name: str = "张三") -> Employee:
    employee = Employee(
        id=emp_id, name=name, employment_status="active", account_status="enabled"
    )
    db.add(employee)
    db.commit()
    return employee


def test_tables_registered():
    assert AttendancePeriodNoticeLog.__tablename__ == "attendance_period_notice_log"
    assert AttendanceMonthReconcile.__tablename__ == "attendance_month_reconcile"
    assert AttendanceMonthDispute.__tablename__ == "attendance_month_dispute"


def test_period_notice_log_is_unique_per_employee_period(db):
    _employee(db)
    db.add(
        AttendancePeriodNoticeLog(
            notice_type="weekly",
            period_key="2026-W46",
            employee_id="E1",
            period_start=date(2026, 11, 16),
            period_end=date(2026, 11, 22),
        )
    )
    db.commit()
    db.add(
        AttendancePeriodNoticeLog(
            notice_type="weekly",
            period_key="2026-W46",
            employee_id="E1",
            period_start=date(2026, 11, 16),
            period_end=date(2026, 11, 22),
        )
    )
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_period_notice_log_same_employee_different_type_allowed(db):
    _employee(db)
    db.add(
        AttendancePeriodNoticeLog(
            notice_type="weekly",
            period_key="2026-11",
            employee_id="E1",
            period_start=date(2026, 11, 16),
            period_end=date(2026, 11, 22),
        )
    )
    db.add(
        AttendancePeriodNoticeLog(
            notice_type="monthly",
            period_key="2026-11",
            employee_id="E1",
            period_start=date(2026, 11, 1),
            period_end=date(2026, 11, 27),
        )
    )
    db.commit()
    assert db.query(AttendancePeriodNoticeLog).count() == 2


def test_period_notice_log_defaults(db):
    _employee(db)
    log = AttendancePeriodNoticeLog(
        notice_type="monthly",
        period_key="2026-11",
        employee_id="E1",
        period_start=date(2026, 11, 1),
        period_end=date(2026, 11, 27),
    )
    db.add(log)
    db.commit()
    assert log.status == "pending"
    assert log.attempts == 0
    assert log.summary == {}
    assert log.sent_at is None


def test_reconcile_unique_per_employee_period(db):
    _employee(db)
    db.add(AttendanceMonthReconcile(employee_id="E1", period_key="2026-11"))
    db.commit()
    db.add(AttendanceMonthReconcile(employee_id="E1", period_key="2026-11"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_reconcile_defaults(db):
    _employee(db)
    row = AttendanceMonthReconcile(employee_id="E1", period_key="2026-11")
    db.add(row)
    db.commit()
    assert row.status == "pending"
    assert row.dispute_count == 0
    assert row.confirmed_at is None
    assert row.locked_at is None


def test_dispute_allows_multiple_days(db):
    _employee(db)
    db.add(
        AttendanceMonthDispute(
            employee_id="E1",
            period_key="2026-11",
            work_date=date(2026, 11, 1),
            reason="rest",
            source="card",
        )
    )
    db.add(
        AttendanceMonthDispute(
            employee_id="E1",
            period_key="2026-11",
            work_date=date(2026, 11, 7),
            reason="rest",
            source="chat",
        )
    )
    db.commit()
    assert db.query(AttendanceMonthDispute).count() == 2
    row = db.query(AttendanceMonthDispute).first()
    assert row.status == "pending"
    assert row.note is None


def test_period_notice_config_defaults():
    assert settings.attendance_period_notice_enabled is False
    assert settings.attendance_period_notice_hour == 10
    assert settings.attendance_weekly_notice_weekday == 0
    assert settings.attendance_monthly_notice_day == 28
    assert settings.attendance_monthly_notice_end_day == 27
    assert settings.attendance_reconcile_notice_day == 2
    assert settings.attendance_reconcile_deadline_day == 5
    assert settings.attendance_reconcile_lock_after_days == 3
    assert settings.attendance_no_shift_departments == "版房,直播部,仓储部,客服部"
    assert settings.attendance_period_notice_catchup_days == 2
    assert settings.attendance_period_notice_max_attempts == 3
