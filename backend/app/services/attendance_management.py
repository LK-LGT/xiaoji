"""【考勤管理】独立板块数据面板聚合（需求 2026-12-17，2026-12-18 按排班重做）。

数据来源：``employee_shift_day``（飞书排班日历同步）与 ``attendance_record``
（每日考勤同步）。

状态判定按优先级互斥命中（详见 ``classify_attendance_status``）：
未排班 → 休息 → 请假/免打卡 → 待打上班卡/待打下班卡 → 正常 → 迟到 → 早退 → 缺卡 → 旷工。

- 未排班：当天无排班记录，不判异常、不计应出勤；
- 休息：排班明确休息（``is_workday=False`` 或 ``shift_id == "0"``）；
- 请假/免打卡：有正式班次但飞书结果 ``NoNeedCheck``，不计应出勤、不判旷工；
- 当日休假：休息日 + 事假 + 年假（按员工互斥归类）：
  - 休息日：排班为休息；
  - 事假 / 年假：当天最新生效的个人 LEAVE 规则描述包含对应关键词；
- 应出勤：有正式班次且非请假免打卡的在职员工（未排班/休息不计）；
- 实际出勤：应出勤员工中当天有任意实际打卡时间；
- 待打上班卡/待打下班卡：当天（未结束）未打上班卡 / 已打上班卡待打下班卡；历史日期缺一次为缺卡、0 次为旷工；
- 迟到 / 早退：上下班时间与班次时间比较，迟到优先于早退与缺卡；
- 工时：``check_out_time - check_in_time``（秒 / 3600，负值或缺失按 0）。

考勤数据只作参考，不参与算分。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..domain.models import (
    AttendanceRecord,
    Department,
    Employee,
    EmployeeDepartment,
)
from ..domain.shift_models import EmployeeShiftDay
from ..domain.workday_models import (
    RULE_STATUS_ENABLED,
    RULE_TYPE_LEAVE,
    WorkdayRule,
)
from . import attendance_judgment as attendance_engine
from .attendance_anomaly_notice import format_shift_time
from .attendance_rule_config import (
    employees_with_schedule_in_range,
    load_month_judgments,
    load_rule_book,
    resolve_employee_rule,
)

UNASSIGNED_DEPARTMENT_NAME = "未分配部门"

_STATUS_ANOMALY_LABELS: tuple[tuple[str, str], ...] = (
    ("late", "迟到"),
    ("early_leave", "早退"),
    ("missing_punch", "缺卡"),
)

_ANOMALY_KEYS = ("late", "early_leave", "missing_punch")


def is_rest_record(record: AttendanceRecord) -> bool:
    """是否休息日记录（沿用现有 `NoNeedCheck` 口径）。"""
    return (
        record.check_in_result == "NoNeedCheck"
        or record.check_out_result == "NoNeedCheck"
    )


def is_pending_record(record: AttendanceRecord) -> bool:
    """是否飞书当日未结算记录（无打卡且结果含 Todo）。

    飞书对当天记录尚未结算时返回 Todo：休息员工当天也可能是 Todo/Todo 或
    Lack/Todo（次日结算后才变 NoNeedCheck），不能据此判旷工；已打卡的记录
    （如 Normal/Todo 下班待打卡）仍按正常出勤统计。
    """
    if record.check_in_time is not None or record.check_out_time is not None:
        return False
    return "Todo" in (record.check_in_result, record.check_out_result)


def has_punch(record: AttendanceRecord) -> bool:
    """当天是否有实际打卡时间。"""
    return record.check_in_time is not None or record.check_out_time is not None


def record_work_hours(record: AttendanceRecord) -> float:
    """单条记录工时（小时），缺失或倒挂按 0。"""
    if record.check_in_time is None or record.check_out_time is None:
        return 0.0
    seconds = record.check_out_time - record.check_in_time
    if seconds <= 0:
        return 0.0
    return seconds / 3600


def record_shift_time(record: AttendanceRecord) -> str | None:
    """班次时间段文案（如 ``09:00-18:00``）；无排班或起止任一时段缺失返回 None。"""
    start = format_shift_time(record.check_in_shift_time)
    end = format_shift_time(record.check_out_shift_time)
    if start and end:
        return f"{start}-{end}"
    return None


STATUS_UNSCHEDULED = "未排班"
STATUS_REST = "休息"
STATUS_REST_WORK = "休息日上班"
STATUS_PENDING = "待打卡"
STATUS_PENDING_IN = "待打上班卡"
STATUS_PENDING_OUT = "待打下班卡"
PENDING_STATUSES = (STATUS_PENDING, STATUS_PENDING_IN, STATUS_PENDING_OUT)
STATUS_NORMAL = "正常"
STATUS_LATE = "迟到"
STATUS_EARLY = "早退"
STATUS_MISSING = "缺卡"
STATUS_ABSENT = "旷工"
STATUS_LEAVE = "请假/免打卡"
STATUS_EXEMPT = "免打卡"

LEAVE_TYPE_REST = "休息日"
LEAVE_TYPE_PERSONAL = "事假"
LEAVE_TYPE_ANNUAL = "年假"
LEAVE_TIME_FULL_DAY = "全天"

SCHEDULE_UNASSIGNED = "unassigned"
SCHEDULE_REST = "rest"
SCHEDULE_WORK = "work"


def schedule_state(shift_day: EmployeeShiftDay | None) -> str:
    """排班状态：未排班（无排班记录）/ 休息 / 正式班次。"""
    if shift_day is None:
        return SCHEDULE_UNASSIGNED
    if not shift_day.is_workday or (shift_day.shift_id or "") in ("", "0"):
        return SCHEDULE_REST
    return SCHEDULE_WORK


def classify_leave_description(description: str | None) -> str | None:
    """把个人请假规则描述归类为「年假」或「事假」，其他描述不计入。"""
    text = (description or "").strip()
    if LEAVE_TYPE_ANNUAL in text:
        return LEAVE_TYPE_ANNUAL
    if LEAVE_TYPE_PERSONAL in text:
        return LEAVE_TYPE_PERSONAL
    return None


def _effective_leave_types(
    db: Session, target_date: date, employee_ids: set[str]
) -> dict[str, str]:
    """员工在 target_date 生效的「年假 / 事假」类型（每人取最新启用版本）。"""
    if not employee_ids:
        return {}
    rules = list(
        db.execute(
            select(WorkdayRule)
            .where(
                WorkdayRule.rule_date == target_date,
                WorkdayRule.rule_type == RULE_TYPE_LEAVE,
                WorkdayRule.status == RULE_STATUS_ENABLED,
                WorkdayRule.employee_id.in_(employee_ids),
            )
            .order_by(WorkdayRule.employee_id, WorkdayRule.version_no.desc())
        ).scalars()
    )
    latest: dict[str, WorkdayRule] = {}
    for rule in rules:
        if rule.employee_id and rule.employee_id not in latest:
            latest[rule.employee_id] = rule
    result: dict[str, str] = {}
    for employee_id, rule in latest.items():
        leave_type = classify_leave_description(rule.description)
        if leave_type is not None:
            result[employee_id] = leave_type
    return result


def _first_check_in(records: list[AttendanceRecord]) -> int | None:
    return next(
        (row.check_in_time for row in records if row.check_in_time is not None),
        None,
    )


def _last_check_out(records: list[AttendanceRecord]) -> int | None:
    return next(
        (
            row.check_out_time
            for row in reversed(records)
            if row.check_out_time is not None
        ),
        None,
    )


def _all_no_need_check(records: list[AttendanceRecord], attr: str) -> bool:
    """所有记录在该打卡端均为飞书「无需打卡」。"""
    return bool(records) and all(
        (getattr(row, attr, "") or "").strip() == "NoNeedCheck"
        for row in records
    )


def _legacy_fallback_status(records: list[AttendanceRecord]) -> tuple[str, str]:
    """无排班数据时回退旧口径（按打卡记录反推应出勤与状态）。

    返回 ``(schedule_state, status)``；有有效工作记录即视为应出勤，
    异常按 旷工 → 迟到 → 早退 → 缺卡 → 正常 优先级归一。
    """
    work_records = [
        row
        for row in records
        if not is_rest_record(row) and not is_pending_record(row)
    ]
    if not work_records:
        if records and any(is_rest_record(row) for row in records):
            return SCHEDULE_REST, STATUS_REST
        if records:
            if _first_check_in(records) is None:
                return SCHEDULE_UNASSIGNED, STATUS_PENDING_IN
            if _all_no_need_check(records, "check_out_result"):
                return SCHEDULE_WORK, STATUS_NORMAL
            return SCHEDULE_UNASSIGNED, STATUS_PENDING_OUT
        return SCHEDULE_UNASSIGNED, STATUS_UNSCHEDULED
    if not any(has_punch(row) for row in work_records):
        return SCHEDULE_WORK, STATUS_ABSENT
    anomalies = {
        key for row in work_records for key in (row.anomaly_types or [])
    }
    if "late" in anomalies:
        return SCHEDULE_WORK, STATUS_LATE
    if "early_leave" in anomalies:
        return SCHEDULE_WORK, STATUS_EARLY
    if "missing_punch" in anomalies:
        return SCHEDULE_WORK, STATUS_MISSING
    return SCHEDULE_WORK, STATUS_NORMAL


def classify_attendance_status(
    shift_day: EmployeeShiftDay | None,
    records: list[AttendanceRecord],
    *,
    target_date: date,
    today: date,
    approved_leave: bool = False,
) -> str:
    """按优先级判定员工当日考勤状态（互斥，命中第一条即返回）。

    优先级：未排班 → 休息 → 请假/免打卡 → 待打上班卡/待打下班卡 → 正常 → 迟到 → 早退
    → 缺卡 → 旷工。待打卡文案按打卡阶段拆分，仅对当天未完整打卡生效；历史日期缺一次打卡为
    缺卡，迟到/早退优先于缺卡判定。
    """
    state = schedule_state(shift_day)
    if state == SCHEDULE_UNASSIGNED:
        return STATUS_UNSCHEDULED
    if state == SCHEDULE_REST:
        # 排休但实际有打卡：作为休息日上班展示，不隐藏该员工考勤
        if any(has_punch(row) for row in records):
            return STATUS_REST_WORK
        return STATUS_REST
    if approved_leave or any(is_rest_record(row) for row in records):
        return STATUS_LEAVE

    check_in = _first_check_in(records)
    check_out = _last_check_out(records)
    shift_in = next(
        (row.check_in_shift_time for row in records if row.check_in_shift_time is not None),
        None,
    )
    shift_out = next(
        (row.check_out_shift_time for row in records if row.check_out_shift_time is not None),
        None,
    )

    in_waived = _all_no_need_check(records, "check_in_result")
    out_waived = _all_no_need_check(records, "check_out_result")
    has_in = check_in is not None or in_waived
    has_out = check_out is not None or out_waived

    day_ended = target_date < today
    if not day_ended and (not has_in or not has_out):
        return STATUS_PENDING_IN if not has_in else STATUS_PENDING_OUT

    anomalies = {key for row in records for key in (row.anomaly_types or [])}
    # 班次时间粒度到分钟，打卡时间带秒，按分钟比较避免 10:26:15 被误判晚于 10:26:00
    late = (
        check_in is not None
        and shift_in is not None
        and check_in // 60 > shift_in // 60
    )
    early = (
        check_out is not None
        and shift_out is not None
        and check_out // 60 < shift_out // 60
    )
    if shift_in is None and "late" in anomalies:
        late = True
    if shift_out is None and "early_leave" in anomalies:
        early = True

    if late:
        return STATUS_LATE
    if early:
        return STATUS_EARLY
    if not has_in and not has_out:
        return STATUS_ABSENT
    if not has_in or not has_out:
        return STATUS_MISSING
    return STATUS_NORMAL


def record_status(record: AttendanceRecord) -> str:
    """单条记录的状态标签（旧口径，保留供兼容调用）。"""
    if is_rest_record(record):
        return "休息"
    if is_pending_record(record):
        return STATUS_PENDING_OUT if record.check_in_time is not None else STATUS_PENDING_IN
    if not has_punch(record):
        return "旷工"
    anomalies = set(record.anomaly_types or [])
    labels = [label for key, label in _STATUS_ANOMALY_LABELS if key in anomalies]
    return "、".join(labels) if labels else "正常"


def _minutes_between(start: int | None, end: int | None) -> int | None:
    if start is None or end is None:
        return None
    return max(0, int(end - start) // 60)


def record_anomaly_detail(record: AttendanceRecord) -> list[str]:
    """单条记录的异常说明（与 attendance_period_notice._scheduled_labels 同口径）。"""
    present = set(record.anomaly_types or [])
    labels: list[str] = []
    if "late" in present:
        late = _minutes_between(record.check_in_shift_time, record.check_in_time)
        labels.append(f"迟到 {late} 分钟" if late else "迟到")
    if "early_leave" in present:
        early = _minutes_between(record.check_out_time, record.check_out_shift_time)
        labels.append(f"早退 {early} 分钟" if early else "早退")
    if "missing_punch" in present:
        bad_in = record.check_in_result == "Lack"
        bad_out = record.check_out_result == "Lack"
        if bad_in and bad_out:
            labels.append("缺上下班卡")
        elif bad_in:
            labels.append("缺上班卡")
        elif bad_out:
            labels.append("缺下班卡")
        else:
            labels.append("缺卡")
    return labels


def _drilldown_row(
    employee: Employee,
    dept_id: str | None,
    dept_name_fn,
    work_records: list[AttendanceRecord],
    status: str,
    effective_types: list[str] | None = None,
    engine_day: attendance_engine.DayJudgment | None = None,
) -> dict[str, Any]:
    shifts = list(
        dict.fromkeys(
            value
            for value in (record_shift_time(row) for row in work_records)
            if value
        )
    )
    check_in_time = _first_check_in(work_records)
    check_out_time = _last_check_out(work_records)
    labels: list[str] = []
    if effective_types is not None:
        if status in {
            *PENDING_STATUSES,
            STATUS_ABSENT,
            STATUS_NORMAL,
            STATUS_EXEMPT,
            STATUS_LEAVE,
            STATUS_REST,
            STATUS_REST_WORK,
            STATUS_UNSCHEDULED,
        }:
            labels = [status]
        else:
            label_map = {
                "late": "迟到",
                "early_leave": "早退",
                "missing_punch": "缺卡",
                "outside": "外勤",
            }
            labels = [label_map.get(t, t) for t in effective_types]
        # 缓冲期备注（如「早退 X 分钟，当月累计不足 30 分钟不计」）只作为
        # abnormal_employees[].buffer_note 返回，不混入异常说明/推送文案，
        # 避免把已豁免的早退当成异常展示。
        if not labels:
            labels = [status]
    elif status in (STATUS_PENDING_IN, STATUS_PENDING_OUT):
        labels = [status]
    elif status == STATUS_ABSENT:
        # 应出勤但上下班均无打卡：明细状态与卡片口径统一为「旷工」
        labels = ["旷工"]
    elif status == STATUS_NORMAL:
        labels = ["正常"]
    else:
        for row in work_records:
            for label in record_anomaly_detail(row):
                if label not in labels:
                    labels.append(label)
        if not labels:
            labels = [status]
    return {
        "employee_id": employee.id,
        "employee_name": employee.name,
        "department_id": dept_id,
        "department_name": dept_name_fn(dept_id),
        "position": employee.position or "",
        "shift_time": "、".join(shifts) if shifts else None,
        "check_in_time": check_in_time,
        "check_out_time": check_out_time,
        "anomaly_detail": "、".join(labels),
    }


def _employee_department_map(db: Session) -> dict[str, str]:
    """员工 → 部门 ID（优先主岗部门，其次任一兼岗部门）。"""
    primary: dict[str, str] = {}
    fallback: dict[str, str] = {}
    rows = db.execute(
        select(
            EmployeeDepartment.employee_id,
            EmployeeDepartment.department_id,
            EmployeeDepartment.is_primary,
        )
    ).all()
    for employee_id, department_id, is_primary in rows:
        if not department_id:
            continue
        if is_primary:
            primary[employee_id] = department_id
        else:
            fallback.setdefault(employee_id, department_id)
    return {**fallback, **primary}


def _resolve_employee_department(
    employee: Employee, extra_map: dict[str, str]
) -> str | None:
    return employee.department_id or extra_map.get(employee.id)


def build_management_dashboard(
    db: Session,
    target_date: date,
    *,
    department_id: str | None = None,
) -> dict[str, Any]:
    """聚合某一天的考勤管理看板数据。"""
    departments = list(
        db.execute(
            select(Department).where(Department.active.is_(True)).order_by(Department.id)
        ).scalars()
    )
    extra_dept_map = _employee_department_map(db)
    all_departments = {
        row.id: row.name
        for row in db.execute(select(Department)).scalars()
    }

    employees = list(
        db.execute(
            select(Employee).where(Employee.employment_status == "active")
        ).scalars()
    )

    employee_department: dict[str, str | None] = {}
    scoped_employees: list[Employee] = []
    for employee in employees:
        # 花名册提前录入 / 入职办理预约了未来入职日期的人，入职当天前不计入应出勤名单
        if employee.joined_at is not None and employee.joined_at > target_date:
            continue
        dept_id = _resolve_employee_department(employee, extra_dept_map)
        if department_id is not None and dept_id != department_id:
            continue
        employee_department[employee.id] = dept_id
        scoped_employees.append(employee)

    employee_by_id = {employee.id: employee for employee in scoped_employees}
    employee_ids = set(employee_by_id)
    today = date.today()

    # ── 多部门差异化规则：配置了规则的员工按规则引擎现算 ──
    rule_book = load_rule_book(db)
    rule_by_employee = {}
    configured_employees: list[Employee] = []
    for employee in scoped_employees:
        rule = resolve_employee_rule(
            employee, employee_department.get(employee.id), rule_book
        )
        if not rule.is_legacy:
            rule_by_employee[employee.id] = rule
            configured_employees.append(employee)
    month_judgments = (
        load_month_judgments(
            db,
            configured_employees,
            rule_book,
            target_date.year,
            target_date.month,
            today=today,
            department_by_employee=employee_department,
        )
        if configured_employees
        else {}
    )
    records_by_employee: dict[str, list[AttendanceRecord]] = defaultdict(list)
    shift_by_employee: dict[str, EmployeeShiftDay] = {}
    configured_employee_ids = {emp.id for emp in configured_employees}
    fallback_employee_ids: set[str] = set()
    leave_type_by_employee = _effective_leave_types(db, target_date, employee_ids)
    if employee_ids:
        rows = list(
            db.execute(
                select(AttendanceRecord)
                .where(
                    AttendanceRecord.work_date == target_date,
                    AttendanceRecord.employee_id.in_(employee_ids),
                )
                .order_by(AttendanceRecord.employee_id, AttendanceRecord.shift_seq)
            ).scalars()
        )
        for row in rows:
            records_by_employee[row.employee_id].append(row)
        shift_rows = list(
            db.execute(
                select(EmployeeShiftDay)
                .where(
                    EmployeeShiftDay.work_date == target_date,
                    EmployeeShiftDay.employee_id.in_(employee_ids),
                )
                .order_by(EmployeeShiftDay.id)
            ).scalars()
        )
        for shift_row in shift_rows:
            shift_by_employee.setdefault(shift_row.employee_id, shift_row)
        month_start, month_end = attendance_engine.month_bounds_of(target_date)
        schedule_ready_ids = employees_with_schedule_in_range(
            db, employee_ids, month_start, month_end
        )
        # 仅配置了规则的员工在缺排班数据时回退旧口径；legacy 员工维持原「未排班」语义。
        fallback_employee_ids = configured_employee_ids - schedule_ready_ids

    expected_ids: set[str] = set()
    actual_ids: set[str] = set()
    absent_ids: set[str] = set()
    late_ids: set[str] = set()
    early_ids: set[str] = set()
    missing_ids: set[str] = set()
    hours_by_employee: dict[str, float] = defaultdict(float)
    work_records_by_employee: dict[str, list[AttendanceRecord]] = {}
    schedule_state_by_employee: dict[str, str] = {}
    status_by_employee: dict[str, str] = {}
    rest_ids: set[str] = set()
    rest_work_ids: set[str] = set()
    personal_leave_ids: set[str] = set()
    annual_leave_ids: set[str] = set()
    effective_anomalies_by_employee: dict[str, list[str]] = {}
    raw_anomalies_by_employee: dict[str, list[str]] = {}
    engine_day_by_employee: dict[str, attendance_engine.DayJudgment] = {
        emp.id: day for emp, day in (
            (emp, month_judgments.get(emp.id, {}).get(target_date))
            for emp in configured_employees
        ) if day is not None
    }

    for employee_id in employee_ids:
        records = records_by_employee.get(employee_id, [])
        shift_day = shift_by_employee.get(employee_id)
        approved_leave = leave_type_by_employee.get(employee_id)
        engine_day = engine_day_by_employee.get(employee_id)
        if engine_day is not None:
            if engine_day.status in (
                attendance_engine.STATUS_REST,
                attendance_engine.STATUS_REST_WORK,
            ):
                state = SCHEDULE_REST
            elif engine_day.status == attendance_engine.STATUS_UNSCHEDULED:
                state = SCHEDULE_UNASSIGNED
            else:
                state = SCHEDULE_WORK
            status = engine_day.status
            effective_anomalies_by_employee[employee_id] = list(
                engine_day.anomaly_types
            )
            raw_anomalies_by_employee[employee_id] = list(
                engine_day.raw_anomaly_types
            )
        elif employee_id in fallback_employee_ids:
            # 当月无排班数据（如生产未开启排班同步）：回退旧口径，避免全员「未排班」。
            state, status = _legacy_fallback_status(records)
        else:
            state = schedule_state(shift_day)
            status = classify_attendance_status(
                shift_day,
                records,
                target_date=target_date,
                today=today,
                approved_leave=approved_leave is not None,
            )
        schedule_state_by_employee[employee_id] = state
        status_by_employee[employee_id] = status
        if state == SCHEDULE_REST and status == STATUS_REST:
            rest_ids.add(employee_id)
        elif approved_leave == LEAVE_TYPE_PERSONAL:
            personal_leave_ids.add(employee_id)
        elif approved_leave == LEAVE_TYPE_ANNUAL:
            annual_leave_ids.add(employee_id)
        if engine_day is not None:
            if engine_day.status == attendance_engine.STATUS_REST_WORK:
                rest_work_ids.add(employee_id)
                work_records_by_employee[employee_id] = records
                hours_by_employee[employee_id] = engine_day.work_hours
                actual_ids.add(employee_id)
                continue
            if not engine_day.expected:
                continue
            expected_ids.add(employee_id)
            work_records_by_employee[employee_id] = records
            hours_by_employee[employee_id] = engine_day.work_hours
            if engine_day.actual:
                actual_ids.add(employee_id)
        else:
            if status == STATUS_REST_WORK:
                rest_work_ids.add(employee_id)
                work_records_by_employee[employee_id] = records
                hours_by_employee[employee_id] = sum(
                    record_work_hours(row) for row in records
                )
                actual_ids.add(employee_id)
                continue
            if state != SCHEDULE_WORK or status == STATUS_LEAVE:
                continue
            expected_ids.add(employee_id)
            work_records_by_employee[employee_id] = records
            hours_by_employee[employee_id] = sum(
                record_work_hours(row) for row in records
            )
            if any(has_punch(row) for row in records):
                actual_ids.add(employee_id)
        if employee_id in effective_anomalies_by_employee:
            # 规则引擎：迟到/早退/缺卡按生效 anomaly_types 分别计数（同一人可同时命中多项）；
            # 旷工只看已结算状态（当日待打卡不会记旷工）。
            if status == STATUS_ABSENT:
                absent_ids.add(employee_id)
            effective_types = effective_anomalies_by_employee[employee_id]
            if attendance_engine.ANOMALY_LATE in effective_types:
                late_ids.add(employee_id)
            if attendance_engine.ANOMALY_EARLY in effective_types:
                early_ids.add(employee_id)
            if attendance_engine.ANOMALY_MISSING in effective_types:
                missing_ids.add(employee_id)
        else:
            if status == STATUS_ABSENT:
                absent_ids.add(employee_id)
            elif status == STATUS_LATE:
                late_ids.add(employee_id)
            elif status == STATUS_EARLY:
                early_ids.add(employee_id)
            elif status == STATUS_MISSING:
                missing_ids.add(employee_id)
            if employee_id in fallback_employee_ids and state == SCHEDULE_WORK:
                # 旧口径按异常类型分别计数（同一人可同时迟到+缺卡）
                work_records = [
                    row
                    for row in records
                    if not is_rest_record(row) and not is_pending_record(row)
                ]
                anomalies = {
                    key for row in work_records for key in (row.anomaly_types or [])
                }
                if any(has_punch(row) for row in work_records):
                    if "late" in anomalies:
                        late_ids.add(employee_id)
                    if "early_leave" in anomalies:
                        early_ids.add(employee_id)
                    if "missing_punch" in anomalies:
                        missing_ids.add(employee_id)

    expected_count = len(expected_ids)
    actual_count = len(actual_ids)
    attendance_rate = round(actual_count / expected_count, 4) if expected_count else 0.0
    # 缺勤 = 应出勤但无任何打卡（含当日尚未打卡的待打卡人员）；旷工 absent_ids 单独统计
    absence_ids = expected_ids - actual_ids
    absence_rate = round(len(absence_ids) / expected_count, 4) if expected_count else 0.0

    # ── 部门维度聚合 ──
    dept_hours: dict[str | None, float] = defaultdict(float)
    dept_expected: dict[str | None, int] = defaultdict(int)
    dept_actual: dict[str | None, int] = defaultdict(int)
    dept_absent: dict[str | None, int] = defaultdict(int)
    dept_late: dict[str | None, int] = defaultdict(int)
    dept_early: dict[str | None, int] = defaultdict(int)
    dept_missing: dict[str | None, int] = defaultdict(int)
    for employee_id in expected_ids | rest_work_ids:
        dept_id = employee_department.get(employee_id)
        if employee_id in expected_ids:
            dept_expected[dept_id] += 1
            if employee_id in absence_ids:
                dept_absent[dept_id] += 1
            if employee_id in late_ids:
                dept_late[dept_id] += 1
            if employee_id in early_ids:
                dept_early[dept_id] += 1
            if employee_id in missing_ids:
                dept_missing[dept_id] += 1
        dept_hours[dept_id] += hours_by_employee.get(employee_id, 0.0)
        if employee_id in actual_ids:
            dept_actual[dept_id] += 1

    def dept_name(dept_id: str | None) -> str:
        if dept_id is None:
            return UNASSIGNED_DEPARTMENT_NAME
        return all_departments.get(dept_id, dept_id)

    department_hours = [
        {
            "department_id": dept_id,
            "department_name": dept_name(dept_id),
            "total_hours": round(total, 2),
            "employee_count": dept_expected[dept_id],
        }
        for dept_id, total in dept_hours.items()
    ]
    department_hours.sort(key=lambda row: (-row["total_hours"], row["department_name"]))

    department_late_stats = [
        {
            "department_id": dept_id,
            "department_name": dept_name(dept_id),
            "late_count": dept_late.get(dept_id, 0),
            "employee_count": dept_expected[dept_id],
        }
        for dept_id in dept_expected
    ]
    department_late_stats.sort(
        key=lambda row: (-row["late_count"], row["department_name"])
    )

    # 部门出勤率 / 缺勤率（按应出勤人数和缺勤人数计算，缺勤 = 应出勤但无任何打卡）
    department_attendance_stats = []
    for dept_id in set(dept_expected) | set(dept_actual) | set(dept_hours):
        expected = dept_expected.get(dept_id, 0)
        actual = dept_actual.get(dept_id, 0)
        absent = dept_absent.get(dept_id, 0)
        department_attendance_stats.append(
            {
                "department_id": dept_id,
                "department_name": dept_name(dept_id),
                "expected_count": expected,
                "actual_count": actual,
                "absent_count": absent,
                "attendance_rate": round(actual / expected, 4) if expected else 0.0,
                "absence_rate": round(absent / expected, 4) if expected else 0.0,
                "late_count": dept_late.get(dept_id, 0),
                "early_leave_count": dept_early.get(dept_id, 0),
                "missing_punch_count": dept_missing.get(dept_id, 0),
                "total_hours": round(dept_hours.get(dept_id, 0.0), 2),
            }
        )
    department_attendance_stats.sort(
        key=lambda row: (
            -row["absence_rate"],
            -row["attendance_rate"],
            row["department_name"],
        )
    )

    # ── 异常员工清单（迟到、早退、缺卡、旷工）──
    abnormal_statuses = {STATUS_LATE, STATUS_EARLY, STATUS_MISSING, STATUS_ABSENT}
    abnormal_employees: list[dict[str, Any]] = []
    for employee_id in expected_ids:
        employee = employee_by_id[employee_id]
        dept_id = employee_department.get(employee_id)
        status = status_by_employee[employee_id]
        work_records = records_by_employee.get(employee_id, [])
        if employee_id in effective_anomalies_by_employee:
            anomaly_list = list(effective_anomalies_by_employee[employee_id])
        else:
            anomaly_list = []
            for row in work_records:
                for key in row.anomaly_types or []:
                    if key not in anomaly_list:
                        anomaly_list.append(key)
        if status not in abnormal_statuses and not anomaly_list:
            continue
        display_status = status
        if (
            status
            in (
                attendance_engine.STATUS_PENDING_IN,
                attendance_engine.STATUS_PENDING_OUT,
            )
            and anomaly_list
        ):
            # 当日待打卡但已命中异常（如迟到）：异常清单展示具体异常而非待打卡文案。
            if attendance_engine.ANOMALY_LATE in anomaly_list:
                display_status = attendance_engine.STATUS_LATE
            elif attendance_engine.ANOMALY_EARLY in anomaly_list:
                display_status = attendance_engine.STATUS_EARLY
            elif attendance_engine.ANOMALY_MISSING in anomaly_list:
                display_status = attendance_engine.STATUS_MISSING
        engine_day = engine_day_by_employee.get(employee_id)
        abnormal_employees.append(
            {
                "employee_id": employee_id,
                "employee_name": employee.name,
                "department_id": dept_id,
                "department_name": dept_name(dept_id),
                "work_date": target_date.isoformat(),
                "status": display_status,
                "anomaly_types": anomaly_list,
                "raw_anomaly_types": list(raw_anomalies_by_employee.get(employee_id, [])),
                "late_minutes": engine_day.late_minutes if engine_day else 0,
                "early_minutes": engine_day.early_minutes if engine_day else 0,
                "late_waived_minutes": engine_day.late_waived_minutes if engine_day else 0,
                "buffer_note": engine_day.buffer_note if engine_day else "",
                "rule_key": rule_by_employee[employee_id].rule_key
                if employee_id in rule_by_employee
                else None,
                "check_in_time": _first_check_in(work_records),
                "check_out_time": _last_check_out(work_records),
                "work_hours": round(hours_by_employee.get(employee_id, 0.0), 2),
            }
        )
    abnormal_employees.sort(
        key=lambda row: (row["department_name"], row["employee_name"])
    )

    work_hours_ranking = [
        {
            "employee_id": employee_id,
            "employee_name": employee_by_id[employee_id].name,
            "department_id": employee_department.get(employee_id),
            "department_name": dept_name(employee_department.get(employee_id)),
            "work_hours": round(hours, 2),
        }
        for employee_id, hours in hours_by_employee.items()
        if hours > 0
    ]
    work_hours_ranking.sort(
        key=lambda row: (-row["work_hours"], row["employee_name"])
    )
    work_hours_ranking = work_hours_ranking[:10]

    # ── 明细记录 ──
    records: list[dict[str, Any]] = []
    for employee in sorted(scoped_employees, key=lambda item: item.id):
        dept_id = employee_department.get(employee.id)
        status = status_by_employee[employee.id]
        employee_records = records_by_employee.get(employee.id, [])
        if not employee_records:
            if schedule_state_by_employee.get(employee.id) != SCHEDULE_WORK:
                continue
            records.append(
                {
                    "id": None,
                    "employee_id": employee.id,
                    "employee_name": employee.name,
                    "department_id": dept_id,
                    "department_name": dept_name(dept_id),
                    "work_date": target_date.isoformat(),
                    "shift_seq": 0,
                    "task_shift_type": 0,
                    "shift_time": None,
                    "check_in_result": None,
                    "check_out_result": None,
                    "check_in_time": None,
                    "check_out_time": None,
                    "check_in_location": None,
                    "check_out_location": None,
                    "is_field": False,
                    "anomaly_types": [],
                    "work_hours": 0.0,
                    "status": status,
                }
            )
            continue
        engine_day = engine_day_by_employee.get(employee.id)
        for row in employee_records:
            raw_types = list(row.anomaly_types or [])
            effective_types = (
                list(effective_anomalies_by_employee.get(employee.id, []))
                if employee.id in effective_anomalies_by_employee
                else raw_types
            )
            records.append(
                {
                    "id": row.id,
                    "employee_id": employee.id,
                    "employee_name": employee.name,
                    "department_id": dept_id,
                    "department_name": dept_name(dept_id),
                    "work_date": row.work_date.isoformat(),
                    "shift_seq": row.shift_seq,
                    "task_shift_type": row.task_shift_type,
                    "shift_time": record_shift_time(row),
                    "check_in_result": row.check_in_result,
                    "check_out_result": row.check_out_result,
                    "check_in_time": row.check_in_time,
                    "check_out_time": row.check_out_time,
                    "check_in_location": row.check_in_location,
                    "check_out_location": row.check_out_location,
                    "is_field": row.is_field,
                    "anomaly_types": effective_types,
                    "raw_anomaly_types": raw_types,
                    "late_minutes": engine_day.late_minutes if engine_day else 0,
                    "early_minutes": engine_day.early_minutes if engine_day else 0,
                    "late_waived_minutes": engine_day.late_waived_minutes
                    if engine_day
                    else 0,
                    "buffer_note": engine_day.buffer_note if engine_day else "",
                    "rule_key": rule_by_employee[employee.id].rule_key
                    if employee.id in rule_by_employee
                    else None,
                    "work_hours": round(
                        engine_day.work_hours
                        if engine_day
                        else record_work_hours(row),
                        2,
                    ),
                    "status": status,
                }
            )

    def _drilldown_rows(ids: set[str]) -> list[dict[str, Any]]:
        rows = [
            _drilldown_row(
                employee_by_id[employee_id],
                employee_department.get(employee_id),
                dept_name,
                work_records_by_employee.get(employee_id, []),
                status_by_employee[employee_id],
                effective_anomalies_by_employee.get(employee_id),
                engine_day_by_employee.get(employee_id),
            )
            for employee_id in ids
        ]
        rows.sort(key=lambda row: (row["department_name"], row["employee_name"]))
        return rows

    def drilldown_rows(ids: set[str]) -> list[dict[str, Any]]:
        return _drilldown_rows(ids)

    leave_category_by_employee: dict[str, str] = {}
    for employee_id in rest_ids:
        leave_category_by_employee[employee_id] = LEAVE_TYPE_REST
    for employee_id in personal_leave_ids:
        leave_category_by_employee.setdefault(employee_id, LEAVE_TYPE_PERSONAL)
    for employee_id in annual_leave_ids:
        leave_category_by_employee.setdefault(employee_id, LEAVE_TYPE_ANNUAL)

    leave_rows: list[dict[str, Any]] = []
    for employee_id, leave_type in leave_category_by_employee.items():
        employee = employee_by_id[employee_id]
        dept_id = employee_department.get(employee_id)
        leave_rows.append(
            {
                "employee_id": employee_id,
                "employee_name": employee.name,
                "department_id": dept_id,
                "department_name": dept_name(dept_id),
                "position": employee.position or "",
                "shift_time": None,
                "check_in_time": None,
                "check_out_time": None,
                "anomaly_detail": leave_type,
                "leave_type": leave_type,
                "leave_time": LEAVE_TIME_FULL_DAY,
            }
        )
    leave_rows.sort(key=lambda row: (row["department_name"], row["employee_name"]))

    drilldowns = {
        "attendance_rate": drilldown_rows(actual_ids),
        "absence_rate": drilldown_rows(absence_ids),
        "expected_count": drilldown_rows(expected_ids),
        "actual_count": drilldown_rows(actual_ids),
        "late_count": drilldown_rows(late_ids),
        "early_leave_count": drilldown_rows(early_ids),
        "absent_count": drilldown_rows(absent_ids),
        "missing_punch_count": drilldown_rows(missing_ids),
        "leave_count": leave_rows,
    }
    rest_day_count = len(rest_ids)
    personal_leave_count = len(personal_leave_ids)
    annual_leave_count = len(annual_leave_ids)

    return {
        "date": target_date.isoformat(),
        "department_id": department_id,
        "departments": [
            {"id": dept.id, "name": dept.name} for dept in departments
        ],
        "summary": {
            "expected_count": expected_count,
            "actual_count": actual_count,
            "attendance_rate": attendance_rate,
            "absence_rate": absence_rate,
            "late_count": len(late_ids),
            "early_leave_count": len(early_ids),
            "absent_count": len(absent_ids),
            "missing_punch_count": len(missing_ids),
            "total_work_hours": round(sum(hours_by_employee.values()), 2),
            "leave_count": (
                rest_day_count + personal_leave_count + annual_leave_count
            ),
            "rest_day_count": rest_day_count,
            "personal_leave_count": personal_leave_count,
            "annual_leave_count": annual_leave_count,
        },
        "department_hours": department_hours,
        "department_late_stats": department_late_stats,
        "department_attendance_stats": department_attendance_stats,
        "abnormal_employees": abnormal_employees,
        "work_hours_ranking": work_hours_ranking,
        "records": records,
        "drilldowns": drilldowns,
        "schedule_fallback": bool(fallback_employee_ids),
        "schedule_fallback_employee_count": len(fallback_employee_ids),
        "schedule_fallback_notice": (
            "当月排班数据尚未同步，暂按打卡记录旧口径统计；排班同步完成后自动按部门规则判定。"
            if fallback_employee_ids
            else None
        ),
        "disclaimer": "考勤数据只作参考，不参与算分",
    }
