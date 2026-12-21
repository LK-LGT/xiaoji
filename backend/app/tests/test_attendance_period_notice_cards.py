"""周期提醒卡片（2026-12-14）：周卡 / 月卡 / 核对卡 / 回执 / 催办卡。"""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from backend.app.services.feishu_card import (
    ACTION_ATTENDANCE_RECONCILE_CONFIRM,
    ACTION_ATTENDANCE_RECONCILE_DISPUTE,
    build_attendance_monthly_card,
    build_attendance_reconcile_card,
    build_attendance_reconcile_remind_card,
    build_attendance_reconcile_result_card,
    build_attendance_weekly_card,
)


def day(
    work_date: date,
    weekday: str,
    label: str,
    *,
    abnormal: bool = True,
    times: str = "",
) -> SimpleNamespace:
    return SimpleNamespace(
        work_date=work_date,
        weekday_label=weekday,
        abnormal=abnormal,
        label=label,
        times=times,
    )


def elements(card: dict) -> list[dict]:
    return list((card.get("body") or {}).get("elements") or [])


def flatten(card: dict) -> str:
    """把卡片里所有文本拼起来，便于断言。"""
    parts = [str(element) for element in elements(card)]
    parts.append(str(card.get("header") or ""))
    return "\n".join(parts)


def buttons(card: dict) -> list[dict]:
    return [element for element in elements(card) if element.get("tag") == "button"]


ABSENT = [
    day(date(2026, 11, 16), "周一", "迟到 18 分钟", times="09:18 → 19:20"),
    day(date(2026, 11, 21), "周六", "缺上班卡", times=""),
]


# ---------------------------------------------------------------------------
# 周卡
# ---------------------------------------------------------------------------


def test_weekly_card_lists_abnormal_days_with_times():
    card = build_attendance_weekly_card(
        employee_name="童正信",
        start=date(2026, 11, 16),
        end=date(2026, 11, 22),
        absent_days=ABSENT,
        counts={"late": 1, "missing": 1},
        no_shift=False,
        url="https://perf.example.com",
    )
    text = flatten(card)

    assert card["header"]["template"] == "turquoise"
    assert "上周打卡记录" in text
    assert "11/16 – 11/22" in text
    assert "童正信" in text
    assert "11/16 周一" in text
    assert "09:18 → 19:20" in text
    assert "迟到 18 分钟" in text
    assert "11/21 周六" in text
    assert "缺上班卡" in text
    assert "合计" in text
    assert len(buttons(card)) == 1


def test_weekly_card_without_absence_says_no_anomaly():
    card = build_attendance_weekly_card(
        employee_name="张三",
        start=date(2026, 11, 16),
        end=date(2026, 11, 22),
        absent_days=[],
        counts={},
        no_shift=False,
        url="",
    )
    text = flatten(card)

    assert "上周考勤无异常" in text
    assert buttons(card) == []


def test_weekly_card_no_shift_has_no_times_or_late_text():
    card = build_attendance_weekly_card(
        employee_name="李四",
        start=date(2026, 11, 16),
        end=date(2026, 11, 22),
        absent_days=[
            day(date(2026, 11, 18), "周三", "无打卡记录"),
            day(date(2026, 11, 19), "周四", "缺下班卡"),
        ],
        counts={"missing": 2},
        no_shift=True,
        url="",
    )
    text = flatten(card)

    assert "无打卡记录" in text
    assert "缺下班卡" in text
    assert "迟到" not in text
    assert "09:" not in text


def test_weekly_card_lists_every_day_including_normal():
    week = [
        day(date(2026, 11, 16), "周一", "正常", abnormal=False, times="09:02 → 19:05"),
        day(date(2026, 11, 17), "周二", "正常", abnormal=False, times="09:05 → 19:10"),
        day(date(2026, 11, 18), "周三", "休息（免打卡）", abnormal=False),
        day(date(2026, 11, 19), "周四", "正常", abnormal=False, times="09:00 → 19:00"),
        day(date(2026, 11, 20), "周五", "正常", abnormal=False, times="09:01 → 19:02"),
        day(date(2026, 11, 21), "周六", "休息（免打卡）", abnormal=False),
        day(date(2026, 11, 22), "周日", "正常", abnormal=False, times="10:00 → 19:00"),
    ]
    card = build_attendance_weekly_card(
        employee_name="张三",
        start=date(2026, 11, 16),
        end=date(2026, 11, 22),
        absent_days=[],
        counts={"rest": 2},
        no_shift=False,
        url="",
        days=week,
    )
    text = flatten(card)

    for expected in (
        "11/16 周一 09:02 → 19:05 正常",
        "11/17 周二 09:05 → 19:10 正常",
        "11/18 周三 休息（免打卡）",
        "11/19 周四 09:00 → 19:00 正常",
        "11/20 周五 09:01 → 19:02 正常",
        "11/21 周六 休息（免打卡）",
        "11/22 周日 10:00 → 19:00 正常",
    ):
        assert expected in text
    assert "上周考勤无异常" in text


