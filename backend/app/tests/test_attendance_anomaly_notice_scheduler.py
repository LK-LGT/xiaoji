"""调度线程：目标日期、补跑、锁、状态（2026-12-11）。"""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from backend.app.core.config import settings
from backend.app.domain.attendance_notice_models import AttendanceAnomalyNoticeRun
from backend.app.services import attendance_anomaly_notice_scheduler as scheduler
from backend.app.services import job_lock_service
from backend.app.tests.attendance_notice_test_utils import (
    FakeNoticeClient,
    add_employee,
    add_record,
)

D = date(2026, 12, 10)
NOW = datetime(2026, 12, 11, 10, 0)


@pytest.fixture(autouse=True)
def _reset_scheduler(monkeypatch):
    monkeypatch.setattr(scheduler, "_thread", None)
    scheduler._state.clear()
    scheduler._state.update(
        {
            "started": False,
            "last_run_at": None,
            "last_finished_at": None,
            "last_result": None,
            "last_error": "",
            "last_work_date": None,
            "last_summary": {},
            "run_count": 0,
            "skip_count": 0,
            "consecutive_failures": 0,
        }
    )
    scheduler._stop_event.clear()
    yield
    scheduler._stop_event.set()


def test_target_dates_bootstrap_only_yesterday(db):
    assert scheduler._target_dates(db, NOW.date(), NOW) == [D]


def test_target_dates_catchup_marks_old_days_skipped(db, monkeypatch):
    monkeypatch.setattr(settings, "attendance_anomaly_notice_catchup_days", 2)
    db.add(AttendanceAnomalyNoticeRun(work_date=date(2026, 12, 7), status="done"))
    db.commit()

    dates = scheduler._target_dates(db, NOW.date(), NOW)

    assert dates == [date(2026, 12, 9), D]
    skipped = db.scalar(
        select(AttendanceAnomalyNoticeRun).where(
            AttendanceAnomalyNoticeRun.work_date == date(2026, 12, 8)
        )
    )
    assert skipped is not None
    assert skipped.status == "skipped"
    assert skipped.started_at == NOW - timedelta(hours=8)
    assert skipped.finished_at == NOW - timedelta(hours=8)


def test_should_run_after_configured_time(monkeypatch):
    monkeypatch.setattr(settings, "attendance_anomaly_notice_hour", 10)
    monkeypatch.setattr(settings, "attendance_anomaly_notice_minute", 0)

    assert scheduler._should_run(datetime(2026, 12, 11, 9, 59)) is False
    assert scheduler._should_run(datetime(2026, 12, 11, 10, 0)) is True


def test_run_once_sends_for_yesterday(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, work_date=D, anomaly_types=["late"])
    client = FakeNoticeClient()

    result = scheduler.run_once(now=NOW, db=db, client=client)

    assert result["status"] == "ok"
    assert len(client.sent) == 1
    run = db.scalar(
        select(AttendanceAnomalyNoticeRun).where(
            AttendanceAnomalyNoticeRun.work_date == D
        )
    )
    assert run is not None and run.status == "done"


def test_lock_occupied_skips(db, monkeypatch):
    monkeypatch.setattr(job_lock_service, "acquire_job_lock", lambda *a, **k: False)
    client = FakeNoticeClient()

    result = scheduler._run_once_with_lock(now=NOW, db=db, client=client)

    assert result["status"] == "skipped_locked"
    assert client.sent == []


def test_run_once_without_feishu_returns_error(db, monkeypatch):
    monkeypatch.setattr(settings, "attendance_anomaly_notice_enabled", True)
    monkeypatch.setattr(settings, "feishu_app_id", "")
    monkeypatch.setattr(settings, "feishu_app_secret", "")

    result = scheduler.run_once(now=NOW, db=db, client=None)

    assert result["status"] == "error"
    assert result["error"] == "feishu_not_configured"


def test_status_fields(monkeypatch):
    monkeypatch.setattr(settings, "attendance_anomaly_notice_hour", 10)
    monkeypatch.setattr(settings, "attendance_anomaly_notice_minute", 0)
    monkeypatch.setattr(settings, "attendance_anomaly_notice_catchup_days", 2)
    monkeypatch.setattr(settings, "attendance_anomaly_notice_max_attempts", 3)

    status = scheduler.get_scheduler_status()

    assert status["hour"] == 10
    assert status["minute"] == 0
    assert status["catchupDays"] == 2
    assert status["maxAttempts"] == 3
    assert "enabled" in status
    assert "running" in status


def test_start_disabled_does_not_create_thread(monkeypatch):
    monkeypatch.setattr(settings, "attendance_anomaly_notice_enabled", False)

    scheduler.start()

    assert scheduler._thread is None


def test_run_once_disabled_does_not_send(db, monkeypatch):
    """开关关闭时，手动入口也不能真发飞书。"""
    e = add_employee(db)
    add_record(db, employee_id=e.id, work_date=D, anomaly_types=["late"])
    fake = FakeNoticeClient()
    monkeypatch.setattr(settings, "attendance_anomaly_notice_enabled", False)
    monkeypatch.setattr(scheduler, "_build_client", lambda: fake)

    result = scheduler.run_once(now=NOW, db=db, client=None)

    assert result["status"] == "disabled"
    assert fake.sent == []
