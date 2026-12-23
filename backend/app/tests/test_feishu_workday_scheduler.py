"""飞书排班每日同步调度器：一天两个固定时刻（02:00、10:30）。"""
from __future__ import annotations

from datetime import date, datetime

import pytest

from backend.app.core.config import settings
from backend.app.services import feishu_workday_scheduler as scheduler


@pytest.fixture(autouse=True)
def _reset_scheduler_state(monkeypatch):
    monkeypatch.setattr(settings, "feishu_workday_sync_times", "02:00,10:30")
    saved = dict(scheduler._state)
    scheduler._state.update(
        last_run_slot=None,
        run_count=0,
        last_result=None,
        last_error="",
    )
    yield
    scheduler._state.clear()
    scheduler._state.update(saved)


def test_default_config_has_two_daily_slots():
    assert settings.feishu_workday_sync_times == "02:00,10:30"


def test_sync_slots_parses_configured_times():
    assert scheduler.sync_slots() == [(2, 0), (10, 30)]


def test_sync_slots_sorts_deduplicates_and_falls_back():
    settings.feishu_workday_sync_times = "10:30, 02:00, 10:30"
    assert scheduler.sync_slots() == [(2, 0), (10, 30)]

    settings.feishu_workday_sync_times = "02:00, invalid, 25:00"
    assert scheduler.sync_slots() == [(2, 0)]

    settings.feishu_workday_sync_times = ""
    assert scheduler.sync_slots() == [(2, 0), (10, 30)]


def test_tick_runs_once_at_2_and_once_at_1030(monkeypatch):
    calls: list[date] = []
    monkeypatch.setattr(
        scheduler,
        "run_once",
        lambda day: calls.append(day) or {"today": day.isoformat(), "months": []},
    )

    assert scheduler._tick(datetime(2026, 12, 24, 1, 59)) is False
    assert scheduler._tick(datetime(2026, 12, 24, 2, 0)) is True
    assert scheduler._tick(datetime(2026, 12, 24, 2, 1)) is False
    assert scheduler._tick(datetime(2026, 12, 24, 10, 29)) is False
    assert scheduler._tick(datetime(2026, 12, 24, 10, 30)) is True
    assert scheduler._tick(datetime(2026, 12, 24, 10, 31)) is False
    assert scheduler._tick(datetime(2026, 12, 25, 2, 0)) is True

    assert calls == [
        date(2026, 12, 24),
        date(2026, 12, 24),
        date(2026, 12, 25),
    ]


def test_tick_records_failure_and_does_not_retry_same_slot(monkeypatch):
    calls: list[date] = []

    def _boom(day):
        calls.append(day)
        raise RuntimeError("feishu down")

    monkeypatch.setattr(scheduler, "run_once", _boom)

    assert scheduler._tick(datetime(2026, 12, 24, 2, 0)) is True
    assert scheduler._tick(datetime(2026, 12, 24, 2, 1)) is False
    assert calls == [date(2026, 12, 24)]
    assert "feishu down" in scheduler._state["last_error"]


def test_status_exposes_times():
    settings.feishu_workday_sync_enabled = True
    status = scheduler.get_scheduler_status()
    assert status["times"] == ["02:00", "10:30"]
    assert status["hour"] == 2
    assert status["minute"] == 0
