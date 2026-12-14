"""候选收集与卡片内容（2026-12-11）。"""
from __future__ import annotations

import json
from datetime import date

from backend.app.services.attendance_anomaly_notice import (
    build_notice_card,
    collect_candidates,
    format_shift_time,
)
from backend.app.tests.attendance_notice_test_utils import (
    add_employee,
    add_record,
    epoch,
)

D = date(2026, 12, 10)


def test_only_late_early_leave_missing_punch(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, shift_seq=0, anomaly_types=["late", "outside"])
    add_record(db, employee_id=e.id, shift_seq=1, anomaly_types=["leave"])
    add_record(db, employee_id=e.id, shift_seq=2, anomaly_types=["overtime"])

    candidates = collect_candidates(db, D)

    assert len(candidates) == 1
    assert candidates[0].employee.id == "E1"
    assert candidates[0].entries[0].types == ("late",)


def test_inactive_employee_is_ignored(db):
    e = add_employee(db, employment_status="inactive")
    add_record(db, employee_id=e.id, anomaly_types=["late"])

    assert collect_candidates(db, D) == []


def test_multiple_shifts_merge_and_sort(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, shift_seq=1, task_shift_type=1, anomaly_types=["early_leave"])
    add_record(db, employee_id=e.id, shift_seq=0, task_shift_type=0, anomaly_types=["missing_punch"])

    candidate = collect_candidates(db, D)[0]

    assert [entry.shift_seq for entry in candidate.entries] == [0, 1]
    assert candidate.entries[0].types == ("missing_punch",)
    assert candidate.entries[1].types == ("early_leave",)


def test_card_contains_date_shift_and_labels(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, anomaly_types=["late", "missing_punch"])

    card = build_notice_card(
        collect_candidates(db, D)[0],
        web_base_url="https://perf.example.com/",
    )
    text = json.dumps(card, ensure_ascii=False)

    assert "2026-12-10" in text
    assert "迟到" in text and "缺卡" in text
    assert "09:00-18:00" in text
    assert "https://perf.example.com/employee/dashboard" in text


def test_card_has_no_link_when_web_base_url_empty(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, anomaly_types=["late"])

    card = build_notice_card(collect_candidates(db, D)[0], web_base_url="")

    assert "/employee/dashboard" not in json.dumps(card, ensure_ascii=False)


def test_shift_time_is_utc_plus_8():
    assert format_shift_time(epoch(9, 0)) == "09:00"
    assert format_shift_time(None) is None
