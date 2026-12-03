"""员工 / 部门批量导入 API 路由。

⚠️ **权限与数据校验（2026-12-03 安全修复，P0）**
------------------------------------------------------------------
本模块原先只有路由级 ``Depends(get_current_user)``，任何登录用户都能：

1. 按客户端给的 ``id`` 覆盖**任意员工**的
   ``department_id / position / manager_id / employment_status``；
2. 把**自己**导入 HR 部门 —— HR 身份由「所属部门命中启用中的
   ``HrDepartmentConfig``」推导 ⇒ 直接获得
   ``VIEW_ALL_SCORES / MANAGE_EMPLOYEES / CONFIRM_RATING``；
3. 写入不存在的部门 / 主管 / 任意在职状态字符串，把脏数据灌进组织树。

⇒ 现在**必须** ``MANAGE_EMPLOYEES``（HR / 系统管理员），
且逐行校验部门、直属主管、父部门、负责人、在职状态；
校验失败的行**整行拒绝**，不写库（不是「写一半」）。

⚠️ **失败时不回显内部异常**
数据库/IO 异常只记 ``safe_exception_text(exc)``，响应只给通用文案，
避免 DSN、SQL、文件路径进入前端或日志。
"""

from __future__ import annotations

import csv
import io
import logging

from fastapi import APIRouter, Depends, File, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.db import get_db
from ..core.observability import safe_exception_text
from ..dependencies import get_current_user
from ..domain.models import Department, Employee
from .v1.system_users import require_employee_admin

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/import", tags=["import"], dependencies=[Depends(get_current_user)])

#: 允许写入的在职状态（与 ``services/offboarding_policy.py`` 同口径）。
ALLOWED_EMPLOYMENT_STATUS = frozenset({"active", "inactive", "exited"})


def _clean(value: str | None) -> str | None:
    """空串统一成 ``None``，避免 ``""`` 污染外键列。"""
    text = (value or "").strip()
    return text or None


def _row_error(stats: dict, row_num: int, message: str) -> None:
    stats["errors"] += 1
    stats["error_details"].append(f"第 {row_num} 行：{message}")


@router.post("/employees-csv")
def import_employees_csv(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
):
    """批量导入员工数据（CSV 格式）。

    CSV 格式要求（表头）：
        - id: 员工 ID（唯一）
        - name: 员工名称
        - email: 邮箱
        - department_id: 部门 ID（必须是已存在的部门）
        - position: 职位
        - manager_id: 直属主管 ID（可选，必须已存在且不能是自己）
        - employment_status: 在职状态（active/inactive/exited，默认 active）

    示例 CSV:
        id,name,email,department_id,position,manager_id,employment_status
        emp001,张三,zhang@company.com,dept001,经理,emp000,active
        emp002,李四,li@company.com,dept001,员工,emp001,active

    Returns:
        导入统计信息
    """
    # ⚠️ 必须在 try 之前：否则 403 会被下面的 except 吞成 200 + code=500。
    require_employee_admin(db, current_user)

    try:
        content = file.file.read().decode("utf-8")
        reader = csv.DictReader(io.StringIO(content))

        if not reader.fieldnames:
            return {
                "code": 400,
                "message": "CSV 文件为空或格式错误",
            }

        stats = {
            "total": 0,
            "imported": 0,
            "updated": 0,
            "errors": 0,
            "error_details": [],
        }

        # 合法引用集合：一次性读出，避免每行一次全表查询。
        department_ids = set(db.execute(select(Department.id)).scalars().all())
        employee_ids = set(db.execute(select(Employee.id)).scalars().all())

        for row_num, row in enumerate(reader, start=2):  # 从第 2 行开始（跳过表头）
            try:
                emp_id = _clean(row.get("id"))
                if not emp_id:
                    _row_error(stats, row_num, "ID 缺失")
                    continue

                name = _clean(row.get("name"))
                if not name:
                    _row_error(stats, row_num, "姓名缺失")
                    continue

                department_id = _clean(row.get("department_id"))
                if department_id and department_id not in department_ids:
                    _row_error(stats, row_num, f"部门不存在：{department_id}")
                    continue

                manager_id = _clean(row.get("manager_id"))
                if manager_id:
                    if manager_id == emp_id:
                        _row_error(stats, row_num, "直属主管不能是自己")
                        continue
                    if manager_id not in employee_ids:
                        _row_error(stats, row_num, f"直属主管不存在：{manager_id}")
                        continue

                employment_status = _clean(row.get("employment_status")) or "active"
                if employment_status not in ALLOWED_EMPLOYMENT_STATUS:
                    _row_error(
                        stats,
                        row_num,
                        f"在职状态非法：{employment_status}"
                        f"（允许 {'/'.join(sorted(ALLOWED_EMPLOYMENT_STATUS))}）",
                    )
                    continue

                emp = db.get(Employee, emp_id)
                if emp:
                    stats["updated"] += 1
                else:
                    emp = Employee(id=emp_id)
                    db.add(emp)
                    stats["imported"] += 1

                emp.name = name
                emp.email = _clean(row.get("email"))
                emp.department_id = department_id
                emp.position = _clean(row.get("position"))
                emp.manager_id = manager_id
                emp.employment_status = employment_status

                # 同一份 CSV 里后面行可以引用本行新建的人（先主管后下属）。
                employee_ids.add(emp_id)
                stats["total"] += 1

            except Exception as exc:  # noqa: BLE001 - 单行失败不拖垮整批
                _row_error(stats, row_num, "写入失败")
                logger.warning(
                    "导入员工单行失败 row=%s error=%s", row_num, safe_exception_text(exc)
                )

        db.commit()

        return {
            "code": 0,
            "message": "员工导入完成",
            "data": stats,
        }

    except Exception as exc:  # noqa: BLE001 - 统一转成通用错误码
        db.rollback()
        logger.warning("员工导入失败 error=%s", safe_exception_text(exc))
        return {
            "code": 500,
            "message": "导入失败：请检查文件编码与格式后重试",
        }


