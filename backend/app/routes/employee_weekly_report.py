"""员工周报 API（2026-12-10）。

员工本人填报自己的周报，与主管周报（``/v1/weekly-reports``）共用
``weekly_report*`` 表，用 ``report_type=employee`` 隔离：

- 一个员工一周一份，只能读写 ``reporter_id == 当前用户`` 的报告；
- 模板来自**员工模板**（``report_type=employee``）的已发布快照，
  未发布时提交返回 400（草稿仍可先存）；
- 部门负责人 / HR / 管理员走主管端，不进员工端（见
  ``services/weekly_report_eligibility``）。

请求/响应模型与主管端同形，直接复用，避免两边字段名漂移。
"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.db import get_db
from ..dependencies import get_current_user
from ..domain.models import Department, Employee
from ..domain.weekly_report_models import REPORT_TYPE_EMPLOYEE, WeeklyReport
from ..services import weekly_report_store
from ..services.weekly_report_config import (
    serialize_effective_config,
    week_key_for,
)
from ..services.weekly_report_eligibility import is_employee_reporter
from .weekly_report import (
    WEEK_KEY_RE,
    ReportSaveRequest,
    _serialize_report,
    _validate_submit,
)

router = APIRouter(
    prefix="/v1/employee/weekly-reports", tags=["employee-weekly-reports"]
)

#: 历史列表一次最多返回的周数（一年）。
MAX_HISTORY_LIMIT = 52


def _require_employee_reporter(db: Session, user: Employee) -> None:
    if is_employee_reporter(db, user):
        return
    raise HTTPException(status_code=403, detail="只有员工本人可以填报员工周报")


def _current_department(db: Session, user: Employee) -> Department:
    """资格判定已保证有部门；这里兜底处理并发/脏数据。"""
    department_id = user.department_id
    department = db.get(Department, department_id) if department_id else None
    if department is None:
        raise HTTPException(status_code=404, detail="部门不存在")
    return department


def _effective_employee_config(db: Session, department: Department) -> dict:
    config = serialize_effective_config(
        db, department, report_type=REPORT_TYPE_EMPLOYEE
    )
    config["metrics"] = [m for m in config["metrics"] if m["active"]]
    return config


@router.get("/my")
def get_my_week(
    week_key: str | None = Query(None, alias="weekKey"),
    db: Session = Depends(get_db),
    user: Employee = Depends(get_current_user),
) -> dict[str, Any]:
    """员工首屏：本部门员工模板 + 本周自己的报告。"""
    _require_employee_reporter(db, user)
    department = _current_department(db, user)

    week_key = week_key or week_key_for(date.today())
    if not WEEK_KEY_RE.match(week_key):
        raise HTTPException(status_code=400, detail="weekKey 格式应为 YYYY-Www")

    report = weekly_report_store.find_report(
        db,
        department.id,
        week_key,
        user.id,
        report_type=REPORT_TYPE_EMPLOYEE,
    )
    return {
        "weekKey": week_key,
        "config": _effective_employee_config(db, department),
        "report": _serialize_report(db, report) if report else None,
    }


@router.put("/my")
def save_my_week(
    payload: ReportSaveRequest,
    db: Session = Depends(get_db),
    user: Employee = Depends(get_current_user),
) -> dict[str, Any]:
    """保存草稿或提交（``submit=true``）；只能写自己的报告。"""
    _require_employee_reporter(db, user)
    department = _current_department(db, user)
    config = _effective_employee_config(db, department)

    if payload.submit:
        if not config["published"]:
            raise HTTPException(
                status_code=400,
                detail="本部门员工周报模板尚未发布，请联系部门负责人发布后再提交",
            )
        _validate_submit(payload, config)

    report = weekly_report_store.save_report(
        db,
        department_id=department.id,
        reporter_id=user.id,
        week_key=payload.week_key,
        form_type=payload.form_type,
        text_content=payload.text_content,
        metrics=[metric.model_dump() for metric in payload.metrics],
        items=[item.model_dump() for item in payload.items],
        submit=payload.submit,
        config=config,
        report_type=REPORT_TYPE_EMPLOYEE,
    )
    return {"item": _serialize_report(db, report)}


@router.get("/history")
def list_my_history(
    limit: int = Query(12, ge=1, le=MAX_HISTORY_LIMIT),
    db: Session = Depends(get_db),
    user: Employee = Depends(get_current_user),
) -> dict[str, Any]:
    """本人员工周报历史，按周倒序。"""
    _require_employee_reporter(db, user)
    reports = list(
        db.scalars(
            select(WeeklyReport)
            .where(
                WeeklyReport.reporter_id == user.id,
                WeeklyReport.report_type == REPORT_TYPE_EMPLOYEE,
            )
            .order_by(WeeklyReport.week_key.desc(), WeeklyReport.created_at.desc())
            .limit(limit)
        ).all()
    )
    return {
        "items": [
            {
                "reportId": report.id,
                "weekKey": report.week_key,
                "status": report.status,
                "submittedAt": report.submitted_at.isoformat()
                if report.submitted_at
                else None,
                "formType": report.form_type,
            }
            for report in reports
        ]
    }


@router.get("/{report_id}")
def get_my_report(
    report_id: str,
    db: Session = Depends(get_db),
    user: Employee = Depends(get_current_user),
) -> dict[str, Any]:
    """读自己的员工周报详情；别人的一律 403。"""
    _require_employee_reporter(db, user)
    report = db.get(WeeklyReport, report_id)
    # 非员工周报不出现在员工端（避免经 id 读到主管周报）
    if report is None or report.report_type != REPORT_TYPE_EMPLOYEE:
        raise HTTPException(status_code=404, detail="周报不存在")
    if report.reporter_id != user.id:
        raise HTTPException(status_code=403, detail="无权查看该周报")
    return {"item": _serialize_report(db, report)}
