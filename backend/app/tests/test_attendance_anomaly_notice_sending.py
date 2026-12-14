"""单日处理：重同步、去重、补卡、重试（2026-12-11）。"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from sqlalchemy import select

from backend.app.domain.attendance_notice_models import (
    AttendanceAnomalyNoticeLog,
    AttendanceAnomalyNoticeRun,
)
from backend.app.domain.models import AttendanceRecord
from backend.app.services.attendance_anomaly_notice import process_date
from backend.app.services.feishu_client import FeishuError
from backend.app.tests.attendance_notice_test_utils import (
    FakeNoticeClient,
    add_employee,
    add_record,
)

D = date(2026, 12, 10)
NOW = datetime(2026, 12, 11, 10, 0)


def _log(db, employee_id="E1"):
    return db.scalar(
        select(AttendanceAnomalyNoticeLog).where(
            AttendanceAnomalyNoticeLog.work_date == D,
            AttendanceAnomalyNoticeLog.employee_id == employee_id,
        )
    )


def test_sends_once_and_marks_batch_done(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, anomaly_types=["late"])
    client = FakeNoticeClient()

    first = process_date(db, D, now=NOW, client=client)

    assert first["status"] == "done"
    assert first["sent"] == 1
    assert len(client.sent) == 1
    assert len(client.fetch_calls) == 1
    assert _log(db).sent_at == NOW - timedelta(hours=8)

    second = process_date(db, D, now=NOW, client=client)

    assert second["sent"] == 1
    assert len(client.sent) == 1
    assert len(client.fetch_calls) == 1


def test_corrected_before_send_is_skipped(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, anomaly_types=["late"])
    db.add(AttendanceAnomalyNoticeRun(work_date=D, status="running"))
    db.add(
        AttendanceAnomalyNoticeLog(
            work_date=D,
            employee_id=e.id,
            status="pending",
            anomaly_detail=[],
        )
    )
    db.commit()
    record = db.scalar(select(AttendanceRecord).where(AttendanceRecord.employee_id == e.id))
    record.anomaly_types = []
    db.commit()
    client = FakeNoticeClient()

    result = process_date(db, D, now=NOW, client=client)

    assert result["sent"] == 0
    assert result["skipped"] == 1
    assert _log(db).status == "skipped_corrected"
    assert client.sent == []


def test_corrected_after_send_does_not_resend(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, anomaly_types=["late"])
    client = FakeNoticeClient()
    process_date(db, D, now=NOW, client=client)
    record = db.scalar(select(AttendanceRecord).where(AttendanceRecord.employee_id == e.id))
    record.anomaly_types = []
    db.commit()

    process_date(db, D, now=NOW + timedelta(hours=1), client=client)

    assert len(client.sent) == 1


def test_missing_open_id_is_skipped(db):
    e = add_employee(db, open_id=None)
    add_record(db, employee_id=e.id, anomaly_types=["late"])
    client = FakeNoticeClient()

    result = process_date(db, D, now=NOW, client=client)

    assert result["sent"] == 0
    assert result["skipped"] == 1
    assert _log(db).status == "skipped_no_open_id"
    assert client.sent == []


def test_failure_is_retried_then_sent(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, anomaly_types=["late"])
    client = FakeNoticeClient(fail_times=1)

    first = process_date(db, D, now=NOW, client=client)

    log = _log(db)
    assert first["status"] == "running"
    assert log.status == "failed"
    assert log.attempts == 1
    assert log.next_attempt_at == NOW - timedelta(hours=8) + timedelta(minutes=2)

    second = process_date(db, D, now=NOW + timedelta(minutes=3), client=client)

    assert second["status"] == "done"
    assert second["sent"] == 1
    assert log.attempts == 2
    assert log.status == "sent"


def test_three_failures_are_terminal(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, anomaly_types=["late"])
    client = FakeNoticeClient(fail_times=3)

    result = None
    for offset in (0, 3, 15):
        result = process_date(db, D, now=NOW + timedelta(minutes=offset), client=client)

    log = _log(db)
    assert log.status == "failed"
    assert log.attempts == 3
    assert log.next_attempt_at is None
    assert result["status"] == "done"

    process_date(db, D, now=NOW + timedelta(minutes=30), client=client)
    assert log.attempts == 3
    assert len(client.sent) == 0


def test_sync_failure_does_not_block_send(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, anomaly_types=["late"])
    client = FakeNoticeClient(fetch_error=FeishuError("boom"))

    result = process_date(db, D, now=NOW, client=client)

    assert result["syncStatus"] == "partial"
    assert result["sent"] == 1
    assert len(client.sent) == 1


def test_stale_sending_is_not_resent(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, anomaly_types=["late"])
    db.add(
        AttendanceAnomalyNoticeLog(
            work_date=D,
            employee_id=e.id,
            status="sending",
            attempts=1,
            updated_at=NOW - timedelta(hours=8) - timedelta(minutes=11),
        )
    )
    db.commit()
    client = FakeNoticeClient()

    result = process_date(db, D, now=NOW, client=client)

    log = _log(db)
    assert result["status"] == "done"
    assert log.status == "failed"
    assert log.last_error == "unknown_outcome"
    assert log.attempts == 3
    assert client.sent == []


def test_recent_sending_is_not_treated_as_stale(db):
    """updated_at 是 UTC naive；本地 10:00 的 now 不能把它误判为 11 分钟前。"""
    e = add_employee(db)
    add_record(db, employee_id=e.id, anomaly_types=["late"])
    db.add(
        AttendanceAnomalyNoticeLog(
            work_date=D,
            employee_id=e.id,
            status="sending",
            attempts=1,
            updated_at=NOW - timedelta(hours=8) - timedelta(minutes=1),
        )
    )
    db.commit()
    client = FakeNoticeClient()

    result = process_date(db, D, now=NOW, client=client)

    assert result["status"] == "running"
    assert _log(db).status == "sending"
    assert client.sent == []


def test_no_candidates_marks_done(db):
    add_employee(db)
    client = FakeNoticeClient()

    result = process_date(db, D, now=NOW, client=client)

    assert result["status"] == "done"
    assert result["candidates"] == 0
    assert client.sent == []


def test_send_failure_logs_warning_without_sensitive_values(db, caplog):
    """逐人失败留 WARNING：只带 employee_id / work_date / attempt。"""
    add_employee(db, id="E1", name="张三", open_id="ou_secret_openid")
    add_record(db, employee_id="E1", anomaly_types=["late"])
    client = FakeNoticeClient(fail_times=1)

    with caplog.at_level(
        logging.WARNING,
        logger="backend.app.services.attendance_anomaly_notice",
    ):
        process_date(db, D, now=NOW, client=client)

    records = [
        r
        for r in caplog.records
        if r.name == "backend.app.services.attendance_anomaly_notice"
        and r.levelno == logging.WARNING
    ]
    assert records, "发送失败未记录 WARNING"
    text = records[-1].getMessage()
    assert "employee_id=E1" in text
    assert "work_date=2026-12-10" in text
    assert "attempt=1" in text
    assert "ou_secret_openid" not in text
    assert "张三" not in text
    assert "feishu send failed" not in text
