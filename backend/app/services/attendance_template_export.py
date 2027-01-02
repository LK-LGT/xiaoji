"""月度考勤记录（模板版）：报告取数 + Excel 导出 + 飞书卡片（2027-01-02）。

李凯提供公司现行「考勤记录」模板（``exports/模板/考勤记录模板-31天.xlsx``），
要求月度考勤记录按这个样式推送。本模块把一份 ``EmployeePeriod`` 加上
数据库里的排班 / 工作日规则 / 打卡明细，统一采集为 ``TemplateReport``，
再由两个出口渲染：

- ``build_template_export``：与模板同结构的两个 sheet 的 xlsx
  （「考勤」+「飞书打卡明细」）；
- ``build_attendance_report_card``：飞书卡片版报告（考勤统计表 +
  汇总数字 + KPI 卡 + 每日考勤结果），供月度提醒卡片使用。

两个出口共用同一份 ``TemplateReport``，数字必然一致。

口径（对齐飞书原始导出口径）：
- 日符号：正常 / 迟到 / 早退 → √；请假 → 假；免打卡 → 休；缺卡 → 缺；
  旷工 → ×；休息 → 休；未排班 / 待打卡 → 空；
- 现月休 = 本月应休天数（单休按星期）：整月时取排班休息日里出现最多的星期几作为
  周休日（没有排班时默认周日），统计当月该星期几出现几次（4 次或 5 次）；
  非整月区间沿用排班休息日天数；
  没有排班数据时退化为「休息（免打卡）」打卡记录数；
- 节假日 = 区间内生效的全局 HOLIDAY 规则（有排班 / 已同步排班 / 个人请假的
  日期按排班事实优先，不再算节假日）；
- 应出勤 = 区间天数 − 现月休 − 节假日；实际出勤 = √ 天数；
- 实际休息 = 区间天数 − 实际出勤；本月余休 = 现月休 + 节假日 − 实际休息；
- 上月余未 / 本月调休属 HR 手工台账，本系统无来源，固定记 0；
  本月剩余调休 = 本月余休 + 上月余未 − 本月调休；
- 日时长取打卡记录里飞书班次时段（``check_in_shift_time`` ~
  ``check_out_shift_time``）的众数；取不到（不设置班次）时按 9 小时；
- 应出勤时长 = 应出勤天数 × 日时长；
- 实际出勤时长 = Σ 每日（下班卡 − 上班卡）；
- 缺勤时长 = Σ 应出勤工作日 max(0, 日时长 − 当日实际时长)，请假不计；
- 班内工作时长 = Σ 出勤日 min(当日实际时长, 日时长)；
- 休息或未排班天数 = 区间天数 − 应出勤天数 − 休息日出勤天数；
- 严重迟到按飞书结果码 ``SeriousLate`` 统计（本地库目前无该值 → 0）；
- 补卡次数 = ``check_in_type`` / ``check_out_type`` ∈ {2, 3} 的打卡端数。

⚠️ 只读：只读 ``EmployeePeriod`` 与考勤 / 排班 / 工作日规则表，不写任何业务表。
⚠️ 数值口径与卡片一致：直接复用 ``build_employee_period`` 的日判定结果。
"""

from __future__ import annotations

import calendar
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..domain.models import AttendanceRecord
from ..domain.shift_models import EmployeeShiftDay, ShiftSyncRun
from ..domain.workday_models import (
    RULE_STATUS_ENABLED,
    RULE_TYPE_BUSINESS_TRIP,
    RULE_TYPE_HOLIDAY,
    RULE_TYPE_LEAVE,
    RULE_TYPE_SPECIAL_SHIFT,
    RULE_TYPE_WEEKEND,
    RULE_TYPE_WORKDAY,
    WorkdayRule,
)
from . import feishu_card
from .attendance_anomaly_notice import format_shift_time

#: 文件名里不允许出现的字符（Windows / 飞书客户端都可能拒绝）
_UNSAFE_FILENAME_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')

#: 飞书「不设置班次」口径的默认日时长（小时）
DEFAULT_DAILY_HOURS = 9.0

#: 打卡结果码 → 每日考勤结果文案
_RESULT_LABELS: dict[str, str] = {
    "Normal": "正常",
    "Late": "迟到",
    "SeriousLate": "严重迟到",
    "Early": "早退",
    "Lack": "缺卡",
    "NoNeedCheck": "休息",
    "Todo": "待打卡",
}

#: 日判定 kind → 「考勤」sheet 的每日符号
_SYMBOLS: dict[str, str] = {
    "normal": "√",
    "late": "√",
    "early_leave": "√",
    "missing_punch": "缺",
    "missing": "缺",
    "absent": "×",
    "leave": "假",
    "exempt": "休",
    "rest": "休",
}

#: 中文星期（表头用「星期二」，与模板一致）
_WEEKDAY_CN = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")

#: 「考勤」sheet 表头（从 AH 列开始，对齐人事工资表的列序，见 docs/35）
_STAT_HEADERS: tuple[tuple[str, str, str], ...] = (
    ("AH", "员工状态", ""),
    ("AI", "本月", "天数"),
    ("AJ", "现月休", "现月休"),
    ("AK", "节假日", "节假日"),
    ("AL", "请假调整\n(手工)", "天数"),
    ("AM", "调休", "天数"),
    ("AN", "实际出勤", "天数"),
    ("AO", "应出勤", "天数"),
    ("AP", "实际算薪", "天数"),
    ("AQ", "本月实际\n余休/超休", "天数"),
    ("AR", "上月余未", "手写"),
    ("AS", "本月调休\n(手写)", "手写"),
    ("AT", "本月余休\n/超休", ""),
    ("AU", "备注", ""),
)

