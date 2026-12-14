"""周期提醒调度（2026-12-14）：触发点、补跑、开关、锁。"""
from __future__ import annotations

from datetime import date, datetime

from backend.app.domain.attendance_period_models import AttendanceMonthReconcile
from backend.app.services import attendance_period_notice_scheduler as module
from backend.app.services.attendance_period_notice_scheduler import (
    due_jobs,
    get_scheduler_status,
    run_once,
)
from backend.app.tests.attendance_notice_test_utils import add_employee


class FakeCardClient:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict]] = []

    def send_card_message(self, receive_id: str, card: dict, **kwargs):
        self.sent.append((receive_id, card))
        return {"message_id": f"m{len(self.sent)}"}

    def close(self):
        pass


def add_late(db, employee_id: str, work_date: date) -> None:
    from backend.app.domain.models import AttendanceRecord

    db.add(
        AttendanceRecord(
            id=f"{employee_id}-{work_date.isoformat()}-0",
            employee_id=employee_id,
            work_date=work_date,
            shift_seq=0,
            anomaly_types=["late"],
            check_in_shift_time=int(
                datetime(work_date.year, work_date.month, work_date.day, 9, 0).timestamp()
            ),
            check_in_time=int(
                datetime(work_date.year, work_date.month, work_date.day, 9, 20).timestamp()
            ),
            check_out_shift_time=int(
                datetime(work_date.year, work_date.month, work_date.day, 19, 0).timestamp()
            ),
            check_out_time=int(
                datetime(work_date.year, work_date.month, work_date.day, 19, 5).timestamp()
            ),
        )
    )
    db.commit()


def kinds(now: datetime, *, db=None) -> list[tuple[str, str]]:
    return [(job.notice_type, job.period_key) for job in due_jobs(now, db=db)]


def test_due_jobs_monday_weekly(db):
    jobs = kinds(datetime(2026, 11, 23, 10, 0), db=db)  # 周一

    assert ("weekly", "2026-W47") in jobs


def test_no_job_before_hour(db):
    assert kinds(datetime(2026, 11, 23, 9, 30), db=db) == []


def test_due_jobs_28th_monthly(db):
    jobs = kinds(datetime(2026, 11, 28, 10, 0), db=db)

    assert ("monthly", "2026-11") in jobs
    monthly = [job for job in due_jobs(datetime(2026, 11, 28, 10, 0), db=db) if job.notice_type == "monthly"][0]
    assert monthly.start == date(2026, 11, 1)
    assert monthly.end == date(2026, 11, 27)


def test_due_jobs_2nd_reconcile(db):
    jobs = due_jobs(datetime(2026, 12, 2, 10, 0), db=db)

    reconcile = [job for job in jobs if job.notice_type == "reconcile"]
    assert reconcile and reconcile[0].period_key == "2026-11"
    assert reconcile[0].start == date(2026, 11, 1)
    assert reconcile[0].end == date(2026, 11, 30)


def test_due_jobs_remind_and_lock_days(db):
    add_employee(db, id="E1", open_id="ou_1")
    add_late(db, "E1", date(2026, 11, 3))
    db.add(
        AttendanceMonthReconcile(
            employee_id="E1", period_key="2026-11", status="pending"
        )
    )
    db.commit()

    remind = kinds(datetime(2026, 12, 5, 10, 0), db=db)
    lock = kinds(datetime(2026, 12, 8, 10, 0), db=db)

    assert ("remind", "2026-11") in remind
    assert ("lock", "2026-11") in [item for item in lock if item[0] == "lock"]


def test_confirmed_reconcile_is_not_reminded(db):
    db.add(
        AttendanceMonthReconcile(
            employee_id="E1", period_key="2026-11", status="confirmed"
        )
    )
    db.commit()

    assert ("remind", "2026-11") not in kinds(datetime(2026, 12, 5, 10, 0), db=db)


def test_catchup_after_missed_day(db):
    # 触发日是周一 11-23；11-24 才启动进程，仍应补齐上一周。
    jobs = kinds(datetime(2026, 11, 24, 10, 0), db=db)

    assert ("weekly", "2026-W47") in jobs


def test_catchup_window_expires(db):
    # 超过 catchup_days 就不补，避免把很旧的周期翻出来重发。
    jobs = kinds(datetime(2026, 11, 26, 10, 0), db=db)

    assert jobs == []


