"""考勤异常提醒测试共用夹具（2026-12-11）。"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from backend.app.domain.models import AttendanceRecord, Employee

LOCAL_TZ = timezone(timedelta(hours=8))


def epoch(hour: int, minute: int = 0, day: date = date(2026, 12, 10)) -> int:
    return int(datetime(day.year, day.month, day.day, hour, minute, tzinfo=LOCAL_TZ).timestamp())


def add_employee(
    db,
    *,
    id: str = "E1",
    name: str = "张三",
    open_id: str | None = "ou_1",
    employment_status: str = "active",
    department_id: str | None = None,
) -> Employee:
    employee = Employee(
        id=id,
        name=name,
        feishu_open_id=open_id,
        employment_status=employment_status,
        account_status="enabled",
        department_id=department_id,
        token_version=1,
    )
    db.add(employee)
    db.commit()
    return employee


def add_record(
    db,
    *,
    employee_id: str,
    work_date: date = date(2026, 12, 10),
    shift_seq: int = 0,
    task_shift_type: int = 0,
    anomaly_types: list[str] | None = None,
) -> AttendanceRecord:
    record = AttendanceRecord(
        id=f"{employee_id}-{work_date.isoformat()}-{shift_seq}",
        employee_id=employee_id,
        work_date=work_date,
        shift_seq=shift_seq,
        task_shift_type=task_shift_type,
        anomaly_types=anomaly_types or [],
        check_in_shift_time=epoch(9, 0, work_date),
        check_out_shift_time=epoch(18, 0, work_date),
    )
    db.add(record)
    db.commit()
    return record


class FakeNoticeClient:
    """同时实现同步拉取与卡片发送的假飞书客户端。"""

    def __init__(self, *, fail_times: int = 0, fetch_error: Exception | None = None) -> None:
        self.fail_times = fail_times
        self.fetch_error = fetch_error
        self.sent: list[tuple[str, dict]] = []
        self.fetch_calls: list[dict] = []
        self.closed = False

    def fetch_attendance_tasks(self, user_ids, start_date, end_date, need_overtime_result=True):
        if self.fetch_error is not None:
            raise self.fetch_error
        self.fetch_calls.append(
            {"user_ids": list(user_ids), "start_date": start_date, "end_date": end_date}
        )
        return []

    def send_card_message(self, receive_id: str, card: dict, **kwargs):
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("feishu send failed")
        self.sent.append((receive_id, card))
        return {"message_id": f"m{len(self.sent)}"}

    def close(self):
        self.closed = True