_EMPLOYMENT_STATUS_LABELS = {
    "active": "在职",
    "resigned": "离职",
    "left": "离职",
    "terminated": "离职",
}

#: 「飞书打卡明细」sheet 表头：(列, 第1行分组, 第2行子表头)
_DETAIL_HEADERS: tuple[tuple[str, str | None, str], ...] = (
    ("A", "姓名", "姓名"),
    ("B", "基本信息", "部门"),
    ("C", None, "职务"),
    ("D", None, "入职日期"),
    ("E", "考勤组信息", "班次"),
    ("F", None, "应出勤天数"),
    ("G", None, "应出勤时长(小时)"),
    ("H", "实际出勤天数", "实际出勤时长(小时)"),
    ("I", None, "工作日出勤天数"),
    ("J", "异常统计", "迟到次数"),
    ("K", None, "迟到时长(小时)"),
    ("L", None, "严重迟到次数"),
    ("M", None, "严重迟到时长(小时)"),
    ("N", None, "早退次数"),
    ("O", None, "早退时长(小时)"),
    ("P", None, "缺勤时长(小时)"),
    ("Q", None, "上班缺卡次数"),
    ("R", None, "下班缺卡次数"),
    ("S", "出勤统计", "休息日出勤天数"),
    ("T", None, "休息或未排班天数"),
    ("U", None, "班内工作时长(小时)"),
    ("V", None, "补卡次数"),
)

_DETAIL_MERGES = ("A1:A2", "B1:D1", "E1:G1", "H1:I1", "J1:R1", "S1:V1")

_DETAIL_HOUR_COLUMNS = ("G", "H", "K", "M", "O", "P", "U")
_DETAIL_COUNT_COLUMNS = ("F", "I", "J", "L", "N", "Q", "R", "S", "T", "V")


@dataclass(frozen=True)
class TemplateExport:
    """一份模板版考勤记录导出结果。"""

    filename: str
    content: bytes
    file_type: str = "xlsx"

    def as_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "size": len(self.content),
            "fileType": self.file_type,
        }


@dataclass(frozen=True)
class TemplateReport:
    """模板版考勤报告的全部事实（xlsx 与卡片共用）。"""

    employee_name: str
    department_name: str
    position: str
    employment_status_label: str
    joined_at: date | None
    shift_label: str
    start: date
    end: date
    year: int
    month: int
    month_days: int
    month_dates: tuple[date, ...]
    covered_dates: tuple[date, ...]
    symbols: dict[date, str]
    daily_texts: dict[date, str]
    # 「考勤」sheet 汇总列
    expected_count: int
    attended_count: int
    scheduled_rest_count: int
    actual_rest: int
    leave_count: int
    holiday_count: int
    remaining_rest: int
    carry_over: int
    adjusted: int
    remaining_adjusted: int
    remark: str
    #: 排班表与飞书实际不一致的日期：(日期, 原因文案)
    schedule_mismatches: tuple[tuple[date, str], ...]
    # 「飞书打卡明细」sheet 统计列
    daily_hours: float
    expected_hours: float
    actual_hours: float
    weekday_attended: int
    late_count: int
    late_hours: float
    serious_late_count: int
    serious_late_hours: float
    early_count: int
    early_hours: float
    absence_hours: float
    missing_in: int
    missing_out: int
    rest_attended: int
    rest_or_unscheduled: int
    in_shift_hours: float
    makeup_count: int
    # 上月审核通过结转的余休（小时口径）及本月请假抵扣
    carry_hours: float = 0.0
    carry_deducted_hours: float = 0.0
    carry_remaining_hours: float = 0.0


def template_export_filename(employee_name: str, year: int, month: int) -> str:
    """``李凯_2026年12月_考勤记录.xlsx``（去掉文件名非法字符）。"""
    name = _UNSAFE_FILENAME_RE.sub("", employee_name or "").strip() or "员工"
    return f"{name}_{year}年{month}月_考勤记录.xlsx"


# ---------------------------------------------------------------------------
# 事实采集
# ---------------------------------------------------------------------------


def _weekly_rest_weekday(rest_dates: set[date]) -> int:
    """单休的固定周休日：排班休息日里出现次数最多的星期几（周一=0..周日=6）。"""
    counts = Counter(day.weekday() for day in rest_dates)
    if not counts:
        return 6
    top = max(counts.values())
    candidates = [weekday for weekday, count in counts.items() if count == top]
    # 平票（排班调休打乱）时优先按周日
    return 6 if 6 in candidates else min(candidates)


def _has_punch(record: AttendanceRecord) -> bool:
    return record.check_in_time is not None or record.check_out_time is not None


def _hours_between(start_epoch: int | None, end_epoch: int | None) -> float:
    if start_epoch is None or end_epoch is None:
        return 0.0
    delta = (int(end_epoch) - int(start_epoch)) / 3600.0
    return delta if delta > 0 else 0.0


