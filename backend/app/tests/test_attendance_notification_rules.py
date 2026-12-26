"""考勤通知推送规则（2026-12-18）：员工周提醒 + 人事每日异常日报。"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

from backend.app.domain.attendance_period_models import (
    NOTICE_HR_DAILY,
    AttendanceMonthDispute,
    AttendancePeriodNoticeLog,
)
from backend.app.domain.models import (
    AttendanceRecord,
    Department,
    Employee,
    HrDepartmentConfig,
    SystemAdmin,
)
from backend.app.domain.notification_models import Notification
from backend.app.domain.shift_models import EmployeeShiftDay
from backend.app.domain.workday_models import WorkdayRule
from backend.app.services.attendance_hr_daily_notice import (
    attendance_detail_url,
    process_date,
)
from backend.app.services.attendance_hr_daily_notice_scheduler import due_dates
from backend.app.services.attendance_period_notice import notify_period

LOCAL_TZ = timezone(timedelta(hours=8))
DAY = date(2026, 12, 10)
NOW = datetime(2026, 12, 10, 18, 30)


def _epoch(day: date, hour: int, minute: int = 0) -> int:
    return int(datetime(day.year, day.month, day.day, hour, minute, tzinfo=LOCAL_TZ).timestamp())


def _employee(
    db,
    employee_id: str,
    name: str,
    dept_id: str,
    *,
    open_id: str | None = "ou_1",
) -> Employee:
    employee = Employee(
        id=employee_id,
        name=name,
        feishu_open_id=open_id,
        employment_status="active",
        account_status="enabled",
        department_id=dept_id,
        token_version=1,
    )
    db.add(employee)
    return employee


def _shift(db, employee_id: str, *, day: date = DAY, work: bool = True) -> None:
    db.add(
        EmployeeShiftDay(
            employee_id=employee_id,
            work_date=day,
            shift_id="S1" if work else "0",
            is_workday=work,
            group_id="G1",
            source="feishu",
        )
    )


def _record(
    db,
    employee_id: str,
    *,
    day: date = DAY,
    in_at: int | None,
    out_at: int | None,
    in_result: str = "Normal",
    out_result: str = "Normal",
    anomalies: list[str] | None = None,
) -> None:
    db.add(
        AttendanceRecord(
            id=f"{employee_id}-{day.isoformat()}-0",
            employee_id=employee_id,
            work_date=day,
            shift_seq=0,
            anomaly_types=anomalies or [],
            check_in_shift_time=_epoch(day, 9),
            check_out_shift_time=_epoch(day, 18),
            check_in_time=in_at,
            check_out_time=out_at,
            check_in_result=in_result,
            check_out_result=out_result,
        )
    )


def _seed_hr(db, *, hr_open_id: str | None = "ou_hr", admin_open_id: str | None = "ou_admin"):
    db.add(Department(id="D_HR", name="人事部", active=True))
    db.add(Department(id="D_BIZ", name="业务部", active=True))
    db.flush()
    db.add(HrDepartmentConfig(id=str(uuid.uuid4()), department_id="D_HR", active=True))
    _employee(db, "HR1", "人事专员", "D_HR", open_id=hr_open_id)
    _employee(db, "ADMIN1", "系统管理员", "D_BIZ", open_id=admin_open_id)
    db.add(SystemAdmin(id=str(uuid.uuid4()), employee_id="ADMIN1", active=True))
    _employee(db, "E_LATE", "迟到员工", "D_BIZ", open_id="ou_late")
    _employee(db, "E_NORMAL", "正常员工", "D_BIZ", open_id="ou_normal")
    _employee(db, "E_ABSENT", "旷工员工", "D_BIZ", open_id="ou_absent")
    _employee(db, "E_LEAVE", "请假员工", "D_BIZ", open_id="ou_leave")
    db.flush()
    for emp in ("E_LATE", "E_NORMAL", "E_ABSENT", "E_LEAVE"):
        _shift(db, emp)
    _record(db, "E_LATE", in_at=_epoch(DAY, 9, 20), out_at=_epoch(DAY, 18, 5), in_result="Late", anomalies=["late"])
    _record(db, "E_NORMAL", in_at=_epoch(DAY, 8, 55), out_at=_epoch(DAY, 18, 5))
    _record(db, "E_ABSENT", in_at=None, out_at=None, in_result="Lack", out_result="Lack")
    _record(db, "E_LEAVE", in_at=None, out_at=None, in_result="NoNeedCheck", out_result="NoNeedCheck", anomalies=["leave"])
    db.add(
        WorkdayRule(
            rule_date=DAY,
            rule_type="LEAVE",
            employee_id="E_LEAVE",
            description="事假",
            status=1,
            version_no=1,
        )
    )
    db.commit()


class FakeClient:
    def __init__(self, *, fail_times: int = 0) -> None:
        self.fail_times = fail_times
        self.sent: list[tuple[str, dict]] = []

    def send_card_message(self, receive_id: str, card: dict, **kwargs):
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("boom token=secret")
        self.sent.append((receive_id, card))
        return {"message_id": f"m{len(self.sent)}"}


def _hr_logs(db):
    db.expire_all()
    return list(
        db.query(AttendancePeriodNoticeLog).filter(
            AttendancePeriodNoticeLog.notice_type == NOTICE_HR_DAILY
        )
    )


def test_hr_daily_sends_all_anomalies_to_hr_and_admin_once(db):
    _seed_hr(db)
    client = FakeClient()

    base = "https://xiyoulab.top/perf"
    first = process_date(db, DAY, now=NOW, client=client, web_base_url=base)
    second = process_date(db, DAY, now=NOW, client=client, web_base_url=base)

    assert first["candidateCount"] == 2  # E_LATE + E_ABSENT；请假员工不算异常
    assert first["recipientCount"] == 2  # 人事 + 管理员；普通员工不发
    assert first["sent"] == 2
    assert second["sent"] == 0
    assert second["skipped"] == 2
    assert len(client.sent) == 2
    assert {item[0] for item in client.sent} == {"ou_hr", "ou_admin"}
    card_text = str(client.sent[0][1])
    assert "考勤异常日报" in card_text
    assert "迟到员工" in card_text
    assert "旷工员工" in card_text
    assert "请假员工" not in card_text
    assert "/system/attendance-management?date=2026-12-10&detail=1" in card_text

    notifications = db.query(Notification).filter(Notification.scene == "N15").all()
    assert {row.employee_id for row in notifications} == {"HR1", "ADMIN1"}
    assert "2026-12-10" in notifications[0].content
    assert "2" in notifications[0].content
    assert notifications[0].route == "/system/attendance-management?date=2026-12-10&detail=1"

    assert attendance_detail_url(DAY, "https://xiyoulab.top/perf/") == (
        "https://xiyoulab.top/perf/system/attendance-management?date=2026-12-10&detail=1"
    )


def test_hr_daily_excludes_appealed_anomaly_and_handles_no_anomaly(db):
    _seed_hr(db)
    # E_ABSENT 已申诉；E_LATE 也被处理 → 当日无未处理异常
    db.add(
        AttendanceMonthDispute(
            employee_id="E_ABSENT",
            period_key="2026-12",
            work_date=DAY,
            reason="makeup",
            note="已补卡",
            source="chat",
            status="pending",
        )
    )
    db.flush()
    client = FakeClient()
    partial = process_date(db, DAY, now=NOW, client=client)
    assert partial["candidateCount"] == 1
    assert partial["sent"] == 2
    card_text = str(client.sent[0][1])
    assert "迟到员工" in card_text
    assert "旷工员工" not in card_text

    # 另一天：唯一异常人员已申诉 → 不推送
    day2 = date(2026, 12, 11)
    _shift(db, "E_LATE", day=day2)
    _record(db, "E_LATE", day=day2, in_at=_epoch(day2, 9, 15), out_at=_epoch(day2, 18), in_result="Late", anomalies=["late"])
    db.add(
        AttendanceMonthDispute(
            employee_id="E_LATE",
            period_key="2026-12",
            work_date=day2,
            reason="makeup",
            note="",
            source="card",
            status="pending",
        )
    )
    db.commit()
    client2 = FakeClient()
    result = process_date(db, day2, now=NOW, client=client2)
    assert result["candidateCount"] == 0
    assert result["sent"] == 0
    assert client2.sent == []
    logs = [row for row in _hr_logs(db) if row.period_key == day2.isoformat()]
    assert len(logs) == 2
    assert all(row.status == "skipped_no_anomaly" for row in logs)


def test_hr_daily_retry_and_missing_open_id(db):
    _seed_hr(db, admin_open_id=None)
    client = FakeClient(fail_times=1)
    first = process_date(db, DAY, now=NOW, client=client)
    assert first["failed"] == 1
    assert first["sent"] == 0
    assert first["skippedNoOpenId"] == 1
    # 失败者下一次 tick 重试成功，无 open_id 的不重发；通知中心不重复创建
    second = process_date(db, DAY, now=NOW, client=client)
    assert second["sent"] == 1
    assert len(client.sent) == 1
    assert len(db.query(Notification).filter(Notification.scene == "N15").all()) == 2
    statuses = {row.employee_id: row.status for row in _hr_logs(db)}
    assert statuses == {
        "HR1": "sent",
        "ADMIN1": "skipped_no_open_id",
    }


def test_hr_daily_scheduler_pushes_previous_day_at_nine(db, monkeypatch):
    from backend.app.services import attendance_hr_daily_notice_scheduler as scheduler

    _seed_hr(db)
    monkeypatch.setattr(scheduler.settings, "attendance_hr_daily_notice_hour", 9)
    monkeypatch.setattr(scheduler.settings, "attendance_hr_daily_notice_minute", 0)
    monkeypatch.setattr(scheduler.settings, "attendance_hr_daily_notice_catchup_days", 1)
    monkeypatch.setattr(scheduler.settings, "attendance_hr_daily_notice_enabled", False)
    assert scheduler.run_once(now=datetime(2026, 12, 11, 8, 59), db=db)["status"] == "disabled"
    # 未到 9 点不处理；到点后处理前一天 12-10，而不是当天 12-11
    assert scheduler.due_dates(datetime(2026, 12, 11, 8, 59), db=db) == []
    assert scheduler.due_dates(datetime(2026, 12, 11, 9, 0), db=db) == [DAY]
    client = FakeClient()
    result = scheduler.run_once(now=datetime(2026, 12, 11, 9, 0), db=db, client=client)
    assert result["status"] == "ok"
    assert result["dates"] == ["2026-12-10"]
    assert result["results"][0]["sent"] == 2
    assert scheduler.due_dates(datetime(2026, 12, 11, 9, 1), db=db) == []

    # catchup：次日仍可补跑前一天，已处理过的日期不重复
    monkeypatch.setattr(scheduler.settings, "attendance_hr_daily_notice_catchup_days", 2)
    assert scheduler.due_dates(datetime(2026, 12, 12, 9, 0), db=db) == [date(2026, 12, 11)]


def test_weekly_notice_includes_leave_direct_link_and_skips_disputed(db):
    db.add(Department(id="D_BIZ", name="业务部", active=True))
    db.flush()
    _employee(db, "E1", "张三", "D_BIZ", open_id="ou_one")
    db.flush()
    start, end = date(2026, 11, 16), date(2026, 11, 22)
    # 周一迟到，周二事假，周三病假；周二已申诉
    for day in (start, date(2026, 11, 17), date(2026, 11, 18)):
        _shift(db, "E1", day=day)
    _record(db, "E1", day=start, in_at=_epoch(start, 9, 20), out_at=_epoch(start, 18), in_result="Late", anomalies=["late"])
    _record(db, "E1", day=date(2026, 11, 17), in_at=None, out_at=None, in_result="NoNeedCheck", out_result="NoNeedCheck", anomalies=["leave"])
    _record(db, "E1", day=date(2026, 11, 18), in_at=None, out_at=None, in_result="NoNeedCheck", out_result="NoNeedCheck", anomalies=["leave"])
    for day, desc in ((date(2026, 11, 17), "事假"), (date(2026, 11, 18), "病假")):
        db.add(WorkdayRule(rule_date=day, rule_type="LEAVE", employee_id="E1", description=desc, status=1, version_no=1))
    db.add(
        AttendanceMonthDispute(
            employee_id="E1",
            period_key="2026-11",
            work_date=date(2026, 11, 17),
            reason="leave",
            note="",
            source="chat",
            status="pending",
        )
    )
    db.commit()
    client = FakeClient()
    result = notify_period(
        db, "weekly", "2026-W47", start, end, now=datetime(2026, 11, 23, 10, 0), client=client, web_base_url="https://xiyoulab.top/perf"
    )
    assert result["sent"] == 1
    card = client.sent[0][1]
    text = str(card)
    assert "张三" in text
    assert "迟到" in text
    assert "病假" in text
    assert "事假" not in text  # 已申诉的异常日期不再提醒
    assert "补卡" in text and "异常申诉" in text
    assert "/employee/dashboard?section=attendance&start=2026-11-16&end=2026-11-22" in text


def test_hr_daily_card_correction_note_marks_title_and_body():
    from app.services.feishu_card import build_attendance_hr_daily_card

    card = build_attendance_hr_daily_card(
        work_date="2026-12-23",
        anomalies=[],
        summary={},
        url="",
        correction_note="【更正】之前推送按旧规则统计偏高，现按最新规则重算。",
    )
    text = str(card)
    assert "【更正】考勤异常日报 · 2026-12-23" in text
    assert "按最新规则重算" in text
    plain = build_attendance_hr_daily_card(
        work_date="2026-12-23", anomalies=[], summary={}, url=""
    )
    assert "【更正】" not in str(plain)


def test_collect_anomalies_detail_drops_status_duplicate_and_waived_note():
    from app.services.attendance_hr_daily_notice import _detail_without_status

    # 状态=迟到、详情只重复迟到 → 卡片不再出现「迟到 · 迟到」
    assert _detail_without_status("迟到", "迟到") == ""
    # 同时有迟到+早退时，详情仅保留非主状态的项
    assert _detail_without_status("迟到、早退", "迟到") == "早退"
    # 已豁免的早退说明不再写入异常说明（由 _drilldown_row 不再拼接 buffer_note 保证）
    import inspect

    from app.services import attendance_management as mgmt

    src = inspect.getsource(mgmt._drilldown_row)
    assert "engine_day.buffer_note" not in src.split("def _drilldown_row")[1][:1200]
