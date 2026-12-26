"""【多部门差异化考勤规则】纯函数判定引擎（设计 2026-12-18）。

本模块不访问数据库、不写日志、不依赖 FastAPI，输入为已加载的
``AttendanceRecord`` / ``EmployeeShiftDay`` 等对象，按部门规则现算员工每日
生效考勤判定（含月度迟到缓冲）。

规则类型：
- ``legacy``：未配置规则的部门（调用方走原逻辑，引擎返回 legacy 标记）；
- ``flex_time``：弹性班（10:00–19:00，宽限至 10:30，满 9 小时顺延）；
- ``fixed_time``：固定班（买手 11:00–20:00、短视频 10:30–19:30 等）；
- ``monthly_buffer``：按飞书排班班次 + 月度迟到缓冲（客服部、版房）；
- ``hours_only``：只看打卡有无与工时，不判迟到早退（直播部）；
- ``exempt``：免打卡主管（买手部、商务部主管）；
- ``shift_flex``：排班弹性（仓储部）——按个人排班班次时长判早退（早来可早走），
  早退按当月累计缓冲（如当月累计 < 30 分钟不计）。

时间粒度：所有时间字段为 epoch 秒，统一换算为 ``epoch 分钟 = ts // 60``
比较（不依赖时区、天然支持跨午夜班次）；规则里的 ``HH:MM`` 按 UTC+8
（固定 +8 偏移）换算为 ``work_date`` 当天的分钟基准。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from typing import Any

UTC8 = timezone(timedelta(hours=8))

# 状态常量（与 attendance_management 现有中文状态保持一致）
STATUS_UNSCHEDULED = "未排班"
STATUS_REST = "休息"
STATUS_REST_WORK = "休息日上班"
STATUS_PENDING_IN = "待打上班卡"
STATUS_PENDING_OUT = "待打下班卡"
# 兼容旧引用：不再作为统一展示文案
STATUS_PENDING = STATUS_PENDING_IN
STATUS_NORMAL = "正常"
STATUS_LATE = "迟到"
STATUS_EARLY = "早退"
STATUS_MISSING = "缺卡"
STATUS_ABSENT = "旷工"
STATUS_LEAVE = "请假/免打卡"
STATUS_EXEMPT = "免打卡"

RULE_LEGACY = "legacy"
RULE_FLEX_TIME = "flex_time"
RULE_FIXED_TIME = "fixed_time"
RULE_MONTHLY_BUFFER = "monthly_buffer"
RULE_HOURS_ONLY = "hours_only"
RULE_EXEMPT = "exempt"
# 排班弹性（仓储部，2026-12-24）：按个人排班班次时长判早退（早来可早走），
# 早退按当月累计缓冲（如当月累计 < 30 分钟不计）。
RULE_SHIFT_FLEX = "shift_flex"

RULE_TYPES = (
    RULE_FLEX_TIME,
    RULE_FIXED_TIME,
    RULE_MONTHLY_BUFFER,
    RULE_HOURS_ONLY,
    RULE_EXEMPT,
    RULE_SHIFT_FLEX,
)

ANOMALY_LATE = "late"
ANOMALY_EARLY = "early_leave"
ANOMALY_MISSING = "missing_punch"
ANOMALY_ORDER = (ANOMALY_LATE, ANOMALY_EARLY, ANOMALY_MISSING)

_NO_NEED_CHECK = "NoNeedCheck"
_LACK = "Lack"
_TODO = "Todo"
# 直播部 hours_only：以飞书结果字段为准判断该端是否已打卡
_PUNCH_RESULTS = {"Normal", "Late", "SeriousLate", "Early"}


@dataclass(frozen=True)
class LateBuffer:
    """月度迟到缓冲：当月迟到 ≤ max_count 次且累计 < max_minutes 分钟不记迟到。"""

    max_count: int = 5
    max_minutes: int = 30
    trigger: str = "from_trigger"


@dataclass(frozen=True)
class EarlyBuffer:
    """月度早退累计：当月累计早退分钟 < threshold_minutes 时整月不计早退；
    达到或超过阈值时按实际早退分钟计入（核减相应工时）。"""

    threshold_minutes: int = 30


@dataclass(frozen=True)
class EffectiveRule:
    """员工生效规则（由 attendance_rule_config.resolve_employee_rule 产出）。"""

    rule_key: str = ""
    rule_type: str = RULE_LEGACY
    start_minute: int | None = None
    end_minute: int | None = None
    late_grace_until_minute: int | None = None
    required_minutes: int | None = None
    late_buffer: LateBuffer | None = None
    leader_exempt: bool = False
    early_buffer: EarlyBuffer | None = None
    # shift_flex 岗位基准时间（如仓储主管 09:00–18:00），覆盖个人排班班次
    position_start_minute: int | None = None
    position_end_minute: int | None = None

    @property
    def is_legacy(self) -> bool:
        return self.rule_type == RULE_LEGACY


@dataclass(frozen=True)
class DayJudgment:
    """员工某一天的生效考勤判定。"""

    work_date: date
    status: str
    anomaly_types: tuple[str, ...] = ()
    raw_anomaly_types: tuple[str, ...] = ()
    late_minutes: int = 0
    early_minutes: int = 0
    late_waived_minutes: int = 0
    early_waived_minutes: int = 0
    buffer_note: str = ""
    work_hours: float = 0.0
    expected: bool = False
    actual: bool = False
    missing_ends: tuple[str, ...] = ()

    def has_anomaly(self) -> bool:
        return bool(self.anomaly_types)


def parse_hhmm(value: str) -> int:
    """把 ``HH:MM`` 解析为分钟数（0–1439），非法值抛 ValueError。"""
    text = (value or "").strip()
    parts = text.split(":")
    if len(parts) != 2:
        raise ValueError(f"时间格式应为 HH:MM：{value!r}")
    hour_text, minute_text = parts
    if not (hour_text.isdigit() and minute_text.isdigit()):
        raise ValueError(f"时间格式应为 HH:MM：{value!r}")
    hour, minute = int(hour_text), int(minute_text)
    if not (0 <= hour <= 23 and 0 <= minute <= 59) or len(hour_text) != 2 or len(minute_text) != 2:
        raise ValueError(f"时间格式应为 HH:MM：{value!r}")
    return hour * 60 + minute


def day_base_minute(day: date) -> int:
    """``day`` 当天 UTC+8 零点的 epoch 分钟。"""
    midnight = datetime(day.year, day.month, day.day, tzinfo=UTC8)
    return int(midnight.timestamp()) // 60


def month_range(year: int, month: int) -> list[date]:
    """自然月全部日期。"""
    start = date(year, month, 1)
    if month == 12:
        end = date(year + 1, 1, 1)
    else:
        end = date(year, month + 1, 1)
    days: list[date] = []
    cursor = start
    while cursor < end:
        days.append(cursor)
        cursor += timedelta(days=1)
    return days


def month_bounds_of(day: date) -> tuple[date, date]:
    """``day`` 所在自然月的首尾日期（含）。"""
    start = date(day.year, day.month, 1)
    if day.month == 12:
        end = date(day.year + 1, 1, 1) - timedelta(days=1)
    else:
        end = date(day.year, day.month + 1, 1) - timedelta(days=1)
    return start, end


def _schedule_state(shift_day: Any) -> str:
    if shift_day is None:
        return "unassigned"
    if not getattr(shift_day, "is_workday", False) or (
        getattr(shift_day, "shift_id", "") or ""
    ) in ("", "0"):
        return "rest"
    return "work"


def _is_overtime(record: Any) -> bool:
    try:
        return int(getattr(record, "task_shift_type", 0) or 0) == 1
    except (TypeError, ValueError):
        return False


def _result(record: Any, attr: str) -> str:
    return str(getattr(record, attr, "") or "").strip()


def _ts(record: Any, attr: str) -> int | None:
    value = getattr(record, attr, None)
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _valid_shift_ts(value: int | None) -> int | None:
    if value is None or value <= 0:
        return None
    return value


def _raw_anomalies(records: Sequence[Any]) -> tuple[str, ...]:
    present: set[str] = set()
    for row in records:
        for key in getattr(row, "anomaly_types", None) or []:
            present.add(str(key))
    return tuple(key for key in ANOMALY_ORDER if key in present)


def _record_work_hours(record: Any) -> float:
    check_in = _ts(record, "check_in_time")
    check_out = _ts(record, "check_out_time")
    if check_in is None or check_out is None:
        return 0.0
    seconds = check_out - check_in
    if seconds <= 0:
        return 0.0
    return seconds / 3600


def _end_state(record: Any, end: str, *, hours_only: bool) -> str:
    """返回 ``waived`` / ``present`` / ``absent``。"""
    result = _result(record, "check_in_result" if end == "in" else "check_out_result")
    if result == _NO_NEED_CHECK:
        return "waived"
    if hours_only:
        return "present" if result in _PUNCH_RESULTS else "absent"
    ts = _ts(record, "check_in_time" if end == "in" else "check_out_time")
    if ts is not None:
        return "present"
    # 有结果字段但无时间戳（如 Normal 却时间为空）仅 hours_only 认可，其余按缺失
    return "absent"


def _empty_day(day: date, status: str, *, expected: bool = False, actual: bool = False, work_hours: float = 0.0) -> DayJudgment:
    return DayJudgment(
        work_date=day,
        status=status,
        expected=expected,
        actual=actual,
        work_hours=round(work_hours, 4),
    )


def _judge_one(
    day: date,
    records: Sequence[Any],
    shift_day: Any,
    on_leave: bool,
    rule: EffectiveRule,
    *,
    today: date,
) -> DayJudgment:
    state = _schedule_state(shift_day)
    if state == "unassigned":
        return _empty_day(day, STATUS_UNSCHEDULED)
    if state == "rest":
        # 排休但实际有打卡（含加班班段）：视为休息日上班，不计应出勤/异常，但计实际出勤与工时
        punched = any(
            _ts(row, "check_in_time") is not None or _ts(row, "check_out_time") is not None
            for row in records
        )
        if not punched:
            return _empty_day(day, STATUS_REST)
        rest_work_hours = sum(_record_work_hours(row) for row in records)
        return DayJudgment(
            work_date=day,
            status=STATUS_REST_WORK,
            work_hours=round(rest_work_hours, 4),
            expected=False,
            actual=True,
        )
    if on_leave:
        return _empty_day(day, STATUS_LEAVE)
    if day > today:
        return DayJudgment(work_date=day, status=STATUS_PENDING)

    work_records = sorted(
        (row for row in records if not _is_overtime(row)),
        key=lambda row: int(getattr(row, "shift_seq", 0) or 0),
    )
    all_records = list(records)
    work_hours = sum(_record_work_hours(row) for row in all_records)
    raw_types = _raw_anomalies(work_records)

    # 免打卡主管：不判迟到/早退/缺卡/旷工，排班工作日计应出勤与实际出勤
    if rule.rule_type == RULE_EXEMPT:
        return DayJudgment(
            work_date=day,
            status=STATUS_EXEMPT,
            raw_anomaly_types=raw_types,
            work_hours=round(work_hours, 4),
            expected=True,
            actual=True,
        )

    if not work_records:
        # 排班工作日但无任何记录：当天 → 待打卡；历史 → 旷工
        if day >= today:
            return DayJudgment(
                work_date=day,
                status=STATUS_PENDING_IN,
                expected=True,
                actual=False,
                work_hours=0.0,
            )
        return DayJudgment(
            work_date=day,
            status=STATUS_ABSENT,
            expected=True,
            actual=False,
            work_hours=0.0,
            missing_ends=("in", "out"),
        )

    hours_only = rule.rule_type == RULE_HOURS_ONLY

    # 双端 NoNeedCheck 且无请假 → 免打卡（不计应出勤/实际出勤）
    in_results = [_result(row, "check_in_result") for row in work_records]
    out_results = [_result(row, "check_out_result") for row in work_records]
    if all(res == _NO_NEED_CHECK for res in in_results) and all(
        res == _NO_NEED_CHECK for res in out_results
    ):
        return DayJudgment(
            work_date=day,
            status=STATUS_LEAVE,
            raw_anomaly_types=raw_types,
            work_hours=round(work_hours, 4),
            expected=False,
            actual=False,
        )

    # 逐班段判断各端状态
    row_end_states: list[tuple[Any, str, str]] = [
        (
            row,
            _end_state(row, "in", hours_only=hours_only),
            _end_state(row, "out", hours_only=hours_only),
        )
        for row in work_records
    ]
    first_row, first_in_state, _ = row_end_states[0]
    last_row, _, last_out_state = row_end_states[-1]

    in_waived = all(item[1] == "waived" for item in row_end_states)
    out_waived = all(item[2] == "waived" for item in row_end_states)

    check_in_ts = next(
        (_ts(row, "check_in_time") for row, state_in, _ in row_end_states if state_in == "present"),
        None,
    )
    check_out_ts = next(
        (
            _ts(row, "check_out_time")
            for row, _, state_out in reversed(row_end_states)
            if state_out == "present"
        ),
        None,
    )
    # hours_only 结果字段已打卡但无时间戳：视为已打卡
    in_present = in_waived or first_in_state == "present"
    out_present = out_waived or last_out_state == "present"

    actual = in_present or out_present

    # 段级缺卡：任一班段任一端缺失（免打卡端忽略）
    segment_missing = any(
        state_in == "absent" or state_out == "absent"
        for _, state_in, state_out in row_end_states
    )
    missing_in = (not in_waived) and (first_in_state == "absent")
    missing_out = (not out_waived) and (last_out_state == "absent")
    missing_ends: list[str] = []
    if missing_in:
        missing_ends.append("in")
    if missing_out:
        missing_ends.append("out")

    anomalies: set[str] = set()
    late_minutes = 0
    early_minutes = 0

    # 待打卡：当天（或未来）不完整 → 状态保留待打卡，旷工/普通缺卡不结算；
    # 但已经可观察到的迟到/早退以及飞书明确标记 Lack 的缺卡要实时计入统计。
    pending = day >= today and (not in_present or not out_present)
    explicit_lack = any(
        (state_in == "absent" and _result(row, "check_in_result") == _LACK)
        or (state_out == "absent" and _result(row, "check_out_result") == _LACK)
        for row, state_in, state_out in row_end_states
    )

    if (
        not pending
        and not in_present
        and not out_present
        and not in_waived
        and not out_waived
    ):
        if segment_missing and len(work_records) > 1:
            # 多段班次整体两端都无打卡仍按旷工
            pass
        return DayJudgment(
            work_date=day,
            status=STATUS_ABSENT,
            raw_anomaly_types=raw_types,
            work_hours=round(work_hours, 4),
            expected=True,
            actual=False,
            missing_ends=("in", "out"),
        )

    if not pending and (missing_in or missing_out or segment_missing):
        anomalies.add(ANOMALY_MISSING)
    if pending and explicit_lack:
        anomalies.add(ANOMALY_MISSING)

    if not hours_only:
        shift_in_ts = next(
            (
                _valid_shift_ts(_ts(row, "check_in_shift_time"))
                for row, _, _ in row_end_states
                if _valid_shift_ts(_ts(row, "check_in_shift_time")) is not None
            ),
            None,
        )
        shift_out_ts = next(
            (
                _valid_shift_ts(_ts(row, "check_out_shift_time"))
                for row, _, _ in reversed(row_end_states)
                if _valid_shift_ts(_ts(row, "check_out_shift_time")) is not None
            ),
            None,
        )
        base_min = day_base_minute(day)
        # 飞书「自由班/全天占位」班次的上下班时间为 00:00–23:59，不是真实排班时间段，
        # 不能当作班次时长/基准时间使用（否则弹性班会算出十几小时的假早退）。
        if (
            shift_in_ts is not None
            and shift_out_ts is not None
            and shift_in_ts // 60 == base_min
            and shift_out_ts // 60 >= base_min + 1439
        ):
            shift_in_ts = None
            shift_out_ts = None
        cutoff_min: int | None = None
        required_out_min: int | None = None

        if rule.rule_type == RULE_SHIFT_FLEX:
            # 排班弹性：基准取个人当天排班班次（岗位基准如仓储主管 09:00–18:00 优先），
            # 迟到按晚于基准上班时间；早退按「实际在岗工时 < 班次时长」折算分钟（早来可早走）。
            # 飞书结果 Lack 的端点视为缺卡：即使飞书附带了时间戳（如只打了一次卡被记作
            # 上班 20:42、下班 20:42），也不能拿它算迟到/工时不足，只记缺卡。
            flex_in_lack = _result(first_row, "check_in_result") == _LACK
            flex_out_lack = _result(last_row, "check_out_result") == _LACK
            if flex_in_lack or flex_out_lack:
                anomalies.add(ANOMALY_MISSING)
            flex_in_ts = None if flex_in_lack else check_in_ts
            flex_out_ts = None if flex_out_lack else check_out_ts
            baseline_in_min: int | None = None
            baseline_out_min: int | None = None
            if rule.position_start_minute is not None and rule.position_end_minute is not None:
                baseline_in_min = base_min + rule.position_start_minute
                baseline_out_min = base_min + rule.position_end_minute
            else:
                if shift_in_ts is not None:
                    baseline_in_min = shift_in_ts // 60
                if shift_out_ts is not None:
                    baseline_out_min = shift_out_ts // 60
            if flex_in_ts is not None and baseline_in_min is not None:
                if flex_in_ts // 60 > baseline_in_min:
                    anomalies.add(ANOMALY_LATE)
                    late_minutes = flex_in_ts // 60 - baseline_in_min
            if flex_out_ts is not None and baseline_out_min is not None:
                if flex_in_ts is not None and baseline_in_min is not None:
                    short_minutes = (
                        baseline_out_min
                        - baseline_in_min
                        - (flex_out_ts // 60 - flex_in_ts // 60)
                    )
                else:
                    # 缺上班卡时退化为按基准下班时间比较
                    short_minutes = baseline_out_min - flex_out_ts // 60
                if short_minutes > 0:
                    anomalies.add(ANOMALY_EARLY)
                    early_minutes = short_minutes
            if baseline_in_min is None and ANOMALY_LATE in raw_types:
                anomalies.add(ANOMALY_LATE)
                late_minutes = 0
            if baseline_out_min is None and ANOMALY_EARLY in raw_types:
                anomalies.add(ANOMALY_EARLY)
                early_minutes = 0
        else:
            if rule.rule_type == RULE_MONTHLY_BUFFER:
                if shift_in_ts is not None:
                    cutoff_min = shift_in_ts // 60
                if shift_out_ts is not None:
                    required_out_min = shift_out_ts // 60
            elif rule.rule_type == RULE_FIXED_TIME:
                start_min = rule.start_minute if rule.start_minute is not None else 0
                end_min = rule.end_minute if rule.end_minute is not None else 0
                # 固定班默认用部门规则时间；个人当天排班（飞书班次时间）不同时以排班为准，
                # 例如买手部固定 11:00-20:00，个别买手排班 10:00-19:00。
                cutoff_min = shift_in_ts // 60 if shift_in_ts is not None else base_min + start_min
                required_out_min = shift_out_ts // 60 if shift_out_ts is not None else base_min + end_min
            elif rule.rule_type == RULE_FLEX_TIME:
                start_min = rule.start_minute if rule.start_minute is not None else 0
                end_min = rule.end_minute if rule.end_minute is not None else 0
                shift_in_min = shift_in_ts // 60 if shift_in_ts is not None else None
                shift_out_min = shift_out_ts // 60 if shift_out_ts is not None else None
                if rule.late_grace_until_minute is not None:
                    grace_min = base_min + rule.late_grace_until_minute
                    cutoff_min = (
                        max(grace_min, shift_in_min) if shift_in_min is not None else grace_min
                    )
                else:
                    cutoff_min = base_min + start_min
                # 个人排班班次时长优先（如跨境部 15:30–23:30 的 8 小时班次），
                # 无排班时间时回退规则 required_minutes。
                required_minutes = int(rule.required_minutes or 0)
                if (
                    shift_in_min is not None
                    and shift_out_min is not None
                    and shift_out_min > shift_in_min
                ):
                    required_minutes = shift_out_min - shift_in_min
                fallback_out_min = (
                    shift_out_min if shift_out_min is not None else base_min + end_min
                )
                if check_in_ts is not None and required_minutes:
                    required_out_min = max(
                        fallback_out_min,
                        check_in_ts // 60 + required_minutes,
                    )
                else:
                    # 缺上班卡：按排班下班时间（无排班退回规则 end）判定，不再回退规则 end
                    required_out_min = fallback_out_min

            if check_in_ts is not None and cutoff_min is not None:
                if check_in_ts // 60 > cutoff_min:
                    anomalies.add(ANOMALY_LATE)
                    late_minutes = check_in_ts // 60 - cutoff_min
            if check_out_ts is not None and required_out_min is not None:
                if check_out_ts // 60 < required_out_min:
                    anomalies.add(ANOMALY_EARLY)
                    early_minutes = required_out_min - check_out_ts // 60

            # 无班次时间回退原始异常（monthly_buffer / flex / fixed 通用）
            if cutoff_min is None and ANOMALY_LATE in raw_types:
                anomalies.add(ANOMALY_LATE)
                late_minutes = 0
            if required_out_min is None and ANOMALY_EARLY in raw_types:
                anomalies.add(ANOMALY_EARLY)
                early_minutes = 0

    ordered_types = tuple(key for key in ANOMALY_ORDER if key in anomalies)
    if pending:
        status = STATUS_PENDING_OUT if in_present else STATUS_PENDING_IN
    elif ANOMALY_LATE in anomalies:
        status = STATUS_LATE
    elif ANOMALY_EARLY in anomalies:
        status = STATUS_EARLY
    elif ANOMALY_MISSING in anomalies:
        status = STATUS_MISSING
    else:
        status = STATUS_NORMAL

    return DayJudgment(
        work_date=day,
        status=status,
        anomaly_types=ordered_types,
        raw_anomaly_types=raw_types,
        late_minutes=late_minutes,
        early_minutes=early_minutes,
        work_hours=round(work_hours, 4),
        expected=True,
        actual=actual,
        missing_ends=tuple(missing_ends),
    )


def _recompute_status(j: DayJudgment, anomaly_types: tuple[str, ...]) -> str:
    if j.status in (STATUS_PENDING_IN, STATUS_PENDING_OUT):
        return j.status
    if ANOMALY_LATE in anomaly_types:
        return STATUS_LATE
    if ANOMALY_EARLY in anomaly_types:
        return STATUS_EARLY
    if ANOMALY_MISSING in anomaly_types:
        return STATUS_MISSING
    if j.status == STATUS_ABSENT:
        return STATUS_ABSENT
    return STATUS_NORMAL


def _apply_late_buffer(days: dict[date, DayJudgment], buffer: LateBuffer) -> None:
    count = 0
    minutes = 0
    triggered = False
    for day in sorted(days):
        judgment = days[day]
        if ANOMALY_LATE not in judgment.anomaly_types:
            continue
        count += 1
        minutes += judgment.late_minutes
        if triggered:
            continue
        if count > buffer.max_count or minutes >= buffer.max_minutes:
            triggered = True
            continue
        remaining = tuple(key for key in judgment.anomaly_types if key != ANOMALY_LATE)
        waived = judgment.late_minutes
        note = f"迟到 {waived} 分钟，缓冲期内不计" if waived else "迟到，缓冲期内不计"
        days[day] = replace(
            judgment,
            status=_recompute_status(judgment, remaining),
            anomaly_types=remaining,
            late_minutes=0,
            late_waived_minutes=waived,
            buffer_note=note,
        )


def _apply_early_buffer(days: dict[date, DayJudgment], buffer: EarlyBuffer) -> None:
    """月度早退累计：当月累计早退 < 阈值时整月不计早退；达到阈值则按实际分钟计入。"""
    early_days = [
        day for day in sorted(days) if ANOMALY_EARLY in days[day].anomaly_types
    ]
    if not early_days:
        return
    total = sum(days[day].early_minutes for day in early_days)
    if total >= buffer.threshold_minutes:
        return
    for day in early_days:
        judgment = days[day]
        remaining = tuple(key for key in judgment.anomaly_types if key != ANOMALY_EARLY)
        waived = judgment.early_minutes
        note = (
            f"早退 {waived} 分钟，当月累计 {total} 分钟不足 {buffer.threshold_minutes} 分钟不计"
            if waived
            else f"早退，当月累计不足 {buffer.threshold_minutes} 分钟不计"
        )
        if judgment.buffer_note:
            note = f"{note}；{judgment.buffer_note}"
        days[day] = replace(
            judgment,
            status=_recompute_status(judgment, remaining),
            anomaly_types=remaining,
            early_minutes=0,
            early_waived_minutes=waived,
            buffer_note=note,
        )


def judge_month(
    records_by_date: Mapping[date, Sequence[Any]],
    shift_days_by_date: Mapping[date, Any],
    leave_dates: Iterable[date],
    rule: EffectiveRule,
    *,
    today: date,
    dates: Iterable[date] | None = None,
) -> dict[date, DayJudgment]:
    """判定员工某自然月（或给定日期集合）的每日生效考勤。

    ``dates`` 缺省时取记录日期、排班日期与请假日期并集。
    """
    if rule.is_legacy:
        return {}
    leave_set = set(leave_dates or ())
    if dates is not None:
        target_dates = sorted(set(dates))
    else:
        target_dates = sorted(
            set(records_by_date.keys()) | set(shift_days_by_date.keys()) | leave_set
        )

    days: dict[date, DayJudgment] = {}
    for day in target_dates:
        day_records = list(records_by_date.get(day) or [])
        shift_day = shift_days_by_date.get(day)
        on_leave = day in leave_set
        # 请假优先于 NoNeedCheck 与免打卡；未排班/休息仍优先于请假（与原口径一致）
        days[day] = _judge_one(
            day,
            day_records,
            shift_day,
            on_leave,
            rule,
            today=today,
        )

    if rule.late_buffer is not None and rule.rule_type != RULE_EXEMPT:
        _apply_late_buffer(days, rule.late_buffer)
    if rule.early_buffer is not None and rule.rule_type != RULE_EXEMPT:
        _apply_early_buffer(days, rule.early_buffer)
    return days


def effective_types_from_days(
    days: Iterable[DayJudgment],
) -> dict[str, int]:
    """把多天判定汇总为 {异常类型: 异常天数}（每天每类型至多 1 次）。"""
    counts: dict[str, int] = {}
    for judgment in days:
        for key in judgment.anomaly_types:
            counts[key] = counts.get(key, 0) + 1
    return counts


def exempt_judgment_from_record(
    records: Sequence[Any], shift_day: Any, work_date: date, *, on_leave: bool = False
) -> DayJudgment:
    """供旧接口单行兼容：按当前记录构造免打卡判定（仅供测试/边角使用）。"""
    return _judge_one(
        work_date,
        records,
        shift_day,
        on_leave,
        EffectiveRule(rule_key="exempt", rule_type=RULE_EXEMPT),
        today=date.max,
    )
