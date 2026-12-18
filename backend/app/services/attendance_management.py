"""【考勤管理】独立板块数据面板聚合（需求 2026-12-17）。

数据来源：已有考勤同步写入的 ``attendance_record`` 表（每日同步自动拉取）。
统计口径沿用现有出勤逻辑：

- 休息：``check_in_result == "NoNeedCheck"`` 或 ``check_out_result == "NoNeedCheck"``
  （与 ``attendance_period_notice._is_rest`` 一致）；
- 应出勤：当日存在非休息考勤记录的在职员工；
- 实际出勤：应出勤员工中当天有任意实际打卡时间（``check_in_time`` /
  ``check_out_time`` 非空）；
- 迟到 / 早退 / 缺卡：沿用同步归类写入的 ``anomaly_types``；
- 待结算：无实际打卡且上下班结果含 ``Todo``（飞书当日未结算，休息员工当日
  也会返回 ``Todo`` 或 ``Lack/Todo``），不判旷工、不计入应出勤，明细状态
  显示「待打卡」，次日结算后再按正式结果统计；
- 旷工：应出勤但当天上下班均无实际打卡时间；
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
from .attendance_anomaly_notice import format_shift_time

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


def record_status(record: AttendanceRecord) -> str:
    """明细行状态标签。"""
    if is_rest_record(record):
        return "休息"
    if is_pending_record(record):
        return "待打卡"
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
) -> dict[str, Any]:
    shifts = list(
        dict.fromkeys(
            value
            for value in (record_shift_time(row) for row in work_records)
            if value
        )
    )
    check_in_time = next(
        (row.check_in_time for row in work_records if row.check_in_time is not None),
        None,
    )
    check_out_time = next(
        (
            row.check_out_time
            for row in reversed(work_records)
            if row.check_out_time is not None
        ),
        None,
    )
    labels: list[str] = []
    for row in work_records:
        for label in record_anomaly_detail(row):
            if label not in labels:
                labels.append(label)
    if not any(has_punch(row) for row in work_records):
        # 应出勤但上下班均无打卡：明细状态与卡片口径统一为「旷工」
        labels = ["旷工"]
    elif not labels:
        labels = ["正常"]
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
        dept_id = _resolve_employee_department(employee, extra_dept_map)
        if department_id is not None and dept_id != department_id:
            continue
        employee_department[employee.id] = dept_id
        scoped_employees.append(employee)

    employee_by_id = {employee.id: employee for employee in scoped_employees}
    employee_ids = set(employee_by_id)

    records_by_employee: dict[str, list[AttendanceRecord]] = defaultdict(list)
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

    expected_ids: set[str] = set()
    actual_ids: set[str] = set()
    absent_ids: set[str] = set()
    late_ids: set[str] = set()
    early_ids: set[str] = set()
    missing_ids: set[str] = set()
    hours_by_employee: dict[str, float] = defaultdict(float)
    work_records_by_employee: dict[str, list[AttendanceRecord]] = {}

    for employee_id in employee_ids:
        records = records_by_employee.get(employee_id, [])
        if not records:
            continue
        work_records = [
            row
            for row in records
            if not is_rest_record(row) and not is_pending_record(row)
        ]
        if not work_records:
            continue
        expected_ids.add(employee_id)
        if any(has_punch(row) for row in work_records):
            actual_ids.add(employee_id)
        else:
            absent_ids.add(employee_id)
        anomalies = {key for row in work_records for key in (row.anomaly_types or [])}
        if "late" in anomalies:
            late_ids.add(employee_id)
        if "early_leave" in anomalies:
            early_ids.add(employee_id)
        if "missing_punch" in anomalies:
            missing_ids.add(employee_id)
        hours_by_employee[employee_id] = sum(
            record_work_hours(row) for row in work_records
        )
        work_records_by_employee[employee_id] = work_records

    expected_count = len(expected_ids)
    actual_count = len(actual_ids)
    attendance_rate = round(actual_count / expected_count, 4) if expected_count else 0.0
    absence_rate = round(len(absent_ids) / expected_count, 4) if expected_count else 0.0

    # ── 部门维度聚合 ──
    dept_hours: dict[str | None, float] = defaultdict(float)
    dept_expected: dict[str | None, int] = defaultdict(int)
    dept_actual: dict[str | None, int] = defaultdict(int)
    dept_absent: dict[str | None, int] = defaultdict(int)
    dept_late: dict[str | None, int] = defaultdict(int)
    dept_early: dict[str | None, int] = defaultdict(int)
    dept_missing: dict[str | None, int] = defaultdict(int)
    for employee_id in expected_ids:
        dept_id = employee_department.get(employee_id)
        dept_expected[dept_id] += 1
        dept_hours[dept_id] += hours_by_employee.get(employee_id, 0.0)
        if employee_id in actual_ids:
            dept_actual[dept_id] += 1
        if employee_id in absent_ids:
            dept_absent[dept_id] += 1
        if employee_id in late_ids:
            dept_late[dept_id] += 1
        if employee_id in early_ids:
            dept_early[dept_id] += 1
        if employee_id in missing_ids:
            dept_missing[dept_id] += 1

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
    for dept_id, expected in dept_expected.items():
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

    # ── 异常员工清单（状态非正常 / 休息：迟到、早退、缺卡、旷工）──
    abnormal_employees: list[dict[str, Any]] = []
    for employee_id in expected_ids:
        employee = employee_by_id[employee_id]
        dept_id = employee_department.get(employee_id)
        work_records = [
            row
            for row in records_by_employee.get(employee_id, [])
            if not is_rest_record(row) and not is_pending_record(row)
        ]
        statuses = [record_status(row) for row in work_records]
        abnormal_statuses = [
            s for s in statuses if s not in ("正常", "休息", "待打卡")
        ]
        if not abnormal_statuses:
            continue
        anomaly_list: list[str] = []
        for row in work_records:
            for key in row.anomaly_types or []:
                if key not in anomaly_list:
                    anomaly_list.append(key)
        abnormal_employees.append(
            {
                "employee_id": employee_id,
                "employee_name": employee.name,
                "department_id": dept_id,
                "department_name": dept_name(dept_id),
                "work_date": target_date.isoformat(),
                "status": "、".join(dict.fromkeys(abnormal_statuses)),
                "anomaly_types": anomaly_list,
                "check_in_time": work_records[0].check_in_time,
                "check_out_time": work_records[-1].check_out_time,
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
        for row in records_by_employee.get(employee.id, []):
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
                    "anomaly_types": list(row.anomaly_types or []),
                    "work_hours": round(record_work_hours(row), 2),
                    "status": record_status(row),
                }
            )

    def drilldown_rows(ids: set[str]) -> list[dict[str, Any]]:
        rows = [
            _drilldown_row(
                employee_by_id[employee_id],
                employee_department.get(employee_id),
                dept_name,
                work_records_by_employee.get(employee_id, []),
            )
            for employee_id in ids
        ]
        rows.sort(key=lambda row: (row["department_name"], row["employee_name"]))
        return rows

    drilldowns = {
        "attendance_rate": drilldown_rows(actual_ids),
        "absence_rate": drilldown_rows(absent_ids),
        "expected_count": drilldown_rows(expected_ids),
        "actual_count": drilldown_rows(actual_ids),
        "late_count": drilldown_rows(late_ids),
        "early_leave_count": drilldown_rows(early_ids),
        "absent_count": drilldown_rows(absent_ids),
        "missing_punch_count": drilldown_rows(missing_ids),
    }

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
        },
        "department_hours": department_hours,
        "department_late_stats": department_late_stats,
        "department_attendance_stats": department_attendance_stats,
        "abnormal_employees": abnormal_employees,
        "work_hours_ranking": work_hours_ranking,
        "records": records,
        "drilldowns": drilldowns,
        "disclaimer": "考勤数据只作参考，不参与算分",
    }
