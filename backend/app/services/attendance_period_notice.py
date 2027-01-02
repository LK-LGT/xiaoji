"""考勤周期提醒：周期口径与考勤判定（2026-12-14）。

只做「查 + 算」，不发消息、不写库：

- 周期边界：上周一~周日 / 当月 1–27 / 上月整月；
- 无排班部门：按部门名匹配**及其全部下级**，这些部门只判
  「正常 / 缺上班卡 / 缺下班卡 / 无打卡记录 / 休息（免打卡）」；
- 有排班部门：迟到/早退换算成分钟数，缺卡区分缺哪一端。

⚠️ 考勤只产出 reference_only 证据，这里算出来的任何数字都**不进算分**。
"""
from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.config import settings
from ..domain.attendance_period_models import (
    NOTICE_RECONCILE,
    AttendanceMonthDispute,
    AttendanceMonthReconcile,
    AttendancePeriodNoticeLog,
)
from ..domain.models import AttendanceRecord, Department, Employee
from ..domain.workday_models import (
    RULE_STATUS_ENABLED,
    RULE_TYPE_LEAVE,
    WorkdayRule,
)
from .access_control import _department_descendants
from .attendance_anomaly_notice import format_shift_time
from .attendance_template_export import (
    build_attendance_report_card,
    build_template_export,
)
from .feishu_card import (
    build_attendance_monthly_card,
    build_attendance_reconcile_card,
    build_attendance_weekly_card,
)

logger = logging.getLogger(__name__)

WEEKLY = "weekly"
MONTHLY = "monthly"
RECONCILE = "reconcile"

_WEEKDAY_LABELS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
_LACK = "Lack"
_NO_NEED_CHECK = "NoNeedCheck"


# ---------------------------------------------------------------------------
# 周期边界
# ---------------------------------------------------------------------------


def week_bounds(ref: date) -> tuple[date, date]:
    """``ref`` 所在周的**上一周**（周一 ~ 周日）。"""
    this_monday = ref - timedelta(days=ref.weekday())
    return this_monday - timedelta(days=7), this_monday - timedelta(days=1)


def month_bounds(ref: date, *, end_day: int | None = None) -> tuple[date, date]:
    """``ref`` 所在月的 1 号 ~ ``end_day``（默认配置的 27 号，短月收敛到月末）。"""
    limit = int(end_day if end_day is not None else settings.attendance_monthly_notice_end_day)
    start = ref.replace(day=1)
    return start, _clamp_day(start.year, start.month, limit)


def reconcile_bounds(ref: date) -> tuple[date, date]:
    """``ref`` 的**上一个月**整月。"""
    first_this_month = ref.replace(day=1)
    last_prev_month = first_this_month - timedelta(days=1)
    return last_prev_month.replace(day=1), last_prev_month


def _clamp_day(year: int, month: int, day: int) -> date:
    if month == 12:
        next_first = date(year + 1, 1, 1)
    else:
        next_first = date(year, month + 1, 1)
    last_day = (next_first - timedelta(days=1)).day
    return date(year, month, min(max(day, 1), last_day))


def period_key(notice_type: str, start: date) -> str:
    """``weekly`` → ``2026-W47``；``monthly``/``reconcile`` → ``2026-11``。"""
    if notice_type == WEEKLY:
        iso = start.isocalendar()
        return f"{iso.year:04d}-W{iso.week:02d}"
    return f"{start.year:04d}-{start.month:02d}"


# ---------------------------------------------------------------------------
# 无排班部门
# ---------------------------------------------------------------------------


def _configured_no_shift_names() -> set[str]:
    raw = str(getattr(settings, "attendance_no_shift_departments", "") or "")
    return {item.strip() for item in raw.split(",") if item.strip()}