@router.post("/departments-csv")
def import_departments_csv(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
):
    """批量导入部门数据（CSV 格式）。

    CSV 格式要求（表头）：
        - id: 部门 ID（唯一）
        - name: 部门名称
        - parent_id: 父部门 ID（可选，必须已存在且不能是自己）
        - leader_id: 部门主管 ID（可选，必须已存在）
        - active: 是否活跃（true/false，默认 true）

    ⚠️ 组织架构的**权威来源是飞书通讯录**；本端点只用于本地/试点补录，
    因此同样要求 ``MANAGE_EMPLOYEES``，并拒绝悬空引用。

    Returns:
        导入统计信息
    """
    require_employee_admin(db, current_user)

    try:
        content = file.file.read().decode("utf-8")
        reader = csv.DictReader(io.StringIO(content))

        if not reader.fieldnames:
            return {
                "code": 400,
                "message": "CSV 文件为空或格式错误",
            }

        stats = {
            "total": 0,
            "imported": 0,
            "updated": 0,
            "errors": 0,
            "error_details": [],
        }

        department_ids = set(db.execute(select(Department.id)).scalars().all())
        employee_ids = set(db.execute(select(Employee.id)).scalars().all())

        for row_num, row in enumerate(reader, start=2):
            try:
                dept_id = _clean(row.get("id"))
                if not dept_id:
                    _row_error(stats, row_num, "ID 缺失")
                    continue

                name = _clean(row.get("name"))
                if not name:
                    _row_error(stats, row_num, "部门名称缺失")
                    continue

                parent_id = _clean(row.get("parent_id"))
                if parent_id:
                    if parent_id == dept_id:
                        _row_error(stats, row_num, "父部门不能是自己")
                        continue
                    if parent_id not in department_ids:
                        _row_error(stats, row_num, f"父部门不存在：{parent_id}")
                        continue

                leader_id = _clean(row.get("leader_id"))
                if leader_id and leader_id not in employee_ids:
                    _row_error(stats, row_num, f"负责人不存在：{leader_id}")
                    continue

                dept = db.get(Department, dept_id)
                if dept:
                    stats["updated"] += 1
                else:
                    dept = Department(id=dept_id)
                    db.add(dept)
                    stats["imported"] += 1

                dept.name = name
                dept.parent_id = parent_id
                dept.leader_id = leader_id

                active_str = (row.get("active") or "true").strip().lower()
                dept.active = active_str in ("true", "1", "yes")

                department_ids.add(dept_id)
                stats["total"] += 1

            except Exception as exc:  # noqa: BLE001 - 单行失败不拖垮整批
                _row_error(stats, row_num, "写入失败")
                logger.warning(
                    "导入部门单行失败 row=%s error=%s", row_num, safe_exception_text(exc)
                )

        db.commit()

        return {
            "code": 0,
            "message": "部门导入完成",
            "data": stats,
        }

    except Exception as exc:  # noqa: BLE001 - 统一转成通用错误码
        db.rollback()
        logger.warning("部门导入失败 error=%s", safe_exception_text(exc))
        return {
            "code": 500,
            "message": "导入失败：请检查文件编码与格式后重试",
        }
