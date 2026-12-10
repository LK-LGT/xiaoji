"""员工周报填报资格判定（2026-12-10）。

口径
----
- **员工**：有部门、账号启用，且**不是**部门负责人 / HR / 管理员；
- **直属 manager**（有下属但不管部门）**算员工**，可以给自己的上级填报；
- 部门负责人、HR、管理员已在主管侧填报本部门周报，不重复出现在员工端；
- 无部门的人无法确定归属模板，一律不合格。

⚠️ 资格集中在 ``is_employee_reporter`` 一处判定，路由不要另写一套，
否则「列表里能选、提交时 403」这类漂移迟早出现。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..domain.models import Employee
from .access_control import build_access_context

#: 这些角色已经通过主管端填报，不属于「员工本人周报」的填报人。
NON_REPORTER_ROLES = ("department_leader", "hr", "admin")

ACCOUNT_ENABLED = "enabled"


def is_employee_reporter(db: Session, employee: Employee | None) -> bool:
    """该员工能否使用员工周报（只读写自己的报告）。"""
    if employee is None:
        return False
    if not employee.department_id:
        return False
    if (employee.account_status or "") != ACCOUNT_ENABLED:
        return False
    roles = build_access_context(db, employee).roles
    return not any(role in roles for role in NON_REPORTER_ROLES)


def eligible_employees(db: Session, department_id: str | None) -> list[Employee]:
    """某部门下有资格填报员工周报的人（按姓名排序，供选择/催办）。"""
    if not department_id:
        return []
    employees = list(
        db.scalars(
            select(Employee)
            .where(
                Employee.department_id == department_id,
                Employee.account_status == ACCOUNT_ENABLED,
            )
            .order_by(Employee.name, Employee.id)
        ).all()
    )
    return [
        employee for employee in employees if is_employee_reporter(db, employee)
    ]
