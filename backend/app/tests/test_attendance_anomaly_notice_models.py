"""考勤异常提醒模型与配置（2026-12-11）。"""
from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError

from backend.app.core.config import settings
from backend.app.domain.attendance_notice_models import (
    AttendanceAnomalyNoticeLog,
    AttendanceAnomalyNoticeRun,
)
from backend.app.domain.models import Employee


def test_tables_registered():
    assert AttendanceAnomalyNoticeRun.__tablename__ == "attendance_anomaly_notice_run"
    assert AttendanceAnomalyNoticeLog.__tablename__ == "attendance_anomaly_notice_log"


def test_run_work_date_is_unique(db):
    db.add(AttendanceAnomalyNoticeRun(work_date=date(2026, 12, 10)))
    db.commit()
    db.add(AttendanceAnomalyNoticeRun(work_date=date(2026, 12, 10)))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_log_employee_date_is_unique(db):
    db.add(Employee(id="E1", name="张三", employment_status="active", account_status="enabled"))
    db.commit()
    db.add(AttendanceAnomalyNoticeLog(work_date=date(2026, 12, 10), employee_id="E1"))
    db.commit()
    db.add(AttendanceAnomalyNoticeLog(work_date=date(2026, 12, 10), employee_id="E1"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_settings_default_off():
    assert settings.attendance_anomaly_notice_enabled is False
    assert settings.attendance_anomaly_notice_hour == 10
    assert settings.attendance_anomaly_notice_minute == 0
    assert settings.attendance_anomaly_notice_catchup_days == 2
    assert settings.attendance_anomaly_notice_max_attempts == 3
    assert settings.attendance_anomaly_notice_web_base_url == ""
