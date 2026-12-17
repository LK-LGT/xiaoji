"""考勤每日定时同步（2026-12-04）。

口径：
- 默认关闭；开启后每天固定时刻（默认 02:30）拉「昨天 + 回溯 N 天」；
- 只拉在职员工；
- 失败/部分失败必须可见，不静默；
- 考勤仍只产出 reference_only 证据，不进算分集。
"""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.config import settings
from backend.app.domain.models import Base, Employee
from backend.app.services import feishu_attendance_scheduler as scheduler
from backend.app.services import job_lock_service
from backend.app.services.feishu_client import FeishuError


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def employees(db):
    db.add_all(
        [
            Employee(
                id="E_ACTIVE_1",
                name="员工甲",
                employment_status="active",
                account_status="enabled",
                token_version=1,
            ),
            Employee(
                id="E_ACTIVE_2",
                name="员工乙",
                employment_status="active",
                account_status="enabled",
                token_version=1,
            ),
            Employee(
                id="E_INACTIVE",
                name="离职员工",
                employment_status="inactive",
                account_status="disabled",
                token_version=1,
            ),
        ]
    )
    db.commit()


class FakeAttendanceClient:
    """记录调用参数，不返回任何打卡任务。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.closed = False

    def fetch_attendance_tasks(
        self, user_ids, start_date, end_date, need_overtime_result=True
    ):
        self.calls.append(
            {
                "user_ids": sorted(user_ids),
                "start_date": start_date,
                "end_date": end_date,
                "need_overtime_result": need_overtime_result,
            }
        )
        return []

    def close(self):
        self.closed = True


class FailingClient(FakeAttendanceClient):
    def fetch_attendance_tasks(self, *args, **kwargs):
        raise FeishuError("feishu unavailable")


@pytest.fixture(autouse=True)
def _reset_scheduler_state(monkeypatch):
    monkeypatch.setattr(scheduler, "_thread", None)
    monkeypatch.setattr(
        scheduler,
        "_state",
        {
            "started": False,
            "last_run_at": None,
            "last_finished_at": None,
            "last_result": None,
            "last_error": "",
            "last_run_date": None,
            "run_count": 0,
            "skip_count": 0,
        },
    )
    scheduler._stop_event.clear()
    yield
    scheduler._stop_event.set()


def test_到点同步昨天并回溯七天(db, employees, monkeypatch):
    monkeypatch.setattr(settings, "feishu_attendance_sync_lookback_days", 7)
    client = FakeAttendanceClient()

    result = scheduler.run_once(
        today=date(2026, 12, 4), db=db, client=client
    )

    assert result["status"] == "ok"
    assert result["start_date"] == "2026-11-27"
    assert result["end_date"] == "2026-12-03"
    assert result["employee_count"] == 2
    assert len(client.calls) == 1
    call = client.calls[0]
    assert call["user_ids"] == ["E_ACTIVE_1", "E_ACTIVE_2"]
    assert call["start_date"] == "20261127"
    assert call["end_date"] == "20261203"
    assert call["need_overtime_result"] is True


def test_回溯天数可配置(db, employees, monkeypatch):
    monkeypatch.setattr(settings, "feishu_attendance_sync_lookback_days", 3)
    client = FakeAttendanceClient()

    result = scheduler.run_once(today=date(2026, 12, 4), db=db, client=client)

    assert result["start_date"] == "2026-12-01"
    assert client.calls[0]["start_date"] == "20261201"


def test_没有在职员工时不调用飞书(db, monkeypatch):
    db.add(
        Employee(
            id="E_ONLY_INACTIVE",
            name="离职员工",
            employment_status="inactive",
            account_status="disabled",
            token_version=1,
        )
    )
    db.commit()
    client = FakeAttendanceClient()

    result = scheduler.run_once(today=date(2026, 12, 4), db=db, client=client)

    assert result["status"] == "ok"
    assert result["employee_count"] == 0
    assert client.calls == []


def test_飞书失败标记为部分失败且不静默(db, employees):
    client = FailingClient()

    result = scheduler.run_once(today=date(2026, 12, 4), db=db, client=client)

    assert result["status"] == "partial"
    assert result["errors"]
    assert "feishu unavailable" in result["errors"][0]


def test_带锁执行成功后释放锁(db, employees):
    client = FakeAttendanceClient()

    result = scheduler._run_once_with_lock(
        today=date(2026, 12, 4), db=db, client=client
    )

    assert result["status"] == "ok"
    assert len(client.calls) == 1
    from backend.app.domain.models import ScheduledJobLock

    assert db.get(ScheduledJobLock, scheduler.JOB_NAME) is None


def test_锁被其他实例占用时跳过(db, employees, monkeypatch):
    monkeypatch.setattr(job_lock_service, "acquire_job_lock", lambda *a, **k: False)
    client = FakeAttendanceClient()

    result = scheduler._run_once_with_lock(
        today=date(2026, 12, 4), db=db, client=client
    )

    assert result["status"] == "skipped_locked"
    assert client.calls == []


def test_每天只跑一次且到点才跑(monkeypatch):
    monkeypatch.setattr(settings, "feishu_attendance_sync_hour", 2)
    monkeypatch.setattr(settings, "feishu_attendance_sync_minute", 30)
    scheduler._state["last_run_date"] = None

    assert scheduler._should_run(datetime(2026, 12, 4, 2, 29)) is False
    assert scheduler._should_run(datetime(2026, 12, 4, 2, 30)) is True

    scheduler._state["last_run_date"] = "2026-12-04"
    assert scheduler._should_run(datetime(2026, 12, 4, 3, 0)) is False


def test_状态包含时间与回溯配置(monkeypatch):
    monkeypatch.setattr(settings, "feishu_attendance_sync_hour", 2)
    monkeypatch.setattr(settings, "feishu_attendance_sync_minute", 30)
    monkeypatch.setattr(settings, "feishu_attendance_sync_lookback_days", 7)

    status = scheduler.get_scheduler_status()

    assert status["hour"] == 2
    assert status["minute"] == 30
    assert status["lookbackDays"] == 7
    assert "enabled" in status
    assert "running" in status


def test_默认关闭时不启动线程(monkeypatch):
    monkeypatch.setattr(settings, "feishu_attendance_sync_enabled", False)

    scheduler.start()

    assert scheduler._thread is None
    assert scheduler.get_scheduler_status()["started"] is False


def test_间隔模式按间隔触发(monkeypatch):
    monkeypatch.setattr(settings, "feishu_attendance_sync_interval_minutes", 30)
    scheduler._state["last_run_at"] = None

    assert scheduler._should_run(datetime(2026, 12, 4, 10, 0)) is True

    scheduler._state["last_run_at"] = datetime(2026, 12, 4, 10, 0)
    assert scheduler._should_run(datetime(2026, 12, 4, 10, 29)) is False
    assert scheduler._should_run(datetime(2026, 12, 4, 10, 30)) is True


def test_间隔模式同步窗口包含今天(db, employees, monkeypatch):
    monkeypatch.setattr(settings, "feishu_attendance_sync_lookback_days", 7)
    monkeypatch.setattr(settings, "feishu_attendance_sync_interval_minutes", 30)
    client = FakeAttendanceClient()

    result = scheduler.run_once(today=date(2026, 12, 4), db=db, client=client)

    assert result["start_date"] == "2026-11-28"
    assert result["end_date"] == "2026-12-04"
    assert client.calls[0]["end_date"] == "20261204"


def test_状态包含间隔配置(monkeypatch):
    monkeypatch.setattr(settings, "feishu_attendance_sync_interval_minutes", 30)

    assert scheduler.get_scheduler_status()["intervalMinutes"] == 30