def _shift_profile(
    records: list[AttendanceRecord], *, default_hours: float = DEFAULT_DAILY_HOURS
) -> tuple[float, str]:
    """返回 (日时长小时数, ``09:00-19:00`` 班次时段文案)。

    取打卡记录里飞书班次时段的众数；取不到时回退默认 9 小时、空文案。
    """
    spans: list[float] = []
    windows: list[tuple[str, str]] = []
    for record in records:
        if record.check_in_shift_time is None or record.check_out_shift_time is None:
            continue
        span = (
            int(record.check_out_shift_time) - int(record.check_in_shift_time)
        ) / 3600.0
        if span <= 0:
            continue
        spans.append(round(span, 4))
        start_text = format_shift_time(record.check_in_shift_time) or ""
        end_text = format_shift_time(record.check_out_shift_time) or ""
        windows.append((start_text, end_text))
    if not spans:
        return default_hours, ""
    hours = Counter(spans).most_common(1)[0][0]
    if hours >= 23.0:
        # 飞书「不设置班次」导出里常出现 00:00~23:59 的开放窗口，没有固定班次
        return min(hours, default_hours), ""
    # 班次时段每天都不同（如 10:26→10:25→10:24）说明不是固定班次
    if len(set(windows)) > 1:
        return float(hours), ""
    window = windows[0]
    label = f"{window[0]}-{window[1]}" if window[0] and window[1] else ""
    return float(hours), label


def _period_months(start: date, end: date) -> list[str]:
    months: list[str] = []
    cursor = date(start.year, start.month, 1)
    while cursor <= end:
        months.append(cursor.strftime("%Y-%m"))
        cursor = date(
            cursor.year + (1 if cursor.month == 12 else 0),
            1 if cursor.month == 12 else cursor.month + 1,
            1,
        )
    return months


def _holiday_dates(
    db: Session,
    employee_id: str | None,
    start: date,
    end: date,
    schedule: dict[date, EmployeeShiftDay],
) -> set[date]:
    """区间内对该员工生效的节假日日期。

    与 ``workday_rule.resolve_rule`` 同优先级：个人请假/出差 > 飞书排班 >
    已同步月份的未排班 > 全局 SPECIAL_SHIFT > HOLIDAY > WEEKEND > WORKDAY。
    只有最终落到全局 HOLIDAY 的日期才算节假日。
    """
    owner = str(employee_id or "")
    rules = list(
        db.execute(
            select(WorkdayRule).where(
                WorkdayRule.rule_date >= start,
                WorkdayRule.rule_date <= end,
                WorkdayRule.status == RULE_STATUS_ENABLED,
            )
        ).scalars()
    )
    latest: dict[tuple[date, str, str], WorkdayRule] = {}
    for rule in rules:
        rule_owner = rule.employee_id or ""
        if rule_owner not in ("", owner):
            continue
        key = (rule.rule_date, rule.rule_type, rule_owner)
        current = latest.get(key)
        if current is None or (rule.version_no or 0) > (current.version_no or 0):
            latest[key] = rule

    months = _period_months(start, end)
    synced = {
        period
        for period in db.execute(
            select(ShiftSyncRun.period).where(
                ShiftSyncRun.period.in_(months),
                ShiftSyncRun.status == "SUCCESS",
            )
        ).scalars()
    }

    global_priority = (
        RULE_TYPE_SPECIAL_SHIFT,
        RULE_TYPE_HOLIDAY,
        RULE_TYPE_WEEKEND,
        RULE_TYPE_WORKDAY,
    )
    holidays: set[date] = set()
    cursor = start
    while cursor <= end:
        personal_leave = latest.get((cursor, RULE_TYPE_LEAVE, owner)) or latest.get(
            (cursor, RULE_TYPE_BUSINESS_TRIP, owner)
        )
        if personal_leave is not None or cursor in schedule:
            pass
        elif cursor.strftime("%Y-%m") in synced:
            pass
        else:
            for rule_type in global_priority:
                rule = latest.get((cursor, rule_type, ""))
                if rule is not None:
                    if rule_type == RULE_TYPE_HOLIDAY:
                        holidays.add(cursor)
                    break
        cursor += timedelta(days=1)
    return holidays


# ---------------------------------------------------------------------------
# 单日文案
# ---------------------------------------------------------------------------


def _result_label(result: str | None, has_time: bool) -> str:
    if result in _RESULT_LABELS:
        return _RESULT_LABELS[result]
    if result:
        return str(result)
    return "正常" if has_time else "缺卡"


def _daily_text(
    work_date: date,
    *,
    day: Any,
    records: list[AttendanceRecord],
    rest_dates: set[date],
    holidays: set[date],
    expected_dates: set[date],
) -> str:
    """「飞书打卡明细」每日考勤结果，如 ``正常(10:26),正常(19:34)``。"""
    if day is not None and day.kind == "leave":
        label = day.label if day.label and day.label != "请假/免打卡" else "请假"
        return f"{label}(-)"
    if records:
        tokens: list[str] = []
        for record in records:
            if (
                record.check_in_result == "NoNeedCheck"
                and record.check_out_result == "NoNeedCheck"
                and not _has_punch(record)
            ):
                tokens.append("休息(-,-)")
                continue
            in_text = format_shift_time(record.check_in_time) or "-"
            out_text = format_shift_time(record.check_out_time) or "-"
            in_label = _result_label(record.check_in_result, record.check_in_time is not None)
            out_label = _result_label(record.check_out_result, record.check_out_time is not None)
            tokens.append(f"{in_label}({in_text}),{out_label}({out_text})")
        return ";".join(tokens)
    if day is not None and day.kind == "rest":
        return "休息(-,-)"
    if work_date in rest_dates or work_date in holidays:
        return "休息(-,-)"
    if day is not None and day.kind == "absent":
        return "缺勤(-,-)"
    if day is not None and day.kind == "none":
        return f"{day.label or '未排班'}(-,-)"
    if work_date in expected_dates:
        return "缺勤(-,-)"
    return "未排班(-,-)"