def test_weekly_card_fills_missing_days_without_records():
    card = build_attendance_weekly_card(
        employee_name="张三",
        start=date(2026, 11, 16),
        end=date(2026, 11, 22),
        absent_days=[],
        counts={},
        no_shift=False,
        url="",
        days=[
            day(date(2026, 11, 16), "周一", "正常", abnormal=False, times="09:00 → 18:00"),
        ],
    )
    text = flatten(card)

    assert "11/16 周一 09:00 → 18:00 正常" in text
    assert "11/17 周二 无记录" in text
    assert "11/22 周日 无记录" in text


def test_weekly_card_lists_each_day_once_with_abnormal_and_leave():
    card = build_attendance_weekly_card(
        employee_name="张三",
        start=date(2026, 11, 16),
        end=date(2026, 11, 22),
        absent_days=[day(date(2026, 11, 16), "周一", "迟到 18 分钟", times="09:18 → 19:20")],
        counts={"late": 1, "leave": 1},
        no_shift=False,
        url="",
        days=[
            day(date(2026, 11, 16), "周一", "迟到 18 分钟", times="09:18 → 19:20"),
            day(date(2026, 11, 17), "周二", "年假", abnormal=False),
        ],
        leave_days=[day(date(2026, 11, 17), "周二", "年假", abnormal=False)],
    )
    text = flatten(card)

    assert text.count("11/16 周一") == 1
    assert text.count("11/17 周二") == 1
    assert "合计：" in text
    assert "11/18 周三 无记录" in text


# ---------------------------------------------------------------------------
# 月卡
# ---------------------------------------------------------------------------


def test_monthly_card_lists_every_abnormal_day():
    absent = [
        day(date(2026, 11, index), "周X", "迟到 5 分钟") for index in range(1, 28)
    ]
    card = build_attendance_monthly_card(
        employee_name="童正信",
        start=date(2026, 11, 1),
        end=date(2026, 11, 27),
        absent_days=absent,
        counts={"late": 27},
        no_shift=False,
        url="",
    )
    text = flatten(card)

    assert card["header"]["template"] == "orange"
    assert "本月考勤" in text
    assert "11/01 – 11/27" in text
    for index in range(1, 28):
        assert f"11/{index:02d}" in text


def test_monthly_card_without_absence():
    card = build_attendance_monthly_card(
        employee_name="张三",
        start=date(2026, 11, 1),
        end=date(2026, 11, 27),
        absent_days=[],
        counts={},
        no_shift=False,
        url="",
    )

    assert "本月考勤无异常" in flatten(card)


# ---------------------------------------------------------------------------
# 核对卡
# ---------------------------------------------------------------------------


def test_reconcile_card_has_confirm_and_dispute_buttons():
    card = build_attendance_reconcile_card(
        employee_name="童正信",
        period_label="11 月",
        absent_days=ABSENT,
        counts={"late": 1, "missing": 1},
        no_shift=False,
        employee_id="E1",
        period_key="2026-11",
        url="https://perf.example.com/attendance",
    )
    text = flatten(card)
    found = buttons(card)

    assert card["header"]["template"] == "blue"
    assert "11 月考勤核对" in text
    assert [button["text"]["content"] for button in found] == [
        "确认无误",
        "有异议",
        "查看明细",
    ]
    confirm = found[0]
    assert confirm["behaviors"][0]["value"]["action"] == (
        ACTION_ATTENDANCE_RECONCILE_CONFIRM
    )
    assert confirm["behaviors"][0]["value"]["employee_id"] == "E1"
    assert confirm["behaviors"][0]["value"]["period_key"] == "2026-11"
    assert "open_id" not in str(confirm)
    dispute = found[1]
    assert dispute["behaviors"][0]["value"]["action"] == (
        ACTION_ATTENDANCE_RECONCILE_DISPUTE
    )


def test_reconcile_card_without_url_has_two_buttons():
    card = build_attendance_reconcile_card(
        employee_name="张三",
        period_label="11 月",
        absent_days=[],
        counts={},
        no_shift=False,
        employee_id="E1",
        period_key="2026-11",
        url="",
    )

    assert [button["text"]["content"] for button in buttons(card)] == [
        "确认无误",
        "有异议",
    ]


def test_reconcile_result_card_statuses():
    confirmed = flatten(
        build_attendance_reconcile_result_card(period_label="11 月", status="confirmed")
    )
    locked = flatten(
        build_attendance_reconcile_result_card(period_label="11 月", status="locked")
    )
    disputed = flatten(
        build_attendance_reconcile_result_card(period_label="11 月", status="disputed")
    )

    assert "已确认" in confirmed
    assert "锁定" in locked
    assert "异议" in disputed


def test_remind_card_mentions_deadline():
    card = build_attendance_reconcile_remind_card(
        employee_name="童正信",
        period_label="11 月",
        absent_days=ABSENT,
        counts={"late": 1},
        employee_id="E1",
        period_key="2026-11",
    )
    text = flatten(card)

    assert card["header"]["template"] == "red"
    assert "待确认" in text
    assert [button["text"]["content"] for button in buttons(card)] == ["确认无误"]
