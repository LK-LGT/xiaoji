"""仓储弹性班月度工时预警（2026-12-24）：累计早退 > 25 分钟私聊提醒本人一次。"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.domain.attendance_notice_models import AttendanceEarlyWarningLog
from backend.app.domain.models import AttendanceRecord, Base, Department, Employee
from backend.app.domain.shift_models import EmployeeShiftDay
from backend.app.services import attendance_early_warning as warning
from backend.app.services import attendance_rule_config as config

UTC8 = timezone(timedelta(hours=8))
D23 = date(2026, 12, 23)
D24 = date(2026, 12, 24)
NOW = datetime(2026, 12, 24, 10, 0)

PAYLOAD = {
    "rules": [
        {
            "rule_key": "warehouse_shift_flex",
            "rule_name": "仓储排班弹性",
            "rule_type": "shift_flex",
            "config": {"early_buffer": {"threshold_minutes": 30}},
            "enabled": True,
            "sort_order": 1,
            "departments": [{"department_id": "D_WH", "leader_exempt": False}],
        }
    ]
}


def _ts(day: date, hh: int, mm: int = 0) -> int:
    return int(datetime(day.year, day.month, day.day, hh, mm, tzinfo=UTC8).timestamp())


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def send_card_message(self, open_id: str, card: dict) -> None:
        self.calls.append((open_id, card))


def _seed(db) -> None:
    db.add(Department(id="D_WH", name="仓储部", active=True))
    db.flush()
    db.add_all(
        [
            Employee(id="E_WARN", name="超线员工", department_id="D_WH", feishu_open_id="ou_warn"),
            Employee(id="E_EDGE", name="刚好超线", department_id="D_WH", feishu_open_id="ou_edge"),
            Employee(id="E_LOW", name="未超线", department_id="D_WH", feishu_open_id="ou_low"),
            Employee(id="E_NOID", name="无openid", department_id="D_WH"),
        ]
    )
    db.flush()
    config.replace_rules(db, PAYLOAD, operator_id="admin")
    db.flush()

    for emp_id in ("E_WARN", "E_EDGE", "E_LOW", "E_NOID"):
        for day in (D23, D24):
            db.add(
                EmployeeShiftDay(
                    employee_id=emp_id, work_date=day, shift_id="S", is_workday=True
                )
            )
    # 中班 11:00–21:00（10h），按实际工时判早退分钟
    # E_WARN: 12-23 早退 28、12-24 早退 10 → 38 ≥ 30 计入，> 25 触发预警
    # E_EDGE: 12-23 早退 15、12-24 早退 12 → 27 < 30 豁免，但累计 > 25 仍触发
    # E_LOW:  12-23 早退 8、12-24 早退 7 → 15，不触发
    # E_NOID: 12-23 早退 30 → 触发但无 open_id → skipped
    plan = {
        "E_WARN": [(D23, 11, 0, 20, 32), (D24, 11, 0, 20, 50)],
        "E_EDGE": [(D23, 11, 0, 20, 45), (D24, 11, 0, 20, 48)],
        "E_LOW": [(D23, 11, 0, 20, 52), (D24, 11, 0, 20, 53)],
        "E_NOID": [(D23, 11, 0, 20, 30)],
    }
    for emp_id, entries in plan.items():
        for day, in_h, in_m, out_h, out_m in entries:
            db.add(
                AttendanceRecord(
                    employee_id=emp_id,
                    work_date=day,
                    shift_seq=0,
                    task_shift_type=0,
                    check_in_result="Normal",
                    check_out_result="Normal",
                    check_in_time=_ts(day, in_h, in_m),
                    check_out_time=_ts(day, out_h, out_m),
                    check_in_shift_time=_ts(day, 11, 0),
                    check_out_shift_time=_ts(day, 21, 0),
                    anomaly_types=[],
                )
            )
    db.commit()


def test_early_warning_sends_once_per_month(db):
    _seed(db)
    client = FakeClient()

    first = warning.process_early_warnings(db, D24, now=NOW, client=client)
    assert first == {"candidates": 3, "sent": 2, "failed": 0, "skipped": 1}
    sent = dict(client.calls)
    assert set(sent) == {"ou_warn", "ou_edge"}
    warn_card = str(sent["ou_warn"])
    assert "考勤工时提醒 · 2026年12月" in warn_card
    assert "38 分钟" in warn_card
    assert "25 分钟预警线" in warn_card
    assert "30 分钟" in warn_card
    assert "27 分钟" in str(sent["ou_edge"])

    # 同月再次处理不重复发送；无 open_id 的记录为 skipped_no_open_id
    second = warning.process_early_warnings(db, D24, now=NOW, client=client)
    assert second["sent"] == 0
    assert second["skipped"] == 3
    assert len(client.calls) == 2
    rows = {
        row.employee_id: row
        for row in db.execute(select(AttendanceEarlyWarningLog)).scalars()
    }
    assert rows["E_WARN"].status == "sent"
    assert rows["E_WARN"].total_minutes == 38
    assert rows["E_WARN"].month_key == "2026-12"
    assert rows["E_EDGE"].total_minutes == 27
    assert rows["E_NOID"].status == "skipped_no_open_id"


def test_early_warning_collect_only_above_threshold(db):
    _seed(db)
    found = {emp.id: total for emp, total in warning.collect_early_warnings(db, D24)}
    assert found == {"E_WARN": 38, "E_EDGE": 27, "E_NOID": 30}