def _symbol_for(
    work_date: date,
    *,
    day: Any,
    rest_dates: set[date],
    holidays: set[date],
    expected_dates: set[date],
) -> str:
    if day is not None:
        symbol = _SYMBOLS.get(day.kind)
        if symbol is not None:
            return symbol
        if work_date in rest_dates or work_date in holidays:
            return "休"
        return ""
    if work_date in rest_dates or work_date in holidays:
        return "休"
    if work_date in expected_dates:
        return "×"
    return ""


def _employment_status_label(employee: Any) -> str:
    raw = str(getattr(employee, "employment_status", "") or "active").strip().lower()
    return _EMPLOYMENT_STATUS_LABELS.get(raw, raw or "在职")


def _remark(start: date, end: date, month_days: int) -> str:
    if start.day == 1 and end.day == month_days:
        phase = " 全月"
    elif start.day == 1 and end.day == 15:
        phase = " 上半月"
    elif start.day == 16 and end.day == month_days:
        phase = " 下半月"
    else:
        phase = ""
    if (start.year, start.month) == (end.year, end.month):
        span = f"{start.isoformat()}~{end.strftime('%m-%d')}"
    else:
        span = f"{start.isoformat()}~{end.isoformat()}"
    return f"{span}{phase}；数据来源：飞书考勤同步"


# ---------------------------------------------------------------------------
# 主入口：事实采集
# ---------------------------------------------------------------------------


