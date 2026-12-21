"""周期提醒发送（2026-12-14）：占位、去重、重试、缺 open_id、日志脱敏。"""
from __future__ import annotations

import logging
from datetime import date, datetime

import pytest

from backend.app.domain.attendance_period_models import AttendancePeriodNoticeLog
from backend.app.domain.models import AttendanceRecord
from backend.app.services.attendance_period_notice import notify_period
from backend.app.tests.attendance_notice_test_utils import add_employee

START = date(2026, 11, 16)
END = date(2026, 11, 22)
PERIOD = "2026-W47"
NOW = datetime(2026, 11, 23, 10, 0)


class FakeCardClient:
    def __init__(self, *, fail_times: int = 0) -> None:
        self.fail_times = fail_times
        self.sent: list[tuple[str, dict]] = []

    def send_card_message(self, receive_id: str, card: dict, **kwargs):
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("feishu send failed: token=secret")
        self.sent.append((receive_id, card))
        return {"message_id": f"m{len(self.sent)}"}


def add_late_day(db, employee_id: str, *, work_date: date = date(2026, 11, 16)) -> None:
    record = AttendanceRecord(
        id=f"{employee_id}-{work_date.isoformat()}-0",
        employee_id=employee_id,
        work_date=work_date,
        shift_seq=0,
        anomaly_types=["late"],
        check_in_shift_time=int(
            datetime(work_date.year, work_date.month, work_date.day, 9, 0).timestamp()
        ),
        check_out_shift_time=int(
            datetime(work_date.year, work_date.month, work_date.day, 19, 0).timestamp()
        ),
        check_in_time=int(
            datetime(work_date.year, work_date.month, work_date.day, 9, 18).timestamp()
        ),
        check_out_time=int(
            datetime(work_date.year, work_date.month, work_date.day, 19, 20).timestamp()
        ),
        check_in_result="Normal",
        check_out_result="Normal",
    )
    db.add(record)
    db.commit()


def logs(db) -> list[AttendancePeriodNoticeLog]:
    db.expire_all()
    return list(db.query(AttendancePeriodNoticeLog).order_by(AttendancePeriodNoticeLog.employee_id))


def test_sends_once_per_period(db):
    add_employee(db, id="E1", open_id="ou_one")
    add_late_day(db, "E1")
    client = FakeCardClient()

    first = notify_period(
        db, "weekly", PERIOD, START, END, now=NOW, client=client
    )
    second = notify_period(
        db, "weekly", PERIOD, START, END, now=NOW, client=client
    )

    assert first["sent"] == 1
    assert second["sent"] == 0
    assert second["skipped"] == 1
    assert len(client.sent) == 1
    assert client.sent[0][0] == "ou_one"
    assert logs(db)[0].status == "sent"
    assert logs(db)[0].attempts == 1


def test_retries_failed_until_max(db, monkeypatch):
    from backend.app.services import attendance_period_notice as module

    monkeypatch.setattr(module.settings, "attendance_period_notice_max_attempts", 2)
    add_employee(db, id="E1", open_id="ou_one")
    add_late_day(db, "E1")
    client = FakeCardClient(fail_times=1)

    first = notify_period(db, "weekly", PERIOD, START, END, now=NOW, client=client)
    second = notify_period(db, "weekly", PERIOD, START, END, now=NOW, client=client)
    third = notify_period(db, "weekly", PERIOD, START, END, now=NOW, client=client)

    assert first["failed"] == 1
    assert second["sent"] == 1
    assert third["skipped"] == 1
    assert logs(db)[0].status == "sent"


def test_failed_beyond_max_is_skipped(db, monkeypatch):
    from backend.app.services import attendance_period_notice as module

    monkeypatch.setattr(module.settings, "attendance_period_notice_max_attempts", 2)
    add_employee(db, id="E1", open_id="ou_one")
    add_late_day(db, "E1")
    client = FakeCardClient(fail_times=99)

    notify_period(db, "weekly", PERIOD, START, END, now=NOW, client=client)
    notify_period(db, "weekly", PERIOD, START, END, now=NOW, client=client)
    third = notify_period(db, "weekly", PERIOD, START, END, now=NOW, client=client)

    assert third["skipped"] == 1
    assert logs(db)[0].status == "failed"


