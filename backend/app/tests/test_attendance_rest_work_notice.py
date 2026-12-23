"""排班与打卡对冲提醒（2026-12-23）：排休/请假但实际打卡 → 人事与主管飞书提醒。"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

from backend.app.domain.attendance_period_models import (
    NOTICE_REST_WORK,
    AttendancePeriodNoticeLog,
)
from backend.app.domain.models import (
    AttendanceRecord,
    Department,
    Employee,
    HrDepartmentConfig,
)
from backend.app.domain.notification_models import Notification
from backend.app.domain.shift_models import EmployeeShiftDay
from backend.app.domain.workday_models import WorkdayRule
from backend.app.services.attendance_rest_work_notice import (
    CONFLICT_LEAVE_WORK,
    CONFLICT_REST_WORK,
    collect_conflicts,
    process_date,
)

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
    manager_id: str | None = None,
) -> Employee:
    employee = Employee(
        id=employee_id,
        name=name,
        feishu_open_id=open_id,
        employment_status="active",
        account_status="enabled",
        department_id=dept_id,
        manager_id=manager_id,
        token_version=1,
    )
    db.add(employee)
    return employee


def _shift(db, employee_id: str, *, day: date = DAY, work: bool) -> None:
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
) -> None:
    db.add(
        AttendanceRecord(
            id=f"{employee_id}-{day.isoformat()}-0",
            employee_id=employee_id,
            work_date=day,
            shift_seq=0,
            anomaly_types=[],
            check_in_shift_time=_epoch(day, 9),
            check_out_shift_time=_epoch(day, 18),
            check_in_time=in_at,
            check_out_time=out_at,
            check_in_result=in_result,
            check_out_result=out_result,
        )
    )


def _seed(db) -> None:
    db.add(Department(id="D_BIZ", name="业务部", leader_id="L_BIZ", active=True))
    db.add(Department(id="D_OPS", name="运营部", leader_id="L_OPS", active=True))
    db.add(Department(id="D_HR", name="人事部", active=True))
    db.flush()
    db.add(HrDepartmentConfig(id=str(uuid.uuid4()), department_id="D_HR", active=True))
    _employee(db, "HR1", "人事专员", "D_HR", open_id="ou_hr")
    _employee(db, "L_BIZ", "业务主管", "D_BIZ", open_id="ou_biz")
    _employee(db, "L_OPS", "运营主管", "D_OPS", open_id="ou_ops")
    _employee(db, "MGR1", "直属上级", "D_BIZ", open_id="ou_mgr")
    _employee(db, "E_REST", "排休员工", "D_BIZ", open_id="ou_rest", manager_id="MGR1")
    _employee(db, "E_LEAVE", "请假员工", "D_OPS", open_id="ou_leave")
    db.flush()

    # 排休但实际打卡
    _shift(db, "E_REST", work=False)
    _record(db, "E_REST", in_at=_epoch(DAY, 9, 5), out_at=_epoch(DAY, 18, 10))
    # 已请年假但实际打卡
    _shift(db, "E_LEAVE", work=True)
    _record(db, "E_LEAVE", in_at=_epoch(DAY, 9, 0), out_at=_epoch(DAY, 18, 0))
    db.add(
        WorkdayRule(
            rule_date=DAY,
            rule_type="LEAVE",
            employee_id="E_LEAVE",
            description="年假",
            status=1,
            version_no=1,
        )
    )
    db.commit()


class FakeClient:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict]] = []

    def send_card_message(self, receive_id: str, card: dict, **kwargs):
        self.sent.append((receive_id, card))
        return {"message_id": f"m{len(self.sent)}"}


def test_collect_conflicts_detects_rest_and_leave_days_with_punch(db):
    _seed(db)
    conflicts = collect_conflicts(db, DAY)
    by_id = {item["employee_id"]: item for item in conflicts}

    assert set(by_id) == {"E_REST", "E_LEAVE"}
    assert by_id["E_REST"]["conflict_type"] == CONFLICT_REST_WORK
    assert by_id["E_REST"]["times"] == "上班 09:05 / 下班 18:10"
    assert by_id["E_LEAVE"]["conflict_type"] == CONFLICT_LEAVE_WORK
    assert by_id["E_LEAVE"]["times"] == "上班 09:00 / 下班 18:00"


def test_conflict_notice_pushes_hr_and_scoped_supervisors_once(db):
    _seed(db)
    client = FakeClient()

    first = process_date(
        db, DAY, now=NOW, client=client, web_base_url="https://xiyoulab.top/perf"
    )
    second = process_date(db, DAY, now=NOW, client=client)

    assert first["candidateCount"] == 2
    assert first["recipientCount"] == 4  # 人事 + 部门主管 ×2 + 直属上级
    assert first["sent"] == 4
    assert second["sent"] == 0
    assert second["skipped"] == 4
    assert len(client.sent) == 4

    sent_by_open_id = {open_id: card for open_id, card in client.sent}
    assert set(sent_by_open_id) == {"ou_hr", "ou_biz", "ou_ops", "ou_mgr"}
    assert "ou_rest" not in sent_by_open_id
    assert "ou_leave" not in sent_by_open_id

    hr_text = str(sent_by_open_id["ou_hr"])
    assert "排班打卡对冲提醒" in hr_text
    assert "排休员工" in hr_text and "请假员工" in hr_text
    assert "排休出勤" in hr_text and "请假出勤" in hr_text
    assert "https://xiyoulab.top/perf/system/attendance-management?date=2026-12-10&detail=1" in hr_text

    biz_text = str(sent_by_open_id["ou_biz"])
    assert "排休员工" in biz_text
    assert "请假员工" not in biz_text
    ops_text = str(sent_by_open_id["ou_ops"])
    assert "请假员工" in ops_text
    assert "排休员工" not in ops_text
    mgr_text = str(sent_by_open_id["ou_mgr"])
    assert "排休员工" in mgr_text
    assert "请假员工" not in mgr_text

    notifications = db.query(Notification).filter(Notification.scene == "N16").all()
    assert {row.employee_id for row in notifications} == {
        "HR1",
        "L_BIZ",
        "L_OPS",
        "MGR1",
    }
    hr_notification = next(row for row in notifications if row.employee_id == "HR1")
    assert hr_notification.route == (
        "/system/attendance-management?date=2026-12-10&detail=1"
    )
    assert "2" in hr_notification.content
    assert "排班打卡对冲" in hr_notification.content

    logs = db.query(AttendancePeriodNoticeLog).filter(
        AttendancePeriodNoticeLog.notice_type == NOTICE_REST_WORK
    ).all()
    assert len(logs) == 4
    assert all(row.status == "sent" for row in logs)


def test_no_conflict_marks_skipped_and_scheduler_completes(db, monkeypatch):
    _seed(db)
    # 把排休员工改成工作日、去掉请假 → 不再构成冲突
    db.query(EmployeeShiftDay).filter(
        EmployeeShiftDay.employee_id == "E_REST"
    ).update({"is_workday": True, "shift_id": "S1"})
    db.query(WorkdayRule).filter(WorkdayRule.employee_id == "E_LEAVE").delete()
    # 该员工改为休假日但无打卡
    db.query(EmployeeShiftDay).filter(
        EmployeeShiftDay.employee_id == "E_LEAVE"
    ).update({"is_workday": False, "shift_id": "0"})
    db.query(AttendanceRecord).filter(
        AttendanceRecord.employee_id.in_(["E_LEAVE"])
    ).delete(synchronize_session=False)
    db.commit()

    client = FakeClient()
    result = process_date(db, DAY, now=NOW, client=client)
    assert result["candidateCount"] == 0
    assert result["sent"] == 0
    assert client.sent == []
    logs = db.query(AttendancePeriodNoticeLog).filter(
        AttendancePeriodNoticeLog.notice_type == NOTICE_REST_WORK
    ).all()
    assert logs
    assert all(row.status == "skipped_no_conflict" for row in logs)


def test_scheduler_sends_conflict_notice_alongside_hr_daily(db, monkeypatch):
    from backend.app.services import attendance_hr_daily_notice_scheduler as scheduler

    _seed(db)
    monkeypatch.setattr(scheduler.settings, "attendance_hr_daily_notice_hour", 9)
    monkeypatch.setattr(scheduler.settings, "attendance_hr_daily_notice_minute", 0)
    monkeypatch.setattr(scheduler.settings, "attendance_hr_daily_notice_catchup_days", 1)
    client = FakeClient()
    result = scheduler.run_once(
        now=datetime(2026, 12, 11, 9, 0), db=db, client=client
    )
    assert result["status"] == "ok"
    assert result["dates"] == ["2026-12-10"]
    assert result["results"][0]["sent"] == 0  # 人事日报当日无迟到/早退/缺卡/旷工
    assert result["restWorkResults"][0]["sent"] == 4
    assert scheduler.due_dates(datetime(2026, 12, 11, 9, 1), db=db) == []