def collect_template_report(
    db: Session,
    period: Any,
    *,
    employee_name: str,
    department_name: str = "",
    position: str = "",
) -> TemplateReport:
    """把 ``EmployeePeriod`` + 排班 / 规则 / 打卡明细采集为 ``TemplateReport``。"""
    start = period.start
    end = period.end
    employee = period.employee
    year, month = start.year, start.month
    month_days = calendar.monthrange(year, month)[1]
    month_first = date(year, month, 1)
    month_dates = tuple(
        month_first + timedelta(days=offset) for offset in range(month_days)
    )
    covered = [day for day in month_dates if start <= day <= end]
    covered_set = set(covered)

    records = list(
        db.execute(
            select(AttendanceRecord)
            .where(
                AttendanceRecord.employee_id == employee.id,
                AttendanceRecord.work_date >= start,
                AttendanceRecord.work_date <= end,
            )
            .order_by(
                AttendanceRecord.work_date,
                AttendanceRecord.shift_seq,
                AttendanceRecord.id,
            )
        ).scalars()
    )
    records_by_day: dict[date, list[AttendanceRecord]] = defaultdict(list)
    for record in records:
        records_by_day[record.work_date].append(record)

    schedule: dict[date, EmployeeShiftDay] = {
        row.work_date: row
        for row in db.execute(
            select(EmployeeShiftDay).where(
                EmployeeShiftDay.employee_id == employee.id,
                EmployeeShiftDay.work_date >= start,
                EmployeeShiftDay.work_date <= end,
            )
        ).scalars()
    }
    day_map = {day.work_date: day for day in period.days or ()}
    holidays = _holiday_dates(db, employee.id, start, end, schedule) & covered_set

    if schedule:
        rest_dates = {
            day
            for day, row in schedule.items()
            if not row.is_workday and day not in holidays and day in covered_set
        }
    else:
        rest_dates = {
            day
            for day, status in day_map.items()
            if status.kind == "rest" and day in covered_set
        } - holidays
    unscheduled_dates = {
        day
        for day in covered
        if day_map.get(day) is not None
        and day_map[day].kind == "none"
        and day not in records_by_day
    }
    expected_dates = covered_set - rest_dates - holidays - unscheduled_dates
    leave_dates = {day for day, status in day_map.items() if status.kind == "leave"}

    attended_dates: set[date] = set()
    for day in covered:
        status = day_map.get(day)
        if status is not None and status.kind in ("normal", "late", "early_leave"):
            attended_dates.add(day)
        elif (
            any(_has_punch(record) for record in records_by_day.get(day, []))
            and (status is None or status.kind not in ("rest", "leave", "exempt"))
        ):
            attended_dates.add(day)

    from .attendance_settings import (
        count_full_month_rest_days,
        load_settings,
        resolve_rest_rule,
    )

    config = load_settings(db)
    rest_rule = resolve_rest_rule(
        db, employee.id, employee.department_id, getattr(employee, "position", None)
    )
    daily_hours, shift_window = _shift_profile(
        records, default_hours=config.default_daily_hours
    )

    def day_actual_hours(day: date) -> float:
        return sum(
            _hours_between(record.check_in_time, record.check_out_time)
            for record in records_by_day.get(day, [])
        )

    expected_attended = attended_dates & expected_dates
    rest_attended = attended_dates - expected_dates
    total_actual_hours = sum(day_actual_hours(day) for day in attended_dates)
    deficit_dates = expected_dates - leave_dates
    absence_hours = sum(
        max(0.0, daily_hours - day_actual_hours(day)) for day in deficit_dates
    )
    in_shift_hours = sum(
        min(day_actual_hours(day), daily_hours) for day in attended_dates
    )

    late_records = [
        record
        for record in records
        if "late" in (record.anomaly_types or [])
        or record.check_in_result in ("Late", "SeriousLate")
    ]
    serious_late = [
        record for record in late_records if record.check_in_result == "SeriousLate"
    ]
    normal_late = [
        record for record in late_records if record.check_in_result != "SeriousLate"
    ]

    def _late_hours(items: list[AttendanceRecord]) -> float:
        return sum(
            max(
                0.0,
                (int(record.check_in_time) - int(record.check_in_shift_time)) / 3600.0,
            )
            for record in items
            if record.check_in_time is not None
            and record.check_in_shift_time is not None
        )

    early_records = [
        record
        for record in records
        if "early_leave" in (record.anomaly_types or [])
        or record.check_out_result == "Early"
    ]
    early_hours = sum(
        max(
            0.0,
            (int(record.check_out_shift_time) - int(record.check_out_time)) / 3600.0,
        )
        for record in early_records
        if record.check_out_time is not None
        and record.check_out_shift_time is not None
    )
    missing_in = sum(1 for record in records if record.check_in_result == "Lack")
    missing_out = sum(1 for record in records if record.check_out_result == "Lack")
    makeup_count = sum(
        (1 if record.check_in_type in (2, 3) else 0)
        + (1 if record.check_out_type in (2, 3) else 0)
        for record in records
    )

    covered_days = len(covered)
    attended_count = len(attended_dates)
    holiday_count = len(holidays)
    # 「现月休」= 本月应休几天（单休按星期来）：整月统计当月周休日出现次数；
    # 排班表里调休/缺排班导致的休息班次数不等于应休，不能直接拿来填。
    is_full_month = (
        start.day == 1
        and end.day == month_days
        and start.year == year and end.year == year
        and end.month == month
        and len(month_dates) == month_days
        and covered_days == month_days
    )
    if is_full_month:
        # 现月休计算方式由人事部管理员在工作台「考勤设置」配置；员工/部门可单独覆盖（大小周等）：
        # weekly=按周休日（单休）/ alternating=大小周 / schedule=按排班表 / fixed=固定天数
        scheduled_rest_count = count_full_month_rest_days(
            rest_rule,
            covered,
            holidays,
            schedule_rest_days=len(rest_dates),
            total_days=covered_days,
        )
        # 应出勤 = 本月天数 − 现月休 − 节假日（人事工资表口径）
        expected_count = covered_days - scheduled_rest_count - holiday_count
    else:
        scheduled_rest_count = len(rest_dates)
        expected_count = len(expected_dates)
    # 实际休息 = 未出勤天数 − 请假（请假单列，不再冲减余休）
    leave_count = len(leave_dates)
    actual_rest = covered_days - attended_count - leave_count
    remaining_rest = scheduled_rest_count + holiday_count - actual_rest
    carry_over = 0
    adjusted = 0
    remaining_adjusted = remaining_rest + carry_over - adjusted

    # 排班表 vs 飞书实际：排班休却出勤 / 排班上却休息
    schedule_mismatches: list[tuple[date, str]] = []
    if schedule:
        for day in covered:
            row = schedule.get(day)
            if row is None or day in holidays:
                continue
            status = day_map.get(day)
            if not row.is_workday:
                if day in attended_dates:
                    schedule_mismatches.append((day, "排班休·实际出勤"))
            elif status is not None and status.kind == "rest":
                schedule_mismatches.append((day, "排班上·实际休息"))
    remark = _remark(start, end, month_days)
    if schedule_mismatches:
        shown = schedule_mismatches[:6]
        detail = "、".join(
            f"{day.month:02d}-{day.day:02d}（{reason}）" for day, reason in shown
        )
        if len(schedule_mismatches) > len(shown):
            detail += f" 等 {len(schedule_mismatches)} 天"
        remark = f"{remark}；排班与飞书不一致：{detail}"

    symbols: dict[date, str] = {}
    daily_texts: dict[date, str] = {}
    for day in covered:
        symbols[day] = _symbol_for(
            day,
            day=day_map.get(day),
            rest_dates=rest_dates,
            holidays=holidays,
            expected_dates=expected_dates,
        )
        daily_texts[day] = _daily_text(
            day,
            day=day_map.get(day),
            records=records_by_day.get(day, []),
            rest_dates=rest_dates,
            holidays=holidays,
            expected_dates=expected_dates,
        )

    # 上月审核通过结转的余休（小时）：次月请假按小时自动抵扣
    carry_hours = 0.0
    carry_deducted_hours = 0.0
    carry_remaining_hours = 0.0
    employee_id = getattr(getattr(period, "employee", None), "id", None)
    if employee_id:
        from .attendance_rest_balance import balance_summary_for_report

        carry = balance_summary_for_report(
            db,
            employee_id=str(employee_id),
            period_key=f"{year}-{month:02d}",
            leave_days=leave_count,
        )
        if carry is not None:
            carry_hours = carry["carry_hours"]
            carry_deducted_hours = carry["deducted_hours"]
            carry_remaining_hours = carry["remaining_hours"]
            remark = (
                f"{remark}；上月结转余休 {carry_hours:g} 小时"
                f"（{carry['carry_days']:g} 天×{carry['daily_hours']:g} 小时），"
                f"本月请假抵扣 {carry_deducted_hours:g} 小时，"
                f"余休结余 {carry_remaining_hours:g} 小时"
            )

    shift_label = (
        "不设置班次，随时打卡"
        if getattr(period, "no_shift", False) or not shift_window
        else shift_window
    )

    return TemplateReport(
        employee_name=employee_name,
        department_name=department_name or "",
        position=position or "",
        employment_status_label=_employment_status_label(employee),
        joined_at=getattr(employee, "joined_at", None),
        shift_label=shift_label,
        start=start,
        end=end,
        year=year,
        month=month,
        month_days=month_days,
        month_dates=month_dates,
        covered_dates=tuple(covered),
        symbols=symbols,
        daily_texts=daily_texts,
        expected_count=expected_count,
        attended_count=attended_count,
        scheduled_rest_count=scheduled_rest_count,
        actual_rest=actual_rest,
        leave_count=leave_count,
        holiday_count=holiday_count,
        remaining_rest=remaining_rest,
        carry_over=carry_over,
        adjusted=adjusted,
        remaining_adjusted=remaining_adjusted,
        remark=remark,
        schedule_mismatches=tuple(schedule_mismatches),
        daily_hours=float(daily_hours),
        expected_hours=round(expected_count * daily_hours, 1),
        actual_hours=round(total_actual_hours, 1),
        weekday_attended=len(expected_attended),
        late_count=len(normal_late),
        late_hours=round(_late_hours(normal_late), 1),
        serious_late_count=len(serious_late),
        serious_late_hours=round(_late_hours(serious_late), 1),
        early_count=len(early_records),
        early_hours=round(early_hours, 1),
        absence_hours=round(absence_hours, 1),
        missing_in=missing_in,
        missing_out=missing_out,
        rest_attended=len(rest_attended),
        rest_or_unscheduled=covered_days - expected_count - len(rest_attended),
        in_shift_hours=round(in_shift_hours, 1),
        makeup_count=makeup_count,
        carry_hours=carry_hours,
        carry_deducted_hours=carry_deducted_hours,
        carry_remaining_hours=carry_remaining_hours,
    )