def test_run_once_disabled_does_not_send(db):
    add_employee(db, id="E1", open_id="ou_1")
    add_late(db, "E1", date(2026, 11, 17))
    client = FakeCardClient()

    result = run_once(now=datetime(2026, 11, 23, 10, 0), db=db, client=None)

    assert result["status"] == "disabled"
    assert client.sent == []
    assert db.query(AttendanceMonthReconcile).count() == 0


def test_run_once_sends_weekly_and_is_idempotent(db):
    add_employee(db, id="E1", open_id="ou_one")
    add_late(db, "E1", date(2026, 11, 17))
    client = FakeCardClient()

    first = run_once(now=datetime(2026, 11, 23, 10, 0), db=db, client=client)
    second = run_once(now=datetime(2026, 11, 23, 10, 5), db=db, client=client)

    assert first["status"] == "ok"
    assert first["results"][0]["sent"] == 1
    assert second["status"] == "skipped_no_jobs"
    assert len(client.sent) == 1


def test_lock_occupied_skips(db, monkeypatch):
    from backend.app.services.job_lock_service import (
        acquire_job_lock,
        release_job_lock,
    )

    assert acquire_job_lock(db, module.JOB_NAME, "other-holder", ttl_seconds=600)
    try:
        result = module._run_once_with_lock(
            now=datetime(2026, 11, 23, 10, 0), db=db, client=FakeCardClient()
        )
    finally:
        release_job_lock(db, module.JOB_NAME, "other-holder")

    assert result["status"] == "skipped_locked"
    assert get_scheduler_status()["skipCount"] >= 1


def test_scheduler_status_shape(db):
    status = get_scheduler_status()

    assert status["enabled"] is False
    assert status["hour"] == 10
    assert "running" in status


def _seed_notice_log(db, employee_id: str, *, status: str, attempts: int = 1) -> None:
    from backend.app.domain.attendance_period_models import AttendancePeriodNoticeLog

    db.add(
        AttendancePeriodNoticeLog(
            notice_type="weekly",
            period_key="2026-W47",
            employee_id=employee_id,
            period_start=date(2026, 11, 16),
            period_end=date(2026, 11, 22),
            status=status,
            attempts=attempts,
        )
    )
    db.commit()


def test_partial_failure_job_still_due(db):
    add_employee(db, id="E1", open_id="ou_one")
    add_employee(db, id="E2", open_id="ou_two")
    _seed_notice_log(db, "E1", status="sent")
    _seed_notice_log(db, "E2", status="failed", attempts=1)

    assert ("weekly", "2026-W47") in kinds(datetime(2026, 11, 23, 10, 0), db=db)


def test_run_once_retries_only_failed_recipient(db):
    add_employee(db, id="E1", open_id="ou_one")
    add_employee(db, id="E2", open_id="ou_two")
    add_late(db, "E1", date(2026, 11, 17))
    add_late(db, "E2", date(2026, 11, 17))
    _seed_notice_log(db, "E1", status="sent")
    _seed_notice_log(db, "E2", status="failed", attempts=1)
    client = FakeCardClient()

    result = run_once(now=datetime(2026, 11, 23, 10, 5), db=db, client=client)

    assert result["status"] == "ok"
    assert result["results"][0]["sent"] == 1
    assert [receive_id for receive_id, _ in client.sent] == ["ou_two"]


def test_failed_recipient_at_max_attempts_not_due(db):
    from backend.app.core.config import settings

    add_employee(db, id="E1", open_id="ou_one")
    add_employee(db, id="E2", open_id="ou_two")
    _seed_notice_log(db, "E1", status="sent")
    _seed_notice_log(
        db, "E2", status="failed", attempts=int(settings.attendance_period_notice_max_attempts)
    )

    assert ("weekly", "2026-W47") not in kinds(datetime(2026, 11, 23, 10, 0), db=db)


def test_remind_ignores_pending_from_other_period(db):
    db.add(
        AttendanceMonthReconcile(
            employee_id="E1", period_key="2026-10", status="pending"
        )
    )
    db.commit()

    assert ("remind", "2026-11") not in kinds(datetime(2026, 12, 5, 10, 0), db=db)