def no_shift_department_ids(db: Session, *, exclude_configured: bool = True) -> set[str]:
    """无排班部门 ID 集合（含下级），已配置差异化规则的部门自动移出。

    ``exclude_configured=False`` 时返回旧口径名单（含已配置规则的部门），
    供无排班数据回退旧口径时使用。
    """
    names = _configured_no_shift_names()
    if not names:
        return set()
    rows = db.execute(select(Department.id, Department.name)).all()
    root_ids = [str(dept_id) for dept_id, name in rows if str(name).strip() in names]
    if not root_ids:
        logger.warning("考勤无排班部门配置未匹配到任何部门，本次按全部有排班处理")
        return set()
    expanded = set(_department_descendants(db, root_ids))
    if not exclude_configured:
        return expanded
    from .attendance_rule_config import load_rule_book

    book = load_rule_book(db)
    return {dept_id for dept_id in expanded if not book.is_configured_department(dept_id)}


def period_notice_department_ids(db: Session) -> set[str] | None:
    """周期提醒部门白名单（含全部下级部门）。

    未配置返回 ``None``（不限部门）；配置了但一个部门名都没匹配上返回空集合，
    调用方据此不发送，避免配置写错时静默变成全公司群发。
    """
    raw = str(getattr(settings, "attendance_period_notice_departments", "") or "")
    names = {item.strip() for item in raw.split(",") if item.strip()}
    if not names:
        return None
    rows = db.execute(select(Department.id, Department.name)).all()
    root_ids = [str(dept_id) for dept_id, name in rows if str(name).strip() in names]
    if not root_ids:
        logger.warning("考勤周期提醒部门白名单配置未匹配到任何部门，本次不发送")
        return set()
    return set(_department_descendants(db, root_ids))


def is_no_shift_employee(db: Session, department_id: str | None) -> bool:
    if not department_id:
        return False
    return str(department_id) in no_shift_department_ids(db)


# ---------------------------------------------------------------------------
# 判定结果
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DayStatus:
    work_date: date
    weekday_label: str
    abnormal: bool
    label: str
    #: late / early_leave / missing_punch / rest / normal / none
    kind: str
    #: 有排班部门的打卡时间 ``09:18 → 19:20``；无排班部门为空字符串
    times: str = ""


@dataclass(frozen=True)
class EmployeePeriod:
    employee: Employee
    start: date
    end: date
    no_shift: bool
    days: tuple[DayStatus, ...]

    @property
    def absent_days(self) -> tuple[DayStatus, ...]:
        return tuple(day for day in self.days if day.abnormal)

    @property
    def leave_days(self) -> tuple[DayStatus, ...]:
        """请假 / 免打卡记录（只用于核对展示，不计异常）。"""
        return tuple(day for day in self.days if day.kind in ("leave", "exempt"))

    @property
    def counts(self) -> dict[str, int]:
        counts: dict[str, int] = defaultdict(int)
        for day in self.days:
            # 缺卡在 DayStatus 里叫 missing_punch，合计/卡片/summary 统一用 missing。
            key = "missing" if day.kind == "missing_punch" else day.kind
            counts[key] += 1
        counts.setdefault("normal", 0)
        counts.setdefault("rest", 0)
        counts.setdefault("late", 0)
        counts.setdefault("early_leave", 0)
        counts.setdefault("missing", 0)
        counts.setdefault("absent", len(self.absent_days))
        counts.setdefault("leave", 0)
        counts.setdefault("exempt", 0)
        counts["total_days"] = len(self.days)
        return dict(counts)


# ---------------------------------------------------------------------------
# 单条记录的文案
# ---------------------------------------------------------------------------