def test_missing_open_id_is_skipped(db):
    add_employee(db, id="E1", open_id=None)
    add_late_day(db, "E1")
    client = FakeCardClient()

    result = notify_period(db, "weekly", PERIOD, START, END, now=NOW, client=client)

    assert result["skipped_no_open_id"] == 1
    assert result["sent"] == 0
    assert client.sent == []


def test_failure_logs_warning_without_sensitive_values(db, caplog):
    add_employee(db, id="E1", name="张三", open_id="ou_secret_openid")
    add_late_day(db, "E1")
    client = FakeCardClient(fail_times=1)

    with caplog.at_level(logging.WARNING):
        notify_period(db, "weekly", PERIOD, START, END, now=NOW, client=client)

    message = "\n".join(record.getMessage() for record in caplog.records)
    assert "考勤周期提醒发送失败" in message
    assert "employee_id=E1" in message
    assert "period_key=2026-W47" in message
    assert "attempt=1" in message
    assert "ou_secret_openid" not in message
    assert "张三" not in message
    assert "token=secret" not in message


def test_weekly_card_lists_every_day_with_abnormal_marked(db):
    add_employee(db, id="E1", open_id="ou_one")
    add_late_day(db, "E1", work_date=date(2026, 11, 16))
    client = FakeCardClient()

    notify_period(db, "weekly", PERIOD, START, END, now=NOW, client=client)

    card = client.sent[0][1]
    body = str(card)
    assert "上周打卡记录" in body
    assert "11/16" in body
    assert "迟到" in body
    assert "11/17 周二 无记录" in body
    assert "11/22 周日 无记录" in body


def test_period_summary_is_stored(db):
    add_employee(db, id="E1", open_id="ou_one")
    add_late_day(db, "E1")
    client = FakeCardClient()

    notify_period(db, "weekly", PERIOD, START, END, now=NOW, client=client)

    summary = logs(db)[0].summary
    assert summary["absent_days"] == 1
    assert summary["late"] == 1


def test_reconcile_creates_pending_row_and_card(db):
    from backend.app.domain.attendance_period_models import AttendanceMonthReconcile

    add_employee(db, id="E1", open_id="ou_one")
    add_late_day(db, "E1", work_date=date(2026, 10, 3))
    client = FakeCardClient()

    result = notify_period(
        db,
        "reconcile",
        "2026-10",
        date(2026, 10, 1),
        date(2026, 10, 31),
        now=datetime(2026, 11, 2, 10, 0),
        client=client,
        web_base_url="https://perf.example.com",
    )

    assert result["sent"] == 1
    row = db.query(AttendanceMonthReconcile).one()
    assert row.status == "pending"
    assert row.period_key == "2026-10"
    card = client.sent[0][1]
    assert "10 月考勤核对" in str(card)


@pytest.mark.parametrize("notice_type", ["weekly", "monthly"])
def test_unknown_notice_type_cards_differ(db, notice_type):
    add_employee(db, id="E1", open_id="ou_one")
    add_late_day(db, "E1")
    client = FakeCardClient()

    if notice_type == "weekly":
        notify_period(db, "weekly", PERIOD, START, END, now=NOW, client=client)
    else:
        notify_period(
            db,
            "monthly",
            "2026-11",
            date(2026, 11, 1),
            date(2026, 11, 27),
            now=NOW,
            client=client,
        )

    assert len(client.sent) == 1


