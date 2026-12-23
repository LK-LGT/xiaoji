"""引擎单元测试：多部门差异化考勤规则判定（2026-12-18）。"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from backend.app.services import attendance_judgment as j

UTC8 = timezone(timedelta(hours=8))


def ts(day: date, hh: int, mm: int, ss: int = 0) -> int:
    dt = datetime(day.year, day.month, day.day, hh, mm, ss, tzinfo=UTC8)
    return int(dt.timestamp())


def ts_min(day: date, minute_of_day: int) -> int:
    """day 当天第 minute_of_day 分钟（可为负/超 1440，支持跨午夜）。"""
    base = datetime(day.year, day.month, day.day, tzinfo=UTC8)
    return int((base + timedelta(minutes=minute_of_day)).timestamp())


def rec(
    day: date,
    *,
    shift_seq: int = 0,
    task_shift_type: int = 0,
    in_result: str = "Normal",
    out_result: str = "Normal",
    in_time: int | None = None,
    out_time: int | None = None,
    shift_in: int | None = None,
    shift_out: int | None = None,
    anomaly_types: list[str] | None = None,
):
    return SimpleNamespace(
        work_date=day,
        shift_seq=shift_seq,
        task_shift_type=task_shift_type,
        check_in_result=in_result,
        check_out_result=out_result,
        check_in_time=in_time,
        check_out_time=out_time,
        check_in_shift_time=shift_in,
        check_out_shift_time=shift_out,
        anomaly_types=anomaly_types or [],
    )


def shift_day(day: date, *, work: bool = True, shift_id: str = "s1"):
    return SimpleNamespace(work_date=day, is_workday=work, shift_id=shift_id)


FLEX = j.EffectiveRule(
    rule_key="flex",
    rule_type=j.RULE_FLEX_TIME,
    start_minute=10 * 60,
    end_minute=19 * 60,
    late_grace_until_minute=10 * 60 + 30,
    required_minutes=540,
)
FLEX_LEADER = j.EffectiveRule(
    rule_key="flex",
    rule_type=j.RULE_FIXED_TIME,
    start_minute=10 * 60,
    end_minute=19 * 60,
    late_buffer=j.LateBuffer(5, 30),
)
FIXED = j.EffectiveRule(
    rule_key="fixed",
    rule_type=j.RULE_FIXED_TIME,
    start_minute=11 * 60,
    end_minute=20 * 60,
    late_buffer=j.LateBuffer(5, 30),
)
BUFFER = j.EffectiveRule(
    rule_key="buffer",
    rule_type=j.RULE_MONTHLY_BUFFER,
    late_buffer=j.LateBuffer(5, 30),
)
HOURS = j.EffectiveRule(rule_key="live", rule_type=j.RULE_HOURS_ONLY)
EXEMPT = j.EffectiveRule(rule_key="biz", rule_type=j.RULE_EXEMPT, leader_exempt=True)
TODAY = date(2026, 12, 18)


def judge_day(day, records, rule, *, shift=None, leave=False, today=TODAY):
    days = j.judge_month(
        {day: records},
        {day: shift if shift is not None else shift_day(day)},
        {day} if leave else set(),
        rule,
        today=today,
    )
    return days[day]


# ── 弹性班 ──


def test_flex_grace_boundaries():
    d = date(2026, 12, 10)
    ok1 = judge_day(d, [rec(d, in_time=ts(d, 10, 30, 0), out_time=ts(d, 19, 30))], FLEX)
    assert ok1.status == j.STATUS_NORMAL
    ok2 = judge_day(d, [rec(d, in_time=ts(d, 10, 30, 59), out_time=ts(d, 19, 30))], FLEX)
    assert ok2.status == j.STATUS_NORMAL
    late = judge_day(d, [rec(d, in_time=ts(d, 10, 31, 0), out_time=ts(d, 19, 31))], FLEX)
    assert late.status == j.STATUS_LATE
    assert late.late_minutes == 1


def test_flex_required_nine_hours():
    d = date(2026, 12, 10)
    # 10:20 到 → 19:20 后下班
    early = judge_day(d, [rec(d, in_time=ts(d, 10, 20), out_time=ts(d, 19, 19, 59))], FLEX)
    assert early.status == j.STATUS_EARLY
    assert early.early_minutes == 1
    ok = judge_day(d, [rec(d, in_time=ts(d, 10, 20), out_time=ts(d, 19, 20))], FLEX)
    assert ok.status == j.STATUS_NORMAL
    # 9:00 到 19:00 正常
    ok2 = judge_day(d, [rec(d, in_time=ts(d, 9, 0), out_time=ts(d, 19, 0))], FLEX)
    assert ok2.status == j.STATUS_NORMAL


def test_flex_missing_and_absent():
    d = date(2026, 12, 10)
    missing = judge_day(d, [rec(d, in_time=ts(d, 9, 50), in_result="Normal", out_result="Lack")], FLEX)
    assert missing.status == j.STATUS_MISSING
    assert "missing_punch" in missing.anomaly_types
    absent = judge_day(
        d,
        [rec(d, in_result="Lack", out_result="Lack")],
        FLEX,
    )
    assert absent.status == j.STATUS_ABSENT
    assert absent.anomaly_types == ()


def test_flex_ordinary_has_no_buffer():
    days = {}
    for dd in [date(2026, 12, 1), date(2026, 12, 2)]:
        days[dd] = [rec(dd, in_time=ts(dd, 10, 35), out_time=ts(dd, 19, 35))]
    out = j.judge_month(
        days,
        {dd: shift_day(dd) for dd in days},
        set(),
        FLEX,
        today=TODAY,
    )
    assert all(day.status == j.STATUS_LATE for day in out.values())


# ── 固定班与月度缓冲 ──


def test_fixed_boundary_and_buffer():
    d1 = date(2026, 12, 1)
    d2 = date(2026, 12, 2)
    # 买手 11:00 迟到 6 分钟 → 缓冲内不记
    out = j.judge_month(
        {
            d1: [rec(d1, in_time=ts(d1, 11, 6), out_time=ts(d1, 20, 0))],
            d2: [rec(d2, in_time=ts(d2, 11, 0), out_time=ts(d2, 20, 0))],
        },
        {d1: shift_day(d1), d2: shift_day(d2)},
        set(),
        FIXED,
        today=TODAY,
    )
    assert out[d1].status == j.STATUS_NORMAL
    assert out[d1].late_waived_minutes == 6
    assert "缓冲期内不计" in out[d1].buffer_note
    assert out[d2].status == j.STATUS_NORMAL


def test_fixed_uses_record_shift_times_over_rule_default():
    """买手固定班默认 11:00-20:00，但个人排班为 10:00-19:00 时按排班时间判定。"""
    d = date(2026, 12, 14)
    shift_in = ts(d, 10, 0)
    shift_out = ts(d, 19, 0)
    recs = [
        rec(
            d,
            in_time=shift_in,
            out_time=shift_out,
            shift_in=shift_in,
            shift_out=shift_out,
        )
    ]
    out = j.judge_month({d: recs}, {d: shift_day(d)}, set(), FIXED, today=TODAY)
    assert out[d].status == j.STATUS_NORMAL
    assert out[d].anomaly_types == ()


def test_fixed_uses_record_shift_time_for_late():
    d = date(2026, 12, 14)
    shift_in = ts(d, 10, 0)
    shift_out = ts(d, 19, 0)
    recs = [
        rec(
            d,
            in_time=ts(d, 10, 31),
            out_time=shift_out,
            shift_in=shift_in,
            shift_out=shift_out,
        )
    ]
    out = j.judge_month({d: recs}, {d: shift_day(d)}, set(), FIXED, today=TODAY)
    assert out[d].status == j.STATUS_LATE
    assert out[d].late_minutes == 31


def test_buffer_triggers_on_count_and_keeps_later():
    days = j.month_range(2026, 12)
    recs = {}
    shifts = {}
    for dd in days[:7]:
        recs[dd] = [rec(dd, in_time=ts(dd, 11, 3), out_time=ts(dd, 20, 0))]
        shifts[dd] = shift_day(dd)
    out = j.judge_month(recs, shifts, set(), FIXED, today=TODAY)
    # 前 5 次缓冲内（各 3 分钟，累计 15）
    for dd in days[:5]:
        assert out[dd].status == j.STATUS_NORMAL
        assert out[dd].late_waived_minutes == 3
    # 第 6 次触发，从触发当次起计迟到
    assert out[days[5]].status == j.STATUS_LATE
    assert out[days[5]].late_minutes == 3
    assert out[days[6]].status == j.STATUS_LATE


def test_buffer_triggers_when_minutes_reach_30():
    days = j.month_range(2026, 12)
    recs = {}
    shifts = {}
    # 3 次各 10 分钟：第 3 次累计恰好 30 → 触发，第 3 次起计迟到
    for dd in days[:3]:
        recs[dd] = [rec(dd, in_time=ts(dd, 11, 10), out_time=ts(dd, 20, 0))]
        shifts[dd] = shift_day(dd)
    out = j.judge_month(recs, shifts, set(), FIXED, today=TODAY)
    assert out[days[0]].status == j.STATUS_NORMAL
    assert out[days[1]].status == j.STATUS_NORMAL
    assert out[days[2]].status == j.STATUS_LATE


def test_buffer_does_not_waive_early_or_missing():
    dd = date(2026, 12, 1)
    out = j.judge_month(
        {dd: [rec(dd, in_time=ts(dd, 11, 2), out_time=ts(dd, 19, 55), out_result="Early")]},
        {dd: shift_day(dd)},
        set(),
        FIXED,
        today=TODAY,
    )
    assert out[dd].status == j.STATUS_EARLY
    assert "early_leave" in out[dd].anomaly_types


def test_buffer_resets_across_months():
    nov = date(2026, 11, 30)
    dec = date(2026, 12, 1)
    out_nov = j.judge_month(
        {nov: [rec(nov, in_time=ts(nov, 11, 1), out_time=ts(nov, 20, 0))]},
        {nov: shift_day(nov)},
        set(),
        FIXED,
        today=TODAY,
    )
    out_dec = j.judge_month(
        {dec: [rec(dec, in_time=ts(dec, 11, 1), out_time=ts(dec, 20, 0))]},
        {dec: shift_day(dec)},
        set(),
        FIXED,
        today=TODAY,
    )
    # 两个自然月各自第一次迟到都在缓冲内
    assert out_nov[nov].status == j.STATUS_NORMAL
    assert out_dec[dec].status == j.STATUS_NORMAL


# ── 排班缓冲 ──


def test_monthly_buffer_uses_feishu_shift_times():
    d = date(2026, 12, 10)
    shift_in = ts_min(d, 9 * 60)
    shift_out = ts_min(d, 18 * 60)
    recs = [rec(d, in_time=shift_in + 60, out_time=shift_out, shift_in=shift_in, shift_out=shift_out)]
    out = j.judge_month({d: recs}, {d: shift_day(d)}, set(), BUFFER, today=TODAY)
    assert out[d].status == j.STATUS_NORMAL
    assert out[d].late_waived_minutes == 1


def test_monthly_buffer_noneedcheck_semantics():
    d = date(2026, 12, 10)
    # 双端 NoNeedCheck → 请假/免打卡，不计应出勤
    both = [rec(d, in_result="NoNeedCheck", out_result="NoNeedCheck")]
    out = j.judge_month({d: both}, {d: shift_day(d)}, set(), BUFFER, today=TODAY)
    assert out[d].status == j.STATUS_LEAVE
    assert out[d].expected is False
    # Normal + NoNeedCheck：只判上班端
    shift_in = ts_min(d, 9 * 60)
    shift_out = ts_min(d, 18 * 60)
    half = [rec(d, in_result="Normal", out_result="NoNeedCheck", in_time=shift_in + 600, shift_in=shift_in, shift_out=shift_out)]
    out2 = j.judge_month({d: half}, {d: shift_day(d)}, set(), BUFFER, today=TODAY)
    assert out2[d].status == j.STATUS_NORMAL
    assert out2[d].late_waived_minutes == 10


def test_monthly_buffer_no_shift_time_falls_back_to_raw():
    d = date(2026, 12, 10)
    recs = [rec(d, in_time=ts(d, 9, 0), out_time=ts(d, 18, 0), anomaly_types=["late"])]
    out = j.judge_month({d: recs}, {d: shift_day(d)}, set(), BUFFER, today=TODAY)
    # 回退原始 late 且分钟 0，触发计数但缓冲内
    assert out[d].status == j.STATUS_NORMAL
    assert out[d].late_waived_minutes == 0
    assert "缓冲期内不计" in out[d].buffer_note


def test_cross_midnight_shift():
    d = date(2026, 12, 10)
    shift_in = ts_min(d, 22 * 60)
    shift_out = ts_min(d, 24 * 60 + 6 * 60)  # 次日 06:00
    recs = [rec(d, in_time=shift_in, out_time=shift_out + 120, shift_in=shift_in, shift_out=shift_out)]
    out = j.judge_month({d: recs}, {d: shift_day(d)}, set(), BUFFER, today=TODAY)
    assert out[d].status == j.STATUS_NORMAL


# ── 直播 hours_only ──


def test_hours_only_uses_result_fields():
    d = date(2026, 12, 10)
    recs = [rec(d, in_result="Normal", out_result="Normal", in_time=None, out_time=None)]
    out = j.judge_month({d: recs}, {d: shift_day(d)}, set(), HOURS, today=TODAY)
    assert out[d].status == j.STATUS_NORMAL
    assert out[d].actual is True
    # 不判迟到
    recs2 = [rec(d, in_time=ts(d, 23, 0), out_time=ts(d, 23, 30))]
    out2 = j.judge_month({d: recs2}, {d: shift_day(d)}, set(), HOURS, today=TODAY)
    assert out2[d].status == j.STATUS_NORMAL
    # Lack → 缺卡
    recs3 = [rec(d, in_result="Normal", out_result="Lack", in_time=ts(d, 9, 0), out_time=None)]
    out3 = j.judge_month({d: recs3}, {d: shift_day(d)}, set(), HOURS, today=TODAY)
    assert out3[d].status == j.STATUS_MISSING
    # 两端都缺 → 旷工
    recs4 = [rec(d, in_result="Lack", out_result="Lack")]
    out4 = j.judge_month({d: recs4}, {d: shift_day(d)}, set(), HOURS, today=TODAY)
    assert out4[d].status == j.STATUS_ABSENT


# ── 免打卡主管 ──


def test_exempt_supervisor():
    d = date(2026, 12, 10)
    out = j.judge_month(
        {},
        {d: shift_day(d)},
        set(),
        EXEMPT,
        today=TODAY,
    )
    assert out[d].status == j.STATUS_EXEMPT
    assert out[d].expected is True
    assert out[d].actual is True
    assert out[d].anomaly_types == ()

    rest = j.judge_month({}, {d: shift_day(d, work=False)}, set(), EXEMPT, today=TODAY)
    assert rest[d].status == j.STATUS_REST
    unassigned = j.judge_month({}, {}, set(), EXEMPT, today=TODAY, dates=[d])
    assert unassigned[d].status == j.STATUS_UNSCHEDULED
    assert unassigned[d].expected is False


def test_rest_day_with_punch_counts_as_rest_work_without_anomaly():
    d = date(2026, 12, 10)
    records = [
        rec(
            d,
            task_shift_type=1,
            in_time=ts(d, 11, 30),
            out_time=ts(d, 19, 0),
            anomaly_types=["late", "missing_punch"],
        )
    ]
    out = j.judge_month(
        {d: records}, {d: shift_day(d, work=False)}, set(), FLEX, today=TODAY
    )
    assert out[d].status == j.STATUS_REST_WORK
    assert out[d].expected is False
    assert out[d].actual is True
    assert out[d].work_hours == 7.5
    assert out[d].anomaly_types == ()

    # 休息日无实际打卡仍为休息
    no_punch = [rec(d, in_result="NoNeedCheck", out_result="NoNeedCheck")]
    rest = j.judge_month(
        {d: no_punch}, {d: shift_day(d, work=False)}, set(), FLEX, today=TODAY
    )
    assert rest[d].status == j.STATUS_REST
    assert rest[d].actual is False


# ── 请假 / 多段 / 加班 / 待打卡 / 未来 ──


def test_leave_and_pending_and_future():
    d = date(2026, 12, 10)
    out = j.judge_month({}, {d: shift_day(d)}, {d}, FLEX, today=TODAY)
    assert out[d].status == j.STATUS_LEAVE
    assert out[d].expected is False

    today = date(2026, 12, 18)
    pending_out = judge_day(today, [rec(today, in_time=ts(today, 10, 0), out_time=None, out_result="Todo")], FLEX, today=today)
    assert pending_out.status == j.STATUS_PENDING_OUT

    pending_in = judge_day(today, [rec(today, in_result="Todo", out_result="Todo", in_time=None, out_time=None)], FLEX, today=today)
    assert pending_in.status == j.STATUS_PENDING_IN

    no_records = judge_day(today, [], FLEX, today=today)
    assert no_records.status == j.STATUS_PENDING_IN

    future = judge_day(date(2026, 12, 19), [], FLEX, today=today)
    assert future.status == j.STATUS_PENDING_IN
    assert future.expected is False

    # 下班端无需打卡：已打上班卡则按规则正常，不显示待打下班卡
    waived_out = judge_day(
        today,
        [rec(today, in_time=ts(today, 10, 0), in_result="Normal", out_result="NoNeedCheck", out_time=None)],
        FLEX,
        today=today,
    )
    assert waived_out.status == j.STATUS_NORMAL


def test_multi_shift_first_in_last_out_middle_missing():
    d = date(2026, 12, 10)
    s1_in = ts_min(d, 9 * 60)
    s1_out = ts_min(d, 12 * 60)
    s2_in = ts_min(d, 13 * 60)
    s2_out = ts_min(d, 18 * 60)
    recs = [
        rec(d, shift_seq=0, in_time=s1_in, out_time=s1_out, shift_in=s1_in, shift_out=s1_out),
        rec(d, shift_seq=1, in_time=s2_in, out_time=s2_out, shift_in=s2_in, shift_out=s2_out),
    ]
    ok = j.judge_month({d: recs}, {d: shift_day(d)}, set(), BUFFER, today=TODAY)
    assert ok[d].status == j.STATUS_NORMAL

    # 中间段缺下班卡 → 缺卡
    recs_bad = [
        rec(d, shift_seq=0, in_time=s1_in, out_time=s1_out, shift_in=s1_in, shift_out=s1_out),
        rec(d, shift_seq=1, in_time=s1_in, out_time=None, out_result="Lack", shift_in=s2_in, shift_out=s2_out),
        rec(d, shift_seq=2, in_time=s2_in, out_time=s2_out, shift_in=s2_in, shift_out=s2_out),
    ]
    bad = j.judge_month({d: recs_bad}, {d: shift_day(d)}, set(), BUFFER, today=TODAY)
    assert "missing_punch" in bad[d].anomaly_types


def test_overtime_segment_excluded():
    d = date(2026, 12, 10)
    recs = [
        rec(d, shift_seq=0, in_time=ts(d, 10, 0), out_time=ts(d, 19, 30)),
        rec(d, shift_seq=1, task_shift_type=1, in_result="Lack", out_result="Lack"),
    ]
    out = j.judge_month({d: recs}, {d: shift_day(d)}, set(), FLEX, today=TODAY)
    assert out[d].status == j.STATUS_NORMAL