def _minutes(a: int | None, b: int | None) -> int | None:
    if a is None or b is None:
        return None
    return max(0, int(b - a) // 60)


def _scheduled_labels(record: AttendanceRecord) -> tuple[str, ...]:
    """有排班部门：按飞书结果给出异常文案（不含请假/加班/外勤）。"""
    present = set(record.anomaly_types or [])
    labels: list[str] = []
    if "late" in present:
        late = _minutes(record.check_in_shift_time, record.check_in_time)
        labels.append(f"迟到 {late} 分钟" if late else "迟到")
    if "early_leave" in present:
        early = _minutes(record.check_out_time, record.check_out_shift_time)
        labels.append(f"早退 {early} 分钟" if early else "早退")
    if "missing_punch" in present:
        bad_in = record.check_in_result == _LACK
        bad_out = record.check_out_result == _LACK
        if bad_in and bad_out:
            labels.append("缺上下班卡")
        elif bad_in:
            labels.append("缺上班卡")
        elif bad_out:
            labels.append("缺下班卡")
        else:
            labels.append("缺卡")
    return tuple(labels)


def _is_rest(record: AttendanceRecord) -> bool:
    return (
        record.check_in_result == _NO_NEED_CHECK
        or record.check_out_result == _NO_NEED_CHECK
    )


def _has_leave_supplement(record: AttendanceRecord) -> bool:
    for attr in ("check_in_result_supplement", "check_out_result_supplement"):
        value = str(getattr(record, attr, None) or "").strip()
        if value == "Leave":
            return True
    return False


def _is_rest_only_records(records: list[AttendanceRecord]) -> bool:
    """当天记录是否只是「免打卡休息」：双端 NoNeedCheck、无打卡、无请假补卡标记。"""
    if not records:
        return False
    for record in records:
        if record.check_in_result != _NO_NEED_CHECK or record.check_out_result != _NO_NEED_CHECK:
            return False
        if record.check_in_time is not None or record.check_out_time is not None:
            return False
        if _has_leave_supplement(record):
            return False
    return True


def _no_shift_label(record: AttendanceRecord) -> str:
    """无排班部门：只看上下班卡在不在，不看时间早晚。"""
    if _is_rest(record):
        return "休息（免打卡）"
    has_in = record.check_in_time is not None
    has_out = record.check_out_time is not None
    if has_in and has_out:
        return "正常"
    if has_in:
        return "缺下班卡"
    if has_out:
        return "缺上班卡"
    return "无打卡记录"


_NO_SHIFT_KIND = {
    "正常": "normal",
    "休息（免打卡）": "rest",
    "缺上班卡": "missing",
    "缺下班卡": "missing",
    "无打卡记录": "missing",
}


def _times_label(records: list[AttendanceRecord]) -> str:
    """取当天第一个班段的实际打卡时间；缺一端就只写一端。"""
    if not records:
        return ""
    first = records[0]
    start = format_shift_time(first.check_in_time)
    end = format_shift_time(first.check_out_time)
    if start and end:
        return f"{start} → {end}"
    return start or end or ""


def _day_status(work_date: date, records: list[AttendanceRecord], *, no_shift: bool) -> DayStatus:
    weekday_label = _WEEKDAY_LABELS[work_date.weekday()]
    records = sorted(records, key=lambda item: (item.task_shift_type, item.shift_seq))

    if no_shift:
        labels = [_no_shift_label(record) for record in records]
        # 同一天多个班段：有一个正常就算正常；否则取最严重的缺卡文案。
        if "正常" in labels:
            label = "正常"
        elif "无打卡记录" in labels:
            label = "无打卡记录"
        elif "缺下班卡" in labels:
            label = "缺下班卡"
        elif "缺上班卡" in labels:
            label = "缺上班卡"
        else:
            label = "休息（免打卡）"
        kind = _NO_SHIFT_KIND[label]
        return DayStatus(
            work_date=work_date,
            weekday_label=weekday_label,
            abnormal=kind == "missing",
            label=label,
            kind=kind,
            times="",
        )

    abnormal_labels: list[str] = []
    kinds: list[str] = []
    rest = False
    times = _times_label(records)
    for record in records:
        if _is_rest(record):
            rest = True
        present = set(record.anomaly_types or [])
        labels = _scheduled_labels(record)
        abnormal_labels.extend(labels)
        for anomaly in ("late", "early_leave", "missing_punch"):
            if anomaly in present:
                kinds.append(anomaly)

    if abnormal_labels:
        # 一天有多种异常时，按「迟到 → 早退 → 缺卡」的固定顺序合并。
        order = {"late": 0, "early_leave": 1, "missing_punch": 2}
        primary = next(
            (kind for kind in sorted(set(kinds), key=lambda k: order[k])), None
        )
        return DayStatus(
            work_date=work_date,
            weekday_label=weekday_label,
            abnormal=True,
            label="、".join(abnormal_labels),
            kind=primary or "absent",
            times=times,
        )
    if rest:
        return DayStatus(
            work_date=work_date,
            weekday_label=weekday_label,
            abnormal=False,
            label="休息（免打卡）",
            kind="rest",
            times=times,
        )
    return DayStatus(
        work_date=work_date,
        weekday_label=weekday_label,
        abnormal=False,
        label="正常",
        kind="normal",
        times=times,
    )


# ---------------------------------------------------------------------------
# 组装
# ---------------------------------------------------------------------------


def _engine_day_status(
    work_date: date,
    day_judgment: Any,
    records: list[AttendanceRecord],
) -> DayStatus:
    """把规则引擎的日判定转成周期提醒用的 DayStatus。"""
    weekday_label = _WEEKDAY_LABELS[work_date.weekday()]
    times = _times_label(records)
    status = day_judgment.status
    abnormal = False
    if status == "正常":
        kind = "normal"
        label = f"正常（{day_judgment.buffer_note}）" if day_judgment.buffer_note else "正常"
    elif status == "迟到":
        kind = "late"
        abnormal = True
        label = f"迟到 {day_judgment.late_minutes} 分钟" if day_judgment.late_minutes else "迟到"
    elif status == "早退":
        kind = "early_leave"
        abnormal = True
        label = f"早退 {day_judgment.early_minutes} 分钟" if day_judgment.early_minutes else "早退"
    elif status == "缺卡":
        kind = "missing_punch"
        abnormal = True
        missing = list(getattr(day_judgment, "missing_ends", ()) or ())
        if missing:
            label = "、".join(missing)
        else:
            label = "缺卡"
    elif status == "旷工":
        kind = "absent"
        abnormal = True
        label = "旷工"
    elif status == "请假/免打卡":
        # 飞书把「排休日」也记成双端 NoNeedCheck + anomaly leave（无 Leave 补卡标记）。
        # 没有请假补卡标记的纯免打卡日按「休息」展示，避免把月休算成请假。
        if _is_rest_only_records(records):
            kind = "rest"
            label = "休息（免打卡）"
        else:
            kind = "leave"
            label = "请假/免打卡"
    elif status == "免打卡":
        kind = "exempt"
        label = "免打卡"
    elif status == "休息":
        kind = "rest"
        label = "休息（免打卡）"
    elif status == "休息日上班":
        kind = "normal"
        label = "休息日上班"
    elif status in ("待打卡", "待打上班卡"):
        kind = "none"
        label = "待打上班卡"
    elif status == "待打下班卡":
        kind = "none"
        label = "待打下班卡"
    else:
        kind = "none"
        label = status or "未排班"
    return DayStatus(
        work_date=work_date,
        weekday_label=weekday_label,
        abnormal=abnormal,
        label=label,
        kind=kind,
        times=times,
    )


def _configured_employee_days(
    db: Session,
    employee: Employee,
    start: date,
    end: date,
    grouped: dict[date, list[AttendanceRecord]],
) -> tuple[DayStatus, ...]:
    from . import attendance_judgment as engine
    from .attendance_rule_config import load_month_judgments, load_rule_book

    book = load_rule_book(db)
    months: list[tuple[int, int]] = []
    cursor = date(start.year, start.month, 1)
    while cursor <= end:
        months.append((cursor.year, cursor.month))
        cursor = date(cursor.year + (1 if cursor.month == 12 else 0), 1 if cursor.month == 12 else cursor.month + 1, 1)
    days: list[DayStatus] = []
    for year, month in months:
        month_days = engine.month_range(year, month)
        judgments = load_month_judgments(
            db, [employee], book, year, month, today=date.today()
        ).get(employee.id, {})
        for day in month_days:
            if day < start or day > end:
                continue
            day_judgment = judgments.get(day)
            if day_judgment is None:
                continue
            status = day_judgment.status
            if (
                not day_judgment.expected
                and not day_judgment.actual
                and day not in grouped
                and status != "请假/免打卡"
            ):
                continue
            days.append(_engine_day_status(day, day_judgment, grouped.get(day, [])))
    days.sort(key=lambda item: item.work_date)
    return tuple(days)


def _leave_descriptions(
    db: Session, employee_id: str, start: date, end: date
) -> dict[date, str]:
    """员工区间内生效的请假类型文案（WorkdayRule LEAVE 最新版本）。"""
    rows = list(
        db.execute(
            select(WorkdayRule).where(
                WorkdayRule.employee_id == employee_id,
                WorkdayRule.rule_type == RULE_TYPE_LEAVE,
                WorkdayRule.status == RULE_STATUS_ENABLED,
                WorkdayRule.rule_date >= start,
                WorkdayRule.rule_date <= end,
            )
        ).scalars()
    )
    latest: dict[date, WorkdayRule] = {}
    for row in rows:
        current = latest.get(row.rule_date)
        if current is None or (row.version_no or 0) >= (current.version_no or 0):
            latest[row.rule_date] = row
    result: dict[date, str] = {}
    for day, row in latest.items():
        desc = (row.description or "").strip()
        if desc:
            result[day] = desc
    return result


def _with_leave_labels(db: Session, period: EmployeePeriod) -> EmployeePeriod:
    descs = _leave_descriptions(
        db, period.employee.id, period.start, period.end
    )
    if not descs:
        return period
    days: list[DayStatus] = []
    for day in period.days:
        desc = descs.get(day.work_date)
        if desc and (day.kind in ("leave", "exempt") or "免打卡" in day.label):
            days.append(replace(day, kind="leave", label=desc))
        else:
            days.append(day)
    return replace(period, days=tuple(days))


def build_employee_period(
    db: Session,
    employee: Employee,
    start: date,
    end: date,
    *,
    no_shift: bool,
) -> EmployeePeriod:
    rows = list(
        db.execute(
            select(AttendanceRecord).where(
                AttendanceRecord.employee_id == employee.id,
                AttendanceRecord.work_date >= start,
                AttendanceRecord.work_date <= end,
            )
        ).scalars()
    )
    grouped: dict[date, list[AttendanceRecord]] = defaultdict(list)
    for record in rows:
        grouped[record.work_date].append(record)

    from .attendance_rule_config import (
        employees_missing_schedule,
        load_rule_book,
        resolve_employee_rule,
    )

    book = load_rule_book(db)
    rule = resolve_employee_rule(employee, employee.department_id, book)
    if not rule.is_legacy:
        months: list[tuple[int, int]] = []
        cursor = date(start.year, start.month, 1)
        while cursor <= end:
            months.append((cursor.year, cursor.month))
            if cursor.month == 12:
                cursor = date(cursor.year + 1, 1, 1)
            else:
                cursor = date(cursor.year, cursor.month + 1, 1)
        if not employees_missing_schedule(db, [employee.id], months):
            days = _configured_employee_days(db, employee, start, end, grouped)
            return _with_leave_labels(
                db,
                EmployeePeriod(
                    employee=employee,
                    start=start,
                    end=end,
                    no_shift=False,
                    days=days,
                ),
            )
        # 区间内有月份缺排班数据：回退旧口径（含旧的无排班部门名单）。
        no_shift = str(employee.department_id or "") in no_shift_department_ids(
            db, exclude_configured=False
        )

    days = tuple(
        _day_status(day, grouped[day], no_shift=no_shift) for day in sorted(grouped)
    )
    return _with_leave_labels(
        db,
        EmployeePeriod(
            employee=employee,
            start=start,
            end=end,
            no_shift=no_shift,
            days=days,
        ),
    )


def build_periods(
    db: Session,
    start: date,
    end: date,
    *,
    employee_ids: Iterable[str] | None = None,
) -> list[EmployeePeriod]:
    """周期内有考勤记录或配置了规则的在职员工（按员工 ID 排序）。"""

    from ..domain.shift_models import EmployeeShiftDay
    from .attendance_rule_config import load_rule_book

    record_ids = {
        str(value)
        for value in db.execute(
            select(AttendanceRecord.employee_id)
            .where(
                AttendanceRecord.work_date >= start,
                AttendanceRecord.work_date <= end,
            )
            .distinct()
        ).scalars()
    }
    configured_dept_ids: set[str] = set()
    book = load_rule_book(db)
    if book.all_bindings:
        configured_dept_ids = {
            dept_id
            for dept_id in (
                db.execute(select(Department.id)).scalars()
            )
            if book.is_configured_department(str(dept_id))
        }
    extra_ids: set[str] = set()
    if configured_dept_ids:
        extra_ids = {
            str(value)
            for value in db.execute(
                select(Employee.id)
                .join(EmployeeShiftDay, EmployeeShiftDay.employee_id == Employee.id)
                .where(
                    EmployeeShiftDay.work_date >= start,
                    EmployeeShiftDay.work_date <= end,
                    Employee.employment_status == "active",
                    Employee.department_id.in_(configured_dept_ids),
                )
                .distinct()
            ).scalars()
        }
    all_ids = record_ids | extra_ids
    wanted = {str(value) for value in employee_ids} if employee_ids is not None else None
    if wanted is not None:
        all_ids &= wanted
    if not all_ids:
        return []

    stmt = (
        select(Employee)
        .where(Employee.id.in_(all_ids), Employee.employment_status == "active")
        .order_by(Employee.id)
    )
    no_shift_ids = no_shift_department_ids(db)
    periods: list[EmployeePeriod] = []
    for employee in db.execute(stmt).scalars():
        periods.append(
            build_employee_period(
                db,
                employee,
                start,
                end,
                no_shift=str(employee.department_id or "") in no_shift_ids,
            )
        )
    return periods


# ---------------------------------------------------------------------------
# 发送编排（2026-12-14）
# ---------------------------------------------------------------------------


def _period_web_base_url() -> str:
    """卡片链接前缀；与每日异常提醒共用同一组配置，避免两份地址漂移。"""
    return (
        settings.attendance_anomaly_notice_web_base_url
        or settings.weekly_report_web_base_url
        or ""
    )


def _web_url(web_base_url: str, *, attendance_detail: bool = False) -> str:
    base = (web_base_url or "").strip().rstrip("/")
    if not base:
        return ""
    suffix = "/employee/dashboard?section=attendance" if attendance_detail else "/employee/dashboard"
    return f"{base}{suffix}"


def _period_label(start: date) -> str:
    return f"{start.month} 月"


def _build_period_card(
    notice_type: str,
    period: EmployeePeriod,
    *,
    period_key_value: str,
    web_base_url: str,
    db: Session | None = None,
    department_name: str = "",
) -> dict[str, Any]:
    url = _web_url(web_base_url)
    if notice_type == MONTHLY:
        if db is not None:
            # 月度卡做成「考勤记录」报告版式（与模板 xlsx 同一份取数）
            return build_attendance_report_card(
                db,
                period,
                employee_name=period.employee.name,
                department_name=department_name,
                position=period.employee.position or "",
                url=url,
            )
        return build_attendance_monthly_card(
            employee_name=period.employee.name,
            start=period.start,
            end=period.end,
            absent_days=period.absent_days,
            counts=period.counts,
            no_shift=period.no_shift,
            url=url,
        )
    if notice_type == RECONCILE:
        return build_attendance_reconcile_card(
            employee_name=period.employee.name,
            period_label=_period_label(period.start),
            absent_days=period.absent_days,
            counts=period.counts,
            no_shift=period.no_shift,
            employee_id=period.employee.id,
            period_key=period_key_value,
            url=url,
        )
    return build_attendance_weekly_card(
        employee_name=period.employee.name,
        start=period.start,
        end=period.end,
        absent_days=period.absent_days,
        counts=period.counts,
        no_shift=period.no_shift,
        url=(
            f"{_web_url(web_base_url, attendance_detail=True)}"
            f"&start={period.start.isoformat()}&end={period.end.isoformat()}"
            if _web_url(web_base_url, attendance_detail=True)
            else ""
        ),
        leave_days=period.leave_days,
        days=period.days,
    )


def _summary(period: EmployeePeriod) -> dict[str, Any]:
    counts = period.counts
    return {
        "absent_days": len(period.absent_days),
        "total_days": counts.get("total_days", 0),
        "late": counts.get("late", 0),
        "early_leave": counts.get("early_leave", 0),
        "missing": counts.get("missing", 0),
        "rest": counts.get("rest", 0),
        "leave": counts.get("leave", 0),
        "exempt": counts.get("exempt", 0),
        "no_shift": period.no_shift,
    }


def _notice_log(
    db: Session, notice_type: str, period_key_value: str, employee_id: str
) -> AttendancePeriodNoticeLog | None:
    return db.scalar(
        select(AttendancePeriodNoticeLog).where(
            AttendancePeriodNoticeLog.notice_type == notice_type,
            AttendancePeriodNoticeLog.period_key == period_key_value,
            AttendancePeriodNoticeLog.employee_id == employee_id,
        )
    )


def _ensure_reconcile_row(
    db: Session,
    employee_id: str,
    period_key_value: str,
    message_id: str,
    *,
    start: date,
    end: date,
) -> None:
    row = db.scalar(
        select(AttendanceMonthReconcile).where(
            AttendanceMonthReconcile.employee_id == employee_id,
            AttendanceMonthReconcile.period_key == period_key_value,
        )
    )
    if row is None:
        row = AttendanceMonthReconcile(
            employee_id=employee_id,
            period_key=period_key_value,
            period_start=start,
            period_end=end,
            status="pending",
        )
        db.add(row)
    if message_id:
        row.card_message_id = message_id


def _disputed_dates(
    db: Session, employee_id: str, start: date, end: date
) -> set[date]:
    """员工区间内已申诉/已处理的异常日期，不再重复提醒。"""
    rows = db.execute(
        select(AttendanceMonthDispute.work_date).where(
            AttendanceMonthDispute.employee_id == employee_id,
            AttendanceMonthDispute.work_date >= start,
            AttendanceMonthDispute.work_date <= end,
        )
    ).scalars()
    return {row for row in rows if row is not None}


def notify_period(
    db: Session,
    notice_type: str,
    period_key_value: str,
    start: date,
    end: date,
    *,
    now: datetime,
    client: Any,
    web_base_url: str = "",
) -> dict[str, Any]:
    """给周期内有考勤记录的在职员工发卡片；``(notice_type, period_key, employee)`` 唯一。

    ``client`` 为 ``None`` 时不发（只算候选），便于后台观察与测试。
    """
    result: dict[str, Any] = {
        "period_key": period_key_value,
        "notice_type": notice_type,
        "candidate_count": 0,
        "sent": 0,
        "failed": 0,
        "skipped": 0,
        "skipped_no_open_id": 0,
        "attachment_sent": 0,
        "attachment_failed": 0,
    }
    if not start or not end or start > end:
        return result
    web_base_url = web_base_url or _period_web_base_url()
    send_attachment = notice_type in (MONTHLY, RECONCILE) and callable(
        getattr(client, "upload_file", None)
    ) and callable(getattr(client, "send_file_message", None))
    department_names: dict[str, str] = {}
    if send_attachment or notice_type == MONTHLY:
        department_names = {
            str(row_id): str(name or "")
            for row_id, name in db.execute(
                select(Department.id, Department.name)
            ).all()
        }

    periods = build_periods(db, start, end)
    allowed_dept_ids = period_notice_department_ids(db)
    if allowed_dept_ids is not None:
        periods = [
            period
            for period in periods
            if period.employee.department_id
            and str(period.employee.department_id) in allowed_dept_ids
        ]
    result["candidate_count"] = len(periods)
    max_attempts = int(settings.attendance_period_notice_max_attempts)

    for period in periods:
        employee = period.employee
        if notice_type == WEEKLY:
            disputed = _disputed_dates(db, employee.id, start, end)
            if disputed:
                period = replace(
                    period,
                    days=tuple(
                        day
                        for day in period.days
                        if day.work_date not in disputed
                    ),
                )
        if not employee.feishu_open_id:
            result["skipped_no_open_id"] += 1
            continue
        log = _notice_log(db, notice_type, period_key_value, employee.id)
        if log is not None:
            if log.status == "sent":
                result["skipped"] += 1
                continue
            if log.status == "failed" and (log.attempts or 0) >= max_attempts:
                result["skipped"] += 1
                continue
        if log is None:
            log = AttendancePeriodNoticeLog(
                notice_type=notice_type,
                period_key=period_key_value,
                employee_id=employee.id,
                period_start=start,
                period_end=end,
                status="pending",
                attempts=0,
            )
            db.add(log)
            db.flush()

        card = _build_period_card(
            notice_type,
            period,
            period_key_value=period_key_value,
            web_base_url=web_base_url,
            db=db,
            department_name=department_names.get(
                str(employee.department_id or ""), ""
            ),
        )
        try:
            if client is None:
                raise RuntimeError("no client")
            sent = client.send_card_message(employee.feishu_open_id, card)
        except Exception as exc:  # noqa: BLE001 —— 单条失败不能拖垮整批
            log.status = "failed"
            log.attempts = (log.attempts or 0) + 1
            log.last_error = type(exc).__name__
            result["failed"] += 1
            logger.warning(
                "考勤周期提醒发送失败 notice_type=%s period_key=%s employee_id=%s attempt=%s error=%s",
                notice_type,
                period_key_value,
                employee.id,
                log.attempts,
                type(exc).__name__,
            )
            continue

        message_id = ""
        if isinstance(sent, dict):
            message_id = str(sent.get("message_id") or "")
        log.status = "sent"
        log.attempts = (log.attempts or 0) + 1
        log.sent_at = now
        log.last_error = None
        log.summary = _summary(period)
        result["sent"] += 1
        if notice_type == NOTICE_RECONCILE:
            _ensure_reconcile_row(
                db, employee.id, period_key_value, message_id, start=start, end=end
            )
        if send_attachment:
            # 卡片发成功后再补一条 xlsx 附件（交互卡片本身不能带附件）。
            # 附件失败只告警，不回滚已发送状态——卡片已在员工手里。
            try:
                export = build_template_export(
                    db,
                    period,
                    employee_name=employee.name,
                    department_name=department_names.get(
                        str(employee.department_id or ""), ""
                    ),
                    position=employee.position or "",
                )
                file_key = client.upload_file(
                    export.filename, export.content, file_type="xlsx"
                )
                client.send_file_message(
                    employee.feishu_open_id, file_key, title=export.filename
                )
                result["attachment_sent"] += 1
            except Exception as exc:  # noqa: BLE001 —— 附件失败不影响卡片状态
                result["attachment_failed"] += 1
                logger.warning(
                    "考勤周期提醒附件发送失败 notice_type=%s period_key=%s employee_id=%s error=%s",
                    notice_type,
                    period_key_value,
                    employee.id,
                    type(exc).__name__,
                )

    db.commit()
    return result
