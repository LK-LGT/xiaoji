"""飞书《员工在职花名册》→ 本地员工档案对账同步（2026-12-30）。

## 为什么需要

考勤管理、排班、主管可见范围以及各类提醒推送都读 **本地 Employee 表**
（``employment_status == "active"`` + ``department_id`` / ``manager_id``）。
而 HR 实际维护员工在职/离职/调动/入职的是飞书多维表格《员工在职花名册》，
两边此前没有自动对账：

- HR 在花名册里把某人改成「已离职」→ 本地仍是 active → 考勤看板 / 异常日报 /
  周期提醒 / 核对催办仍会带上这个人；
- 新入职员工只进了花名册 → 本地没有或仍挂在旧部门；
- 员工调动部门 / 直属上级只改了花名册 → 考勤看板部门、主管推送仍是旧名单。

本模块在每次 ``hr_ledger_sync`` 之后按花名册逐行对齐本地 Employee：
员工状态、部门、直属上级、岗位、入职日期、试用期（月）、转正日期、离职日期与交接人，
并同步 ``EmployeeDepartment`` 主部门（考勤部门负责人可见范围依赖它）。

## 口径

- 只更新已存在的本地员工（按 人员 open_id → roster_record_id → 手机号 → 唯一姓名 匹配）；
  匹配不到的记入 ``unmatched``，不会自动建账号（建号走入职办理 / 通讯录同步）。
- 「已离职」：``employment_status="exited"``、账号禁用、``token_version+1``、
  ``lifecycle_stage="resigned"``、``resigned_at``（优先取员工离职表的最后工作日）。
- 「试用期」：``active`` + ``lifecycle_stage="probation"`` + 入职日期 / 试用期月数 / 转正日期。
- 「在职」：``active`` + ``lifecycle_stage="regular"`` + ``regularized_at=转正日期``。
- 曾标成已离职、花名册又显示在职/试用期（再入职）：恢复 ``employment_status="active"``，
  但账号保持停用，等 HR 人工启用（与通讯录同步的安全口径一致）。
- 幂等：无变化的行计 ``unchanged``，重复运行不会产生重复写入。
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.config import settings
from ..domain.models import Department, Employee, EmployeeDepartment
from .employee_lifecycle import (
    STAGE_PROBATION,
    STAGE_REGULAR,
    STAGE_RESIGNED,
    compute_probation_end,
    ms_to_date,
    parse_date_text,
    person_ids,
    person_name,
)
from .hr_ledger_apply import OFFBOARD_TABLE_ID, ROSTER_TABLE_ID

logger = logging.getLogger(__name__)

ROSTER_STATUS_ACTIVE = "在职"
ROSTER_STATUS_PROBATION = "试用期"
ROSTER_STATUS_RESIGNED = "已离职"

_DEPT_KEYS = ("所属部门", "部门", "归属部门", "一级部门")
_POSITION_KEYS = ("岗位", "职位", "岗位名称")
_MOBILE_KEYS = ("联系方式", "手机号", "手机号码", "联系电话", "电话", "手机")
_JOINED_KEYS = ("入职日期", "入职时间")
_REGULAR_KEYS = ("转正日期", "转正时间")
_PROBATION_MONTH_KEYS = ("试用期（月）", "试用期(月)", "试用期月数", "试用期")
_MANAGER_KEYS = ("直属上级", "直属领导", "直属负责人")
_LEAVE_DATE_KEYS = ("最后工作日", "离职日期", "实际离职日期", "解除日期", "最后在职日期")
_HANDOVER_KEYS = ("工作交接接收人", "交接人", "工作交接人")


# ─────────────────────────────────────────────────────────────────
# 单元格解析
# ─────────────────────────────────────────────────────────────────


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value).strip()
    if isinstance(value, dict):
        for key in ("text", "name", "value", "label"):
            if value.get(key) not in (None, ""):
                return _cell_text(value.get(key))
        return ""
    if isinstance(value, (list, tuple)):
        parts = [_cell_text(item) for item in value]
        return ",".join(part for part in parts if part)
    return str(value).strip()


def _first_text(fields: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        text = _cell_text(fields.get(key))
        if text:
            return text
    return ""


def _cell_date(value: Any) -> date | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return ms_to_date(value)
    if isinstance(value, str):
        return parse_date_text(value)
    if isinstance(value, dict):
        return _cell_date(value.get("value") or value.get("text"))
    if isinstance(value, (list, tuple)):
        for item in value:
            parsed = _cell_date(item)
            if parsed is not None:
                return parsed
    return None


def _first_date(fields: dict[str, Any], keys: tuple[str, ...]) -> date | None:
    for key in keys:
        parsed = _cell_date(fields.get(key))
        if parsed is not None:
            return parsed
    return None


def _parse_months(value: Any) -> int | None:
    text = _cell_text(value)
    if not text:
        return None
    digits = "".join(ch for ch in text if ch.isdigit())
    if not digits:
        return None
    months = int(digits)
    return months if 1 <= months <= 24 else None


def _normalize_mobile(value: Any) -> str:
    digits = "".join(ch for ch in _cell_text(value) if ch.isdigit())
    if len(digits) == 13 and digits.startswith("86"):
        digits = digits[2:]
    return digits if len(digits) == 11 else ""


def _person_names(value: Any) -> list[str]:
    names: list[str] = []
    if isinstance(value, dict):
        name = str(value.get("name") or "").strip()
        if name:
            names.append(name)
    elif isinstance(value, (list, tuple)):
        for item in value:
            names.extend(_person_names(item))
    elif isinstance(value, str) and value.strip():
        names.extend(part.strip() for part in value.split(",") if part.strip())
    return names


# ─────────────────────────────────────────────────────────────────
# 索引与匹配
# ─────────────────────────────────────────────────────────────────


_DEPT_SEPARATOR_RE = re.compile(r"\s*(?:-|－|—|–|/|／|>|＞)\s*")


def _normalize_dept_path(name: str) -> str:
    return _DEPT_SEPARATOR_RE.sub("-", (name or "").strip()).strip("-")


def _department_path(dept: Department, by_id: dict[str, Department]) -> str:
    """按 parent_id 拼接部门完整路径（如 运营中心-运营部-抖店小组）。"""
    parts: list[str] = []
    seen: set[str] = set()
    current: Department | None = dept
    while current is not None and current.id not in seen:
        seen.add(current.id)
        part = _normalize_dept_path(current.name or "")
        if part:
            parts.append(part)
        parent_id = getattr(current, "parent_id", None)
        current = by_id.get(parent_id) if parent_id else None
    if not parts:
        return ""
    return "-".join(reversed(parts))


class _Directory:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.employees: list[Employee] = list(
            db.execute(select(Employee)).scalars().all()
        )
        self.by_roster_record: dict[str, Employee] = {}
        self.by_open_id: dict[str, list[Employee]] = {}
        self.by_user_id: dict[str, list[Employee]] = {}
        self.by_mobile: dict[str, list[Employee]] = {}
        self.by_name: dict[str, list[Employee]] = {}
        for employee in self.employees:
            self._index(employee)

        self.departments: dict[str, list[Department]] = {}
        self.department_paths: dict[str, list[Department]] = {}
        all_departments = list(db.execute(select(Department)).scalars().all())
        by_id = {dept.id: dept for dept in all_departments}
        for dept in all_departments:
            key = (dept.name or "").strip()
            if key:
                self.departments.setdefault(key, []).append(dept)
                normalized_key = _normalize_dept_path(key)
                if normalized_key and normalized_key != key:
                    self.departments.setdefault(normalized_key, []).append(dept)
            path = _department_path(dept, by_id)
            if path:
                self.department_paths.setdefault(path, []).append(dept)

    def _index(self, employee: Employee) -> None:
        if employee.roster_record_id:
            self.by_roster_record.setdefault(employee.roster_record_id, employee)
        if employee.feishu_open_id:
            self.by_open_id.setdefault(employee.feishu_open_id, []).append(employee)
        if employee.feishu_user_id:
            self.by_user_id.setdefault(employee.feishu_user_id, []).append(employee)
        if employee.mobile:
            self.by_mobile.setdefault(employee.mobile, []).append(employee)
        key = (employee.name or "").strip()
        if key:
            self.by_name.setdefault(key, []).append(employee)

    def match(
        self,
        *,
        open_ids: set[str],
        name: str,
        mobile: str,
        record_id: str,
    ) -> tuple[Employee | None, str]:
        # 1) 人员字段 open_id
        found: dict[str, Employee] = {}
        for open_id in open_ids:
            for employee in self.by_open_id.get(open_id, []):
                found[employee.id] = employee
            for employee in self.by_user_id.get(open_id, []):
                found[employee.id] = employee
            employee = self.db.get(Employee, open_id)
            if employee is not None:
                found[employee.id] = employee
            if len(found) > 1:
                return None, "ambiguous_open_id"
        if len(found) == 1:
            return next(iter(found.values())), "open_id"

        # 2) 之前回填过的花名册行 id
        if record_id and record_id in self.by_roster_record:
            return self.by_roster_record[record_id], "roster_record_id"

        # 3) 手机号
        if mobile:
            candidates = self.by_mobile.get(mobile, [])
            if len(candidates) == 1:
                return candidates[0], "mobile"
            if len(candidates) > 1:
                return None, "ambiguous_mobile"

        # 4) 唯一姓名
        if name:
            candidates = self.by_name.get(name, [])
            if len(candidates) == 1:
                return candidates[0], "name"
            if len(candidates) > 1:
                return None, "ambiguous_name"

        return None, "not_found"

    def resolve_department(self, name: str) -> Department | None:
        """按部门名匹配本地部门。

        花名册「所属部门」常是完整路径（如「运营中心-运营部-抖店小组」），
        本地 Department.name 可能只有末级名称，因此依次尝试：
        全名精确 → 完整路径精确 → 路径后缀 → 唯一末级名称。
        """
        raw = (name or "").strip()
        if not raw:
            return None
        normalized = _normalize_dept_path(raw)
        found = self._pick_department(self.departments.get(raw, []))
        if found is None and normalized != raw:
            found = self._pick_department(self.departments.get(normalized, []))
        if found is None:
            found = self._pick_department(self.department_paths.get(normalized, []))
        if found is None and normalized:
            suffix_hits: dict[str, Department] = {}
            for path, depts in self.department_paths.items():
                if not path or not normalized.endswith(path):
                    continue
                prefix_len = len(normalized) - len(path)
                if prefix_len > 0 and normalized[prefix_len - 1] != "-":
                    continue
                for dept in depts:
                    suffix_hits[dept.id] = dept
            found = self._pick_department(list(suffix_hits.values()))
        if found is None and normalized:
            leaf = normalized.rsplit("-", 1)[-1]
            found = self._pick_department(self.departments.get(leaf, []))
        return found

    @staticmethod
    def _pick_department(candidates: list[Department]) -> Department | None:
        if len(candidates) == 1:
            return candidates[0]
        active = [dept for dept in candidates if dept.active]
        if len(active) == 1:
            return active[0]
        return None

    def resolve_manager(self, open_ids: set[str], names: list[str]) -> Employee | None:
        found: dict[str, Employee] = {}
        for open_id in open_ids:
            for employee in self.by_open_id.get(open_id, []):
                found[employee.id] = employee
            for employee in self.by_user_id.get(open_id, []):
                found[employee.id] = employee
            employee = self.db.get(Employee, open_id)
            if employee is not None:
                found[employee.id] = employee
        if len(found) == 1:
            return next(iter(found.values()))
        for name in names:
            candidates = self.by_name.get(name, [])
            if len(candidates) == 1:
                return candidates[0]
        return None


# ─────────────────────────────────────────────────────────────────
# 离职表辅助信息
# ─────────────────────────────────────────────────────────────────


def _find_offboard_record(
    offboard: list[dict[str, Any]], *, open_ids: set[str], name: str
) -> dict[str, Any] | None:
    by_name: dict[str, Any] = {}
    for record in offboard:
        fields = record.get("fields") or {}
        person = fields.get("人员") or fields.get("员工") or fields.get("姓名")
        record_ids = person_ids(person)
        record_name = person_name(person) or _cell_text(person)
        if open_ids and record_ids and (record_ids & open_ids):
            return fields
        if record_name:
            by_name.setdefault(record_name, fields)
    return by_name.get(name)


def _offboard_details(fields: dict[str, Any] | None) -> tuple[date | None, set[str], list[str], str]:
    if not fields:
        return None, set(), [], ""
    leave_date = _first_date(fields, _LEAVE_DATE_KEYS)
    handover_value = None
    for key in _HANDOVER_KEYS:
        if fields.get(key) not in (None, "", []):
            handover_value = fields.get(key)
            break
    handover_ids = person_ids(handover_value)
    handover_names = _person_names(handover_value)
    return (
        leave_date,
        handover_ids,
        handover_names,
        handover_names[0] if handover_names else _cell_text(handover_value),
    )


def _apply_resignation(
    directory: _Directory,
    employee: Employee,
    offboard_fields: dict[str, Any] | None,
    changes: dict[str, Any],
    warnings: list[str],
) -> None:
    """离职口径：禁用账号、失效 token、记录离职日期与交接人。"""
    leave_date, handover_ids, handover_names, handover_name = _offboard_details(
        offboard_fields
    )
    if employee.lifecycle_stage != STAGE_RESIGNED:
        employee.lifecycle_stage = STAGE_RESIGNED
        changes["lifecycle_stage"] = STAGE_RESIGNED
    if leave_date is not None and employee.resigned_at != leave_date:
        employee.resigned_at = leave_date
        changes["resigned_at"] = leave_date.isoformat()
    elif leave_date is None and employee.resigned_at is None:
        warnings.append("resigned_without_leave_date")
    if employee.employment_status != "exited":
        employee.employment_status = "exited"
        changes["employment_status"] = "exited"
    if employee.account_status != "disabled":
        employee.account_status = "disabled"
        changes["account_status"] = "disabled"
        employee.token_version = int(employee.token_version or 1) + 1
        changes["tokenInvalidated"] = True
    handover_employee = directory.resolve_manager(handover_ids, handover_names)
    if handover_employee is not None and handover_employee.id != employee.id:
        if employee.handover_to_employee_id != handover_employee.id:
            employee.handover_to_employee_id = handover_employee.id
            changes["handover_to_employee_id"] = handover_employee.id
        if employee.handover_to_name != handover_employee.name:
            employee.handover_to_name = handover_employee.name
            changes["handover_to_name"] = handover_employee.name
    elif handover_name and employee.handover_to_name != handover_name:
        employee.handover_to_name = handover_name
        changes["handover_to_name"] = handover_name


# ─────────────────────────────────────────────────────────────────
# 单行对齐
# ─────────────────────────────────────────────────────────────────


def _sync_primary_department(
    db: Session, employee: Employee, department_id: str
) -> None:
    rows = list(
        db.execute(
            select(EmployeeDepartment).where(
                EmployeeDepartment.employee_id == employee.id
            )
        ).scalars().all()
    )
    existing = {row.department_id: row for row in rows}
    for department_id_value, row in existing.items():
        if department_id_value != department_id:
            db.delete(row)
    target = existing.get(department_id)
    if target is None:
        db.add(
            EmployeeDepartment(
                employee_id=employee.id,
                department_id=department_id,
                is_primary=True,
            )
        )
    else:
        target.is_primary = True


def _apply_roster_row(
    db: Session,
    directory: _Directory,
    employee: Employee,
    *,
    record_id: str,
    fields: dict[str, Any],
    open_ids: set[str],
    name: str,
    offboard_fields: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[str]]:
    """把花名册一行对齐到本地员工，返回 (changes, warnings)。"""
    changes: dict[str, Any] = {}
    warnings: list[str] = []

    # ── 关联字段 ──
    if record_id and employee.roster_record_id != record_id:
        employee.roster_record_id = record_id
        changes["roster_record_id"] = record_id
    if open_ids and not employee.feishu_open_id and len(open_ids) == 1:
        open_id = next(iter(open_ids))
        if open_id.startswith("ou_"):
            employee.feishu_open_id = open_id
            changes["feishu_open_id"] = open_id

    # ── 基本信息 ──
    joined_at = _first_date(fields, _JOINED_KEYS)
    if joined_at is not None and employee.joined_at != joined_at:
        employee.joined_at = joined_at
        changes["joined_at"] = joined_at.isoformat()

    regular_date = _first_date(fields, _REGULAR_KEYS)
    probation_months_value = None
    for key in _PROBATION_MONTH_KEYS:
        probation_months_value = _parse_months(fields.get(key))
        if probation_months_value is not None:
            break

    status_text = _cell_text(fields.get("员工状态")) or _cell_text(fields.get("状态"))
    status = status_text.strip()

    if status == ROSTER_STATUS_RESIGNED:
        _apply_resignation(directory, employee, offboard_fields, changes, warnings)
    elif status in (ROSTER_STATUS_ACTIVE, ROSTER_STATUS_PROBATION):
        if employee.employment_status == "exited":
            # 再入职：恢复在职状态，但账号保持停用等 HR 人工启用
            employee.employment_status = "active"
            changes["employment_status"] = "active"
            warnings.append("rehire_account_disabled")
        elif employee.employment_status != "active":
            employee.employment_status = "active"
            changes["employment_status"] = "active"
        if status == ROSTER_STATUS_PROBATION:
            if employee.lifecycle_stage != STAGE_PROBATION:
                employee.lifecycle_stage = STAGE_PROBATION
                changes["lifecycle_stage"] = STAGE_PROBATION
            if probation_months_value is not None and employee.probation_months != probation_months_value:
                employee.probation_months = probation_months_value
                changes["probation_months"] = probation_months_value
            probation_end = regular_date
            if probation_end is None and joined_at is not None and probation_months_value:
                probation_end = compute_probation_end(joined_at, probation_months_value)
            if probation_end is not None and employee.probation_end_date != probation_end:
                employee.probation_end_date = probation_end
                changes["probation_end_date"] = probation_end.isoformat()
        else:
            if employee.lifecycle_stage != STAGE_REGULAR:
                employee.lifecycle_stage = STAGE_REGULAR
                changes["lifecycle_stage"] = STAGE_REGULAR
            if regular_date is not None:
                if employee.regularized_at != regular_date:
                    employee.regularized_at = regular_date
                    changes["regularized_at"] = regular_date.isoformat()
                if employee.probation_end_date is None:
                    employee.probation_end_date = regular_date
                    changes["probation_end_date"] = regular_date.isoformat()
            if probation_months_value is not None and employee.probation_months != probation_months_value:
                employee.probation_months = probation_months_value
                changes["probation_months"] = probation_months_value
    elif status:
        warnings.append(f"unknown_roster_status:{status}")

    # ── 部门 ──
    dept_name = _first_text(fields, _DEPT_KEYS)
    if dept_name and employee.employment_status == "active":
        department = directory.resolve_department(dept_name)
        if department is None:
            warnings.append(f"department_not_found:{dept_name}")
        else:
            if employee.department_id != department.id:
                employee.department_id = department.id
                changes["department_id"] = department.id
                changes["departmentName"] = department.name
            memberships = list(
                db.execute(
                    select(EmployeeDepartment).where(
                        EmployeeDepartment.employee_id == employee.id
                    )
                ).scalars().all()
            )
            same_single = (
                len(memberships) == 1
                and memberships[0].department_id == department.id
                and memberships[0].is_primary
            )
            if not same_single:
                _sync_primary_department(db, employee, department.id)
                changes["employeeDepartments"] = [department.id]

    # ── 直属上级 ──
    manager_value = None
    for key in _MANAGER_KEYS:
        if fields.get(key) not in (None, "", []):
            manager_value = fields.get(key)
            break
    manager_ids = person_ids(manager_value)
    manager_names = _person_names(manager_value)
    if manager_ids or manager_names:
        manager = directory.resolve_manager(manager_ids, manager_names)
        if manager is None:
            warnings.append(
                f"manager_not_found:{manager_names[0] if manager_names else ','.join(sorted(manager_ids))}"
            )
        elif manager.id != employee.id and employee.manager_id != manager.id:
            employee.manager_id = manager.id
            changes["manager_id"] = manager.id
            changes["managerName"] = manager.name

    # ── 岗位 ──
    position_name = _first_text(fields, _POSITION_KEYS)
    if position_name and employee.position != position_name:
        employee.position = position_name
        changes["position"] = position_name

    return changes, warnings


# ─────────────────────────────────────────────────────────────────
# 主流程
# ─────────────────────────────────────────────────────────────────


def reconcile_local_employees(
    db: Session,
    *,
    app_token: str,
    reader: Any,
    now: datetime | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """按飞书《员工在职花名册》对齐本地员工档案（考勤 / 推送口径随之更新）。"""
    run_id = uuid.uuid4().hex[:12]
    started = time.monotonic()
    run_now = now or datetime.now()

    roster = reader.read_bitable_records(app_token, ROSTER_TABLE_ID)
    warnings: list[str] = []
    try:
        offboard = reader.read_bitable_records(app_token, OFFBOARD_TABLE_ID)
    except Exception as exc:  # noqa: BLE001 - 离职表失败不阻断主对账
        offboard = []
        warnings.append(f"offboard_read_failed:{type(exc).__name__}")

    directory = _Directory(db)
    unmatched: list[dict[str, Any]] = []
    changes_list: list[dict[str, Any]] = []
    roster_open_ids: set[str] = set()
    roster_names: set[str] = set()
    matched_count = 0
    updated_count = 0
    unchanged_count = 0
    error_count = 0

    try:
        for index, record in enumerate(roster):
            fields = record.get("fields") or {}
            record_id = str(
                record.get("record_id") or record.get("id") or f"{ROSTER_TABLE_ID}-{index}"
            )
            person_value = fields.get("人员")
            open_ids = person_ids(person_value)
            if not open_ids:
                for key in ("员工", "待入职人员", "入职人"):
                    if fields.get(key):
                        open_ids |= person_ids(fields.get(key))
            name = person_name(person_value) or _first_text(
                fields, ("姓名", "员工姓名", "名字")
            )
            if not name and isinstance(person_value, str):
                name = person_value.strip()
            mobile = ""
            for key in _MOBILE_KEYS:
                mobile = _normalize_mobile(fields.get(key))
                if mobile:
                    break
            status_text = _cell_text(fields.get("员工状态")) or _cell_text(fields.get("状态"))
            roster_open_ids |= open_ids
            if name:
                roster_names.add(name)

            employee, matched_by = directory.match(
                open_ids=open_ids, name=name, mobile=mobile, record_id=record_id
            )
            if employee is None:
                unmatched.append(
                    {
                        "recordId": record_id,
                        "name": name,
                        "status": status_text,
                        "reason": matched_by,
                    }
                )
                continue

            matched_count += 1
            offboard_fields = _find_offboard_record(
                offboard, open_ids=open_ids, name=name
            )
            try:
                if dry_run:
                    # pysqlite 下 SAVEPOINT 释放会隐式提交，dry_run 不用 savepoint，最后整体 rollback
                    changes, row_warnings = _apply_roster_row(
                        db,
                        directory,
                        employee,
                        record_id=record_id,
                        fields=fields,
                        open_ids=open_ids,
                        name=name,
                        offboard_fields=offboard_fields,
                    )
                else:
                    with db.begin_nested():
                        changes, row_warnings = _apply_roster_row(
                            db,
                            directory,
                            employee,
                            record_id=record_id,
                            fields=fields,
                            open_ids=open_ids,
                            name=name,
                            offboard_fields=offboard_fields,
                        )
            except Exception as exc:  # noqa: BLE001 - 单行失败不拖垮整批
                error_count += 1
                warnings.append(f"row_failed:{record_id}:{type(exc).__name__}")
                logger.warning(
                    "hr_roster_sync row failed run_id=%s record_id=%s employee_id=%s error_class=%s",
                    run_id,
                    record_id,
                    employee.id,
                    type(exc).__name__,
                )
                continue

            for warning in row_warnings:
                if len(warnings) < 50:
                    warnings.append(f"{employee.name or employee.id}:{warning}")
            if changes:
                updated_count += 1
                changes_list.append(
                    {
                        "recordId": record_id,
                        "employeeId": employee.id,
                        "name": employee.name,
                        "matchedBy": matched_by,
                        "changes": changes,
                    }
                )
            else:
                unchanged_count += 1

        # 已从《在职花名册》移除、只留在《离职表》里的员工：正常对账循环不会遍历到，
        # 单独按离职表把本地档案改成离职（否则本地永远停留在 active，还会被推送）。
        for record in offboard:
            fields = record.get("fields") or {}
            status_text = _cell_text(fields.get("员工状态")) or _cell_text(fields.get("状态"))
            if status_text and status_text.strip() not in (ROSTER_STATUS_RESIGNED, "离职"):
                continue
            person_value = fields.get("人员") or fields.get("员工")
            open_ids = person_ids(person_value)
            name = person_name(person_value) or _cell_text(person_value) or _first_text(
                fields, ("姓名", "员工姓名")
            )
            if not open_ids and not name:
                continue
            if (open_ids and open_ids & roster_open_ids) or (name and name in roster_names):
                continue
            mobile = ""
            for key in _MOBILE_KEYS:
                mobile = _normalize_mobile(fields.get(key))
                if mobile:
                    break
            employee, matched_by = directory.match(
                open_ids=open_ids, name=name, mobile=mobile, record_id=""
            )
            if employee is None:
                continue
            matched_count += 1
            try:
                changes: dict[str, Any] = {}
                row_warnings: list[str] = []
                if dry_run:
                    _apply_resignation(directory, employee, fields, changes, row_warnings)
                else:
                    with db.begin_nested():
                        _apply_resignation(directory, employee, fields, changes, row_warnings)
            except Exception as exc:  # noqa: BLE001 - 单行失败不拖垮整批
                error_count += 1
                warnings.append(f"offboard_row_failed:{type(exc).__name__}")
                continue
            for warning in row_warnings:
                if len(warnings) < 50:
                    warnings.append(f"{employee.name or employee.id}:{warning}")
            if changes:
                updated_count += 1
                changes_list.append(
                    {
                        "recordId": str(record.get("record_id") or record.get("id") or ""),
                        "employeeId": employee.id,
                        "name": employee.name,
                        "matchedBy": f"offboard:{matched_by}",
                        "changes": changes,
                    }
                )
            else:
                unchanged_count += 1

        if dry_run:
            db.rollback()
        else:
            db.commit()
        status = "ok" if error_count == 0 else "partial"
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        duration_ms = int((time.monotonic() - started) * 1000)
        logger.error(
            "hr_roster_sync failed run_id=%s status=error duration_ms=%s error_class=%s",
            run_id,
            duration_ms,
            type(exc).__name__,
        )
        raise

    duration_ms = int((time.monotonic() - started) * 1000)
    logger.info(
        "hr_roster_sync finished run_id=%s status=%s dry_run=%s roster_rows=%s matched=%s "
        "updated=%s unchanged=%s unmatched=%s errors=%s warnings=%s duration_ms=%s",
        run_id,
        status,
        dry_run,
        len(roster),
        matched_count,
        updated_count,
        unchanged_count,
        len(unmatched),
        error_count,
        len(warnings),
        duration_ms,
    )
    return {
        "status": status,
        "runId": run_id,
        "dryRun": dry_run,
        "syncedAt": run_now.isoformat(),
        "rosterRows": len(roster),
        "matched": matched_count,
        "updated": updated_count,
        "unchanged": unchanged_count,
        "unmatched": unmatched,
        "changes": changes_list,
        "warnings": warnings,
        "errors": error_count,
        "durationMs": duration_ms,
    }


def reconcile_from_settings(
    db: Session, *, now: datetime | None = None, dry_run: bool = False
) -> dict[str, Any]:
    """按配置读飞书花名册并同步本地员工。"""
    app_token = (settings.hr_ledger_app_token or "").strip()
    if not app_token:
        raise ValueError("未配置人事台账多维表格（HR_LEDGER_APP_TOKEN）")
    from .hr_ledger_sync import build_reader_from_settings

    client, reader = build_reader_from_settings()
    try:
        return reconcile_local_employees(
            db,
            app_token=app_token,
            reader=reader,
            now=now,
            dry_run=dry_run,
        )
    finally:
        try:
            client.close()
        except Exception:  # pragma: no cover
            pass


__all__ = [
    "reconcile_local_employees",
    "reconcile_from_settings",
]
