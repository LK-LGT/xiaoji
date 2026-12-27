"""考勤可见范围（前端考勤明细与飞书端查询共用同一口径）。

口径（与 ``access_control.can_access_employee`` 一致，一次性算成 id 集合避免 N+1）：

- 本人：恒可见；
- HR / 管理员 / ``VIEW_ALL_SCORES``：全部在职员工；
- 主管：汇报线**全链**下属（含间接下属）+ 代理授权范围；
- 部门负责人：所管理部门的成员，含兼岗员工；
- 已离职员工不出现（本人除外）。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..domain.models import Employee, EmployeeDepartment
from .access_control import AccessContext, PermissionAction, build_access_context


def can_view_all_attendance(context: AccessContext) -> bool:
    """HR / 管理员 / VIEW_ALL_SCORES 可以查看全部在职员工的考勤。"""
    return (
        context.has_permission(PermissionAction.VIEW_ALL_SCORES)
        or "hr" in context.roles
        or "admin" in context.roles
    )


def visible_employee_ids(
    db: Session,
    current_user: Employee,
    context: AccessContext,
    *,
    can_view_all: bool,
) -> set[str]:
    """当前用户在考勤数据里可见的员工 ID 集合。"""
    if can_view_all:
        ids = set(
            db.execute(
                select(Employee.id).where(Employee.employment_status == "active")
            ).scalars()
        )
        ids.add(current_user.id)
        return ids

    ids: set[str] = {current_user.id}
    ids |= set(context.reporting_line_ids)
    ids |= set(context.delegated_employee_ids)

    if "department_leader" in context.roles and context.managed_department_ids:
        managed = set(context.managed_department_ids)
        ids |= set(
            db.execute(
                select(Employee.id).where(Employee.department_id.in_(managed))
            ).scalars()
        )
        ids |= set(
            db.execute(
                select(EmployeeDepartment.employee_id).where(
                    EmployeeDepartment.department_id.in_(managed)
                )
            ).scalars()
        )

    active = set(
        db.execute(
            select(Employee.id).where(
                Employee.id.in_(ids),
                Employee.employment_status == "active",
            )
        ).scalars()
    )
    active.add(current_user.id)
    return active


def visible_employees(db: Session, current_user: Employee) -> list[Employee]:
    """当前用户可见的员工对象列表（按姓名、ID 排序）。"""
    context = build_access_context(db, current_user)
    can_view_all = can_view_all_attendance(context)
    ids = visible_employee_ids(db, current_user, context, can_view_all=can_view_all)
    rows = db.execute(select(Employee).where(Employee.id.in_(ids))).scalars()
    return sorted(rows, key=lambda item: (item.name or "", item.id))


__all__ = [
    "can_view_all_attendance",
    "visible_employee_ids",
    "visible_employees",
]