def test_scheduled_missing_punch_recorded_in_summary(db):
    add_employee(db, id="E1", open_id="ou_one")
    record = AttendanceRecord(
        id="E1-2026-11-17-0",
        employee_id="E1",
        work_date=date(2026, 11, 17),
        shift_seq=0,
        anomaly_types=["missing_punch"],
        check_in_shift_time=int(datetime(2026, 11, 17, 9, 0).timestamp()),
        check_out_shift_time=int(datetime(2026, 11, 17, 19, 0).timestamp()),
        check_in_time=int(datetime(2026, 11, 17, 9, 5).timestamp()),
        check_out_time=None,
        check_in_result="Normal",
        check_out_result="Lack",
    )
    db.add(record)
    db.commit()
    client = FakeCardClient()

    notify_period(db, "weekly", PERIOD, START, END, now=NOW, client=client)

    rows = logs(db)
    assert rows[0].summary["missing"] == 1
    assert rows[0].summary["absent_days"] == 1


# ---------------------------------------------------------------------------
# 部门白名单（2026-12-21）：先只给指定部门推
# ---------------------------------------------------------------------------


def add_dept(db, dept_id: str, name: str, parent_id: str | None = None):
    from backend.app.domain.models import Department

    dept = Department(id=dept_id, name=name, parent_id=parent_id, active=True)
    db.add(dept)
    db.commit()
    return dept


def test_notice_department_filter_limits_recipients_and_includes_subtree(db, monkeypatch):
    from backend.app.services import attendance_period_notice as module

    monkeypatch.setattr(
        module.settings,
        "attendance_period_notice_departments",
        "AI技术部,人事行政部",
    )
    add_dept(db, "D_AI", "AI技术部")
    add_dept(db, "D_HR", "人事行政部")
    add_dept(db, "D_MEAL", "膳食组", "D_HR")
    add_dept(db, "D_OTHER", "运营部")
    add_employee(db, id="E_AI", open_id="ou_ai", department_id="D_AI")
    add_employee(db, id="E_HR", open_id="ou_hr", department_id="D_HR")
    add_employee(db, id="E_MEAL", open_id="ou_meal", department_id="D_MEAL")
    add_employee(db, id="E_OTHER", open_id="ou_other", department_id="D_OTHER")
    for emp_id in ("E_AI", "E_HR", "E_MEAL", "E_OTHER"):
        add_late_day(db, emp_id)
    client = FakeCardClient()

    result = notify_period(db, "weekly", PERIOD, START, END, now=NOW, client=client)

    assert result["candidate_count"] == 3
    assert result["sent"] == 3
    assert sorted(receive_id for receive_id, _ in client.sent) == [
        "ou_ai",
        "ou_hr",
        "ou_meal",
    ]
    assert {log.employee_id for log in logs(db)} == {"E_AI", "E_HR", "E_MEAL"}


def test_notice_department_filter_empty_means_all(db, monkeypatch):
    from backend.app.services import attendance_period_notice as module

    monkeypatch.setattr(module.settings, "attendance_period_notice_departments", "")
    add_dept(db, "D_AI", "AI技术部")
    add_dept(db, "D_OTHER", "运营部")
    add_employee(db, id="E_AI", open_id="ou_ai", department_id="D_AI")
    add_employee(db, id="E_OTHER", open_id="ou_other", department_id="D_OTHER")
    add_late_day(db, "E_AI")
    add_late_day(db, "E_OTHER")
    client = FakeCardClient()

    result = notify_period(db, "weekly", PERIOD, START, END, now=NOW, client=client)

    assert result["candidate_count"] == 2
    assert result["sent"] == 2


def test_notice_department_filter_no_match_sends_nothing(db, monkeypatch, caplog):
    from backend.app.services import attendance_period_notice as module

    monkeypatch.setattr(
        module.settings, "attendance_period_notice_departments", "不存在的部门"
    )
    add_employee(db, id="E1", open_id="ou_one")
    add_late_day(db, "E1")
    client = FakeCardClient()

    with caplog.at_level(logging.WARNING):
        result = notify_period(db, "weekly", PERIOD, START, END, now=NOW, client=client)

    assert result["candidate_count"] == 0
    assert result["sent"] == 0
    assert client.sent == []
    assert "部门白名单配置未匹配到任何部门" in "\n".join(
        record.getMessage() for record in caplog.records
    )