# ---------------------------------------------------------------------------
# 出口 1：Excel
# ---------------------------------------------------------------------------


def build_template_export(
    db: Session,
    period: Any,
    *,
    employee_name: str,
    department_name: str = "",
    position: str = "",
) -> TemplateExport:
    """把 ``EmployeePeriod`` + 排班 / 规则 / 打卡明细渲染成模板版考勤记录。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    report = collect_template_report(
        db,
        period,
        employee_name=employee_name,
        department_name=department_name,
        position=position,
    )
    month_dates = report.month_dates
    covered_set = set(report.covered_dates)
    month_days = report.month_days

    # ------------------------------------------------------------------ 样式
    thin = Side(style="thin", color="FFBFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    center_plain = Alignment(horizontal="center", vertical="center")
    left = Alignment(horizontal="left", vertical="center")
    rest_fill = PatternFill("solid", fgColor="FFFDDBDA")
    header_dark_fill = PatternFill("solid", fgColor="FF646A73")

    workbook = Workbook()

    # ------------------------------------------------------------ sheet 考勤
    sheet = workbook.active
    sheet.title = "考勤"
    header_font = Font(name="仿宋", size=10, bold=True)

    sheet["B1"] = "姓名"
    for index, day in enumerate(month_dates):
        column = sheet.cell(row=1, column=3 + index)
        column.value = f"{day.day}\n号"
    for col, top, bottom in _STAT_HEADERS:
        sheet[f"{col}1"] = top
        sheet[f"{col}2"] = bottom or None

    sheet["A2"] = "部门"
    sheet["B2"] = "姓名"
    for index, day in enumerate(month_dates):
        cell = sheet.cell(row=2, column=3 + index)
        cell.value = _WEEKDAY_CN[day.weekday()]

    for row in (1, 2):
        for col_index in range(1, 48):
            cell = sheet.cell(row=row, column=col_index)
            cell.font = header_font
            cell.alignment = center
            cell.border = border

    sheet["A3"] = report.department_name
    sheet["B3"] = report.employee_name
    for index, day in enumerate(month_dates):
        cell = sheet.cell(row=3, column=3 + index)
        if day not in covered_set:
            cell.value = None
            continue
        symbol = report.symbols.get(day, "")
        cell.value = symbol or None
        cell.font = Font(name="Arial", size=10)
        cell.alignment = center_plain
        cell.border = border
        if symbol == "休":
            cell.fill = rest_fill

    # 应出勤按人事口径 = 本月天数 − 现月休 − 节假日（仅当与系统按排班算出的应出勤一致时写公式，
    # 出现未排班日等差异时直接写系统值，避免公式口径打架）
    covered_days = len(report.covered_dates)
    expected_from_hr_rule = covered_days - report.scheduled_rest_count - report.holiday_count
    expected_cell: Any = (
        "=AI3-AJ3-AK3" if expected_from_hr_rule == report.expected_count else report.expected_count
    )
    stat_values = (
        ("AH", report.employment_status_label, "@"),
        ("AI", covered_days, "0"),
        ("AJ", report.scheduled_rest_count, "0"),
        ("AK", report.holiday_count, "0"),
        ("AL", report.leave_count, "0"),
        ("AM", 0, "0"),
        ("AN", report.attended_count, "0"),
        ("AO", expected_cell, "0"),
        # 实际算薪 = 实际出勤 + 请假调整(带薪调休/年假) + 调休
        ("AP", "=AN3+AL3+AM3", "0"),
        # 本月实际余休/超休 = 现月休 + 节假日 − 实际休息，实际休息 = 本月天数 − 实际出勤 − 请假调整
        ("AQ", "=AJ3+AK3-(AI3-AN3-AL3)", "0"),
        ("AR", report.carry_over, "0"),
        ("AS", report.adjusted, "0"),
        ("AT", "=AQ3+AR3-AS3", "0"),
        ("AU", report.remark, "@"),
    )
    for col, value, number_format in stat_values:
        cell = sheet[f"{col}3"]
        cell.value = value
        cell.alignment = center_plain if col not in ("AH", "AU") else left
        cell.border = border
        if col == "AU":
            cell.font = Font(name="宋体", size=9)
        elif col == "AH":
            cell.font = Font(name="仿宋", size=10)
        else:
            cell.font = Font(name="Calibri", size=12)
            cell.number_format = number_format
    for col in ("A", "B"):
        sheet[f"{col}3"].font = Font(name="仿宋", size=10)
        sheet[f"{col}3"].alignment = center_plain
        sheet[f"{col}3"].border = border

    sheet.column_dimensions["A"].width = 9.5
    sheet.column_dimensions["B"].width = 10.2
    for column_index in range(3, 34):
        sheet.column_dimensions[get_column_letter(column_index)].width = 3.4
    for column_index in range(34, 47):
        sheet.column_dimensions[get_column_letter(column_index)].width = 13
    sheet.column_dimensions["AU"].width = 32
    sheet.row_dimensions[1].height = 51.95
    sheet.row_dimensions[2].height = 42
    sheet.row_dimensions[3].height = 24.95
    sheet.freeze_panes = "C3"

    # ------------------------------------------------------- sheet 飞书打卡明细
    detail = workbook.create_sheet("飞书打卡明细")
    header_dark_font = Font(name="Calibri", size=12, bold=True, color="FFFFFFFF")
    sub_header_font = Font(name="Calibri", size=10, color="FF333333")
    data_font = Font(name="Calibri", size=11)

    for column, group_text, sub_text in _DETAIL_HEADERS:
        if group_text is not None:
            cell = detail[f"{column}1"]
            cell.value = group_text
            cell.font = header_dark_font
            cell.fill = header_dark_fill
            cell.alignment = Alignment(horizontal="left", vertical="center")
            cell.border = border
        cell = detail[f"{column}2"]
        cell.value = sub_text
        cell.font = sub_header_font
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        cell.border = border
    detail["A2"].font = sub_header_font

    day_header_start = 23  # W 列
    for index, day in enumerate(month_dates):
        cell = detail.cell(row=2, column=day_header_start + index)
        cell.value = f"{day.isoformat()} {_WEEKDAY_CN[day.weekday()]}"
        cell.font = sub_header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border
    group_cell = detail.cell(row=1, column=day_header_start, value="每日考勤结果")
    group_cell.font = header_dark_font
    group_cell.fill = header_dark_fill
    group_cell.alignment = Alignment(horizontal="left", vertical="center")
    for index in range(1, month_days):
        cell = detail.cell(row=1, column=day_header_start + index)
        cell.fill = header_dark_fill
        cell.border = border
    last_day_column = get_column_letter(day_header_start + month_days - 1)
    for merge_range in _DETAIL_MERGES:
        detail.merge_cells(merge_range)
    detail.merge_cells(f"W1:{last_day_column}1")

    row_values: dict[str, Any] = {
        "A": report.employee_name,
        "B": report.department_name,
        "C": report.position,
        "D": report.joined_at.isoformat() if report.joined_at else "",
        "E": report.shift_label,
        "F": report.expected_count,
        "G": report.expected_hours,
        "H": report.actual_hours,
        "I": report.weekday_attended,
        "J": report.late_count,
        "K": report.late_hours,
        "L": report.serious_late_count,
        "M": report.serious_late_hours,
        "N": report.early_count,
        "O": report.early_hours,
        "P": report.absence_hours,
        "Q": report.missing_in,
        "R": report.missing_out,
        "S": report.rest_attended,
        "T": report.rest_or_unscheduled,
        "U": report.in_shift_hours,
        "V": report.makeup_count,
    }
    for column, value in row_values.items():
        cell = detail[f"{column}3"]
        cell.value = value
        cell.font = data_font
        cell.alignment = center_plain
        cell.border = border
        if column in _DETAIL_HOUR_COLUMNS:
            cell.number_format = "0.0"
        elif column in _DETAIL_COUNT_COLUMNS:
            cell.number_format = "0"

    for index, day in enumerate(month_dates):
        cell = detail.cell(row=3, column=day_header_start + index)
        cell.font = data_font
        cell.alignment = center_plain
        cell.border = border
        if day not in covered_set:
            cell.value = None
            continue
        text = report.daily_texts.get(day, "")
        cell.value = text
        if "休息" in text:
            cell.fill = rest_fill

    detail.column_dimensions["A"].width = 13.1
    detail.column_dimensions["B"].width = 20
    for column_index in range(3, 23):
        detail.column_dimensions[get_column_letter(column_index)].width = 13
    for column_index in range(day_header_start, day_header_start + month_days):
        detail.column_dimensions[get_column_letter(column_index)].width = 13.0
    detail.row_dimensions[1].height = 15.75
    detail.freeze_panes = "C3"

    buffer = io.BytesIO()
    workbook.save(buffer)
    return TemplateExport(
        filename=template_export_filename(
            report.employee_name, report.year, report.month
        ),
        content=buffer.getvalue(),
    )


# ---------------------------------------------------------------------------
# 出口 2：飞书卡片
# ---------------------------------------------------------------------------


def _card_daily_text(text: str) -> str:
    """把 xlsx 的每日文案转成卡片版式：``正常(10:26) / 正常(19:34)``、``休息``。"""
    segments: list[str] = []
    for token in (text or "").split(";"):
        whole = token.strip()
        if whole.endswith("(-,-)"):
            # ``休息(-,-)`` / ``未排班(-,-)``：整段只有一个状态，卡片只显示状态名
            segments.append(whole[: -len("(-,-)")].strip())
            continue
        parts: list[str] = []
        for part in token.split(","):
            stripped = part.strip()
            if stripped.endswith("(-)"):
                parts.append(stripped[: -len("(-)")])
            elif stripped:
                parts.append(stripped)
        if parts:
            segments.append(" / ".join(parts))
    return "；".join(segments)


def _card_period_text(report: TemplateReport) -> str:
    """``2026年12月1日 — 12月15日（上半月）``。"""
    start, end = report.start, report.end
    if (start.year, start.month) == (end.year, end.month):
        span = f"{start.year}年{start.month}月{start.day}日 — {end.month}月{end.day}日"
    else:
        span = (
            f"{start.year}年{start.month}月{start.day}日 — "
            f"{end.year}年{end.month}月{end.day}日"
        )
    if start.day == 1 and end.day == report.month_days:
        phase = "（全月）"
    elif start.day == 1 and end.day == 15:
        phase = "（上半月）"
    elif start.day == 16 and end.day == report.month_days:
        phase = "（下半月）"
    else:
        phase = ""
    return f"{span}{phase}"


def build_attendance_report_card(
    db: Session,
    period: Any,
    *,
    employee_name: str,
    department_name: str = "",
    position: str = "",
    url: str = "",
) -> dict[str, Any]:
    """月度考勤记录卡片（与模板 xlsx 同一份取数）。"""
    report = collect_template_report(
        db,
        period,
        employee_name=employee_name,
        department_name=department_name,
        position=position,
    )
    daily_rows = [
        (
            day.isoformat(),
            _WEEKDAY_CN[day.weekday()],
            _card_daily_text(report.daily_texts.get(day, "")),
        )
        for day in report.covered_dates
    ]
    return feishu_card.build_attendance_report_card(
        employee_name=report.employee_name,
        department_name=report.department_name,
        position=report.position,
        joined_at=report.joined_at.isoformat() if report.joined_at else "",
        shift_label=report.shift_label,
        start=report.start,
        end=report.end,
        year=report.year,
        month=report.month,
        covered_dates=list(report.covered_dates),
        symbols=dict(report.symbols),
        stats={
            "expected": report.expected_count,
            "attended": report.attended_count,
            "scheduled_rest": report.scheduled_rest_count,
            "actual_rest": report.actual_rest,
            "holiday": report.holiday_count,
            "remaining_rest": report.remaining_rest,
            "carry_over": report.carry_over,
            "adjusted": report.adjusted,
            "remaining_adjusted": report.remaining_adjusted,
            "missing": int(period.counts.get("missing", 0)),
            "makeup": report.makeup_count,
            "leave": int(period.counts.get("leave", 0)),
            "absent": int(period.counts.get("absent", 0)),
            "late": int(period.counts.get("late", 0)),
            "early": int(period.counts.get("early_leave", 0)),
            "rest": int(period.counts.get("rest", 0)),
        },
        remark=report.remark,
        kpis=[
            ("应出勤天数", f"{report.expected_count} 天"),
            ("应出勤时长", f"{report.expected_hours:.1f} h"),
            ("实际出勤时长", f"{report.actual_hours:.1f} h"),
            ("工作日出勤", f"{report.weekday_attended} 天"),
            ("班内工作时长", f"{report.in_shift_hours:.1f} h"),
            ("休息或未排班", f"{report.rest_or_unscheduled} 天"),
        ],
        daily_rows=daily_rows,
        period_text=_card_period_text(report),
        absent_days=period.absent_days,
        counts=period.counts,
        no_shift=bool(getattr(period, "no_shift", False)),
        url=url,
    )


__all__ = [
    "DEFAULT_DAILY_HOURS",
    "TemplateExport",
    "TemplateReport",
    "build_attendance_report_card",
    "build_template_export",
    "collect_template_report",
    "template_export_filename",
]
