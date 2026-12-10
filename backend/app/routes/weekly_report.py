"""员工/主管周报 API（2026-12-09）。

主管每周提交一次周报，两种形态：

- **文字版**：四段（本周完成 / 关键数据 / 下周计划 / 问题与需要支持）；
- **表格版**：一行一件事 + 「本周关键数据」区。

指标与额外列**全部来自部门配置**（``weekly_report_metric`` /
``weekly_report_dept_config``），这里不写死任何指标名。

口径
----
1. 谁能填：本部门负责人（``Department.leader_id``）、HR、管理员；
2. 同一部门同一周同一人只有一份（可反复保存草稿，提交后仍可修正重交）；
3. 提交时的指标名/目标/单位**快照**进 ``weekly_report_metric_value``，
   之后管理员改配置不影响这一期；
4. 表格版行里的额外列存 JSON（键 = 配置里的额外列名）。
"""

from __future__ import annotations

import logging
import re
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.db import get_db
from ..dependencies import get_current_user
from ..domain.models import Department, Employee
from ..domain.weekly_report_models import (
    REPORT_TYPE_DEPARTMENT,
    REPORT_TYPE_EMPLOYEE,
    WeeklyReport,
    WeeklyReportItem,
    WeeklyReportMetricValue,
)
from ..services import weekly_report_store
from ..services.access_control import build_access_context
from ..services.weekly_report_config import (
    has_weekly_report_manage,
    serialize_effective_config,
    week_key_for,
)
from ..services.weekly_report_eligibility import eligible_employees

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/weekly-reports", tags=["weekly-reports"])

WEEK_KEY_RE = re.compile(r"^\d{4}-W\d{2}$")

FORM_TEXT = "text"
FORM_SHEET = "sheet"
STATUS_DRAFT = "DRAFT"
STATUS_SUBMITTED = "SUBMITTED"


# ─────────────────────────────────────────────────────────────────────────
# 请求模型
# ─────────────────────────────────────────────────────────────────────────


class MetricValueInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    metric_key: str = Field(alias="metricKey", min_length=1, max_length=64)
    actual: str = Field(default="", max_length=64)
    mom: str = Field(default="", max_length=32)
    note: str = Field(default="", max_length=2000)


class ItemInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    title: str = Field(default="", max_length=2000)
    owner: str = Field(default="", max_length=64)
    planned_date: str = Field(default="", alias="plannedDate", max_length=64)
    progress: str = Field(default="", max_length=4000)
    completion: str = Field(default="", max_length=16)
    deliverable: str = Field(default="", max_length=4000)
    next_plan: str = Field(default="", alias="nextPlan", max_length=4000)
    risk: str = Field(default="", max_length=2000)
    extra: dict[str, str] = Field(default_factory=dict)

    @field_validator("completion")
    @classmethod
    def _completion_range(cls, value: str) -> str:
        text = (value or "").strip().rstrip("%")
        if not text:
            return ""
        try:
            number = float(text)
        except ValueError as exc:  # pragma: no cover - 交给接口层报错
            raise ValueError("完成度必须是 0-100 的数字") from exc
        if number < 0 or number > 100:
            raise ValueError("完成度必须是 0-100 的数字")
        return text


MAX_TEXT_SECTIONS = 16
MAX_TEXT_SECTION_CHARS = 8000
MAX_MULTI_OPTIONS = 30


class ReportSaveRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    week_key: str = Field(alias="weekKey")
    form_type: str = Field(default=FORM_TEXT, alias="formType")
    #: 文字版：{"字段 key": 文本 或 选项数组}。字段由后台模板决定
    #: （通用字段 + 部门字段），这里不写死字段名。
    text_content: dict[str, Any] = Field(default_factory=dict, alias="textContent")
    metrics: list[MetricValueInput] = Field(default_factory=list)
    items: list[ItemInput] = Field(default_factory=list)
    submit: bool = False

    @field_validator("text_content")
    @classmethod
    def _text_content_shape(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(value) > MAX_TEXT_SECTIONS:
            raise ValueError(f"文字版最多 {MAX_TEXT_SECTIONS} 个字段")
        cleaned: dict[str, Any] = {}
        for key, raw in value.items():
            if len(key) > 64:
                raise ValueError("字段 key 过长")
            if isinstance(raw, list):
                if len(raw) > MAX_MULTI_OPTIONS:
                    raise ValueError(f"多选最多 {MAX_MULTI_OPTIONS} 项")
                items: list[str] = []
                for option in raw:
                    text = str(option)
                    if len(text) > 200:
                        raise ValueError("选项值过长")
                    items.append(text)
                cleaned[key] = items
                continue
            text = "" if raw is None else str(raw)
            if len(text) > MAX_TEXT_SECTION_CHARS:
                raise ValueError(f"单段最多 {MAX_TEXT_SECTION_CHARS} 字")
            cleaned[key] = text
        return cleaned

    @field_validator("week_key")
    @classmethod
    def _week_key_format(cls, value: str) -> str:
        if not WEEK_KEY_RE.match(value or ""):
            raise ValueError("weekKey 格式应为 YYYY-Www，例如 2026-W50")
        return value

    @field_validator("form_type")
    @classmethod
    def _form_type_known(cls, value: str) -> str:
        if value not in (FORM_TEXT, FORM_SHEET):
            raise ValueError("formType 只能是 text 或 sheet")
        return value


# ─────────────────────────────────────────────────────────────────────────
# 权限
# ─────────────────────────────────────────────────────────────────────────


def _is_dept_leader(db: Session, user: Employee) -> bool:
    department_id = getattr(user, "department_id", None)
    if not department_id:
        return False
    department = db.get(Department, department_id)
    return department is not None and department.leader_id == user.id


def _can_submit(db: Session, user: Employee) -> bool:
    if has_weekly_report_manage(db, user):
        return True
    context = build_access_context(db, user)
    return "department_leader" in context.roles or _is_dept_leader(db, user)


def _require_submitter(db: Session, user: Employee) -> None:
    if _can_submit(db, user):
        return
    raise HTTPException(status_code=403, detail="只有部门负责人可提交本部门周报")


def _require_reader(db: Session, user: Employee) -> None:
    """读汇总：HR / 管理员 / 部门负责人（只看自己部门）。"""
    if has_weekly_report_manage(db, user):
        return
    context = build_access_context(db, user)
    if "department_leader" in context.roles or _is_dept_leader(db, user):
        return
    raise HTTPException(status_code=403, detail="无权查看周报汇总")


# ─────────────────────────────────────────────────────────────────────────
# 序列化
# ─────────────────────────────────────────────────────────────────────────


def _serialize_report(db: Session, report: WeeklyReport) -> dict[str, Any]:
    values = list(
        db.scalars(
            select(WeeklyReportMetricValue)
            .where(WeeklyReportMetricValue.report_id == report.id)
            .order_by(WeeklyReportMetricValue.sort_order, WeeklyReportMetricValue.id)
        ).all()
    )
    items = list(
        db.scalars(
            select(WeeklyReportItem)
            .where(WeeklyReportItem.report_id == report.id)
            .order_by(WeeklyReportItem.sort_order, WeeklyReportItem.id)
        ).all()
    )
    reporter = db.get(Employee, report.reporter_id)
    return {
        "id": report.id,
        "departmentId": report.department_id,
        "reporterId": report.reporter_id,
        "reporterName": reporter.name if reporter else "",
        "weekKey": report.week_key,
        "formType": report.form_type,
        "status": report.status,
        "textContent": report.text_content or {},
        # 提交时的字段模板快照：管理员之后改模板/删字段，这期仍按当时的标题展示
        "templateSnapshot": report.template_snapshot or [],
        "submittedAt": report.submitted_at.isoformat() if report.submitted_at else None,
        "updatedAt": report.updated_at.isoformat() if report.updated_at else None,
        "metrics": [
            {
                "metricKey": v.metric_key,
                "name": v.metric_name,
                "target": v.target,
                "unit": v.unit,
                "actual": v.actual,
                "mom": v.mom,
                "note": v.note,
            }
            for v in values
        ],
        "items": [
            {
                "seq": i.seq,
                "title": i.title,
                "owner": i.owner,
                "plannedDate": i.planned_date,
                "progress": i.progress,
                "completion": i.completion,
                "deliverable": i.deliverable,
                "nextPlan": i.next_plan,
                "risk": i.risk,
                "extra": i.extra or {},
            }
            for i in items
        ],
    }


def _find_report(
    db: Session,
    department_id: str,
    week_key: str,
    reporter_id: str,
    report_type: str = REPORT_TYPE_DEPARTMENT,
) -> WeeklyReport | None:
    return weekly_report_store.find_report(
        db, department_id, week_key, reporter_id, report_type=report_type
    )


def _validate_submit(payload: ReportSaveRequest, config: dict) -> None:
    """提交前校验 —— 字段以**已发布模板**为准。

    两种形态**二选一**（2026-12-09 用户口径：主管用 Excel 表格或文字汇报，
    看他自己喜欢哪种）：``formType`` 是主管这次选的形态，按其校验；另一种形态
    已填的数据仍会原样保留，切回去还在。

    ⚠️ 校验实现在 ``services/weekly_report_store`` —— 飞书端共用同一套，
    两处各写一份迟早分叉。
    """
    metrics = [metric.model_dump() for metric in payload.metrics]
    items = [item.model_dump() for item in payload.items]
    try:
        if payload.form_type == FORM_TEXT:
            weekly_report_store.validate_text_submission(
                payload.text_content, metrics, config.get("fields") or []
            )
            return
        weekly_report_store.validate_sheet_submission(metrics, items)
    except weekly_report_store.WeeklyReportValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ─────────────────────────────────────────────────────────────────────────
# 端点
# ─────────────────────────────────────────────────────────────────────────


@router.get("/my")
def get_my_week(
    week_key: str | None = Query(None, alias="weekKey"),
    db: Session = Depends(get_db),
    user: Employee = Depends(get_current_user),
) -> dict[str, Any]:
    """主管端首屏：本部门配置 + 本周已有草稿/已交周报。"""
    _require_submitter(db, user)
    department_id = user.department_id
    if not department_id:
        raise HTTPException(status_code=400, detail="当前账号未归属部门")
    department = db.get(Department, department_id)
    if department is None:
        raise HTTPException(status_code=404, detail="部门不存在")

    week_key = week_key or week_key_for(date.today())
    if not WEEK_KEY_RE.match(week_key):
        raise HTTPException(status_code=400, detail="weekKey 格式应为 YYYY-Www")

    # 只读**已发布**快照：管理员改了草稿没点发布，主管端看到的仍是上一版
    config = serialize_effective_config(db, department)
    config["metrics"] = [m for m in config["metrics"] if m["active"]]
    report = _find_report(
        db,
        department.id,
        week_key,
        user.id,
        report_type=REPORT_TYPE_DEPARTMENT,
    )
    return {
        "weekKey": week_key,
        "config": config,
        "report": _serialize_report(db, report) if report else None,
    }


@router.put("/my")
def save_my_week(
    payload: ReportSaveRequest,
    db: Session = Depends(get_db),
    user: Employee = Depends(get_current_user),
) -> dict[str, Any]:
    """保存草稿或提交（``submit=true``）。"""
    _require_submitter(db, user)
    department_id = user.department_id
    if not department_id:
        raise HTTPException(status_code=400, detail="当前账号未归属部门")
    department = db.get(Department, department_id)
    if department is None:
        raise HTTPException(status_code=404, detail="部门不存在")
    config = serialize_effective_config(db, department)
    config["metrics"] = [m for m in config["metrics"] if m["active"]]
    if payload.submit:
        if not config["published"]:
            raise HTTPException(
                status_code=400,
                detail="本部门周报模板尚未发布，请联系 HR 或管理员发布后再提交",
            )
        _validate_submit(payload, config)

    report = weekly_report_store.save_report(
        db,
        department_id=department_id,
        reporter_id=user.id,
        week_key=payload.week_key,
        form_type=payload.form_type,
        text_content=payload.text_content,
        metrics=[metric.model_dump() for metric in payload.metrics],
        items=[item.model_dump() for item in payload.items],
        submit=payload.submit,
        config=config,
        report_type=REPORT_TYPE_DEPARTMENT,
    )
    return {"item": _serialize_report(db, report)}


@router.get("/summary")
def weekly_report_summary(
    week_key: str | None = Query(None, alias="weekKey"),
    db: Session = Depends(get_db),
    user: Employee = Depends(get_current_user),
) -> dict[str, Any]:
    """上级汇总：部门交没交、需协调事项、关键数据。"""
    _require_reader(db, user)
    week_key = week_key or week_key_for(date.today())
    if not WEEK_KEY_RE.match(week_key):
        raise HTTPException(status_code=400, detail="weekKey 格式应为 YYYY-Www")

    manage = has_weekly_report_manage(db, user)
    departments = list(
        db.scalars(
            select(Department).where(Department.active.is_(True)).order_by(Department.name)
        ).all()
    )
    if not manage:
        # 主管看的是**自己管辖的部门**（`Department.leader_id`），不是主部门：
        # 一人可同时负责多个部门，主部门只是人事归属。
        departments = [d for d in departments if d.leader_id == user.id]

    items = []
    for department in departments:
        # 汇总只看主管周报；员工周报（report_type=employee）由 overview 单独统计
        reports = list(
            db.scalars(
                select(WeeklyReport).where(
                    WeeklyReport.report_type == REPORT_TYPE_DEPARTMENT,
                    WeeklyReport.department_id == department.id,
                    WeeklyReport.week_key == week_key,
                )
            ).all()
        )
        submitted = [r for r in reports if r.status == STATUS_SUBMITTED]
        risks: list[str] = []
        for report in submitted:
            rows = db.scalars(
                select(WeeklyReportItem).where(WeeklyReportItem.report_id == report.id)
            ).all()
            risks.extend(
                f"{department.name}：{row.risk}" for row in rows if row.risk.strip()
            )
        items.append(
            {
                "departmentId": department.id,
                "departmentName": department.name,
                "submitted": bool(submitted),
                "reporterName": db.get(Employee, submitted[0].reporter_id).name
                if submitted and db.get(Employee, submitted[0].reporter_id)
                else "",
                "submittedAt": submitted[0].submitted_at.isoformat()
                if submitted and submitted[0].submitted_at
                else None,
                "formType": submitted[0].form_type if submitted else "",
                "reportId": submitted[0].id if submitted else None,
                "risks": risks,
            }
        )
    return {
        "weekKey": week_key,
        "items": items,
        "submittedCount": sum(1 for i in items if i["submitted"]),
        "totalCount": len(items),
    }


def _leader_report_view(
    db: Session, department_id: str, week_key: str
) -> dict[str, Any]:
    """该部门本周最新一条**已提交**的主管周报（只看 department 类型）。"""
    report = db.scalars(
        select(WeeklyReport)
        .where(
            WeeklyReport.report_type == REPORT_TYPE_DEPARTMENT,
            WeeklyReport.department_id == department_id,
            WeeklyReport.week_key == week_key,
            WeeklyReport.status == STATUS_SUBMITTED,
        )
        .order_by(WeeklyReport.submitted_at.desc(), WeeklyReport.updated_at.desc())
        .limit(1)
    ).first()
    if report is None:
        return {
            "submitted": False,
            "reporterName": None,
            "submittedAt": None,
            "riskCount": 0,
            "reportId": None,
        }
    reporter = db.get(Employee, report.reporter_id)
    risks = db.scalars(
        select(WeeklyReportItem.risk).where(WeeklyReportItem.report_id == report.id)
    ).all()
    return {
        "submitted": True,
        "reporterName": reporter.name if reporter else None,
        "submittedAt": report.submitted_at.isoformat()
        if report.submitted_at
        else None,
        "riskCount": sum(1 for risk in risks if (risk or "").strip()),
        "reportId": report.id,
    }


def _employee_report_view(
    db: Session,
    department: Department,
    week_key: str,
) -> dict[str, Any]:
    """本部门员工周报已交 / 未交名单（只统计有资格填报的人）。"""
    eligible = eligible_employees(db, department.id)
    eligible_ids = {employee.id for employee in eligible}

    reports = list(
        db.scalars(
            select(WeeklyReport).where(
                WeeklyReport.report_type == REPORT_TYPE_EMPLOYEE,
                WeeklyReport.department_id == department.id,
                WeeklyReport.week_key == week_key,
            )
        ).all()
    )
    # 非填报人（如主管/HR）历史遗留的 employee 报告不混入统计
    reports = [report for report in reports if report.reporter_id in eligible_ids]

    submitted_ids = {
        report.reporter_id
        for report in reports
        if report.status == STATUS_SUBMITTED
    }
    name_by_id = {employee.id: employee.name for employee in eligible}
    report_items = [
        {
            "employeeId": report.reporter_id,
            "name": name_by_id.get(report.reporter_id, ""),
            "status": report.status,
            "submittedAt": report.submitted_at.isoformat()
            if report.submitted_at
            else None,
            "reportId": report.id,
            "formType": report.form_type,
        }
        for report in reports
    ]
    report_items.sort(key=lambda item: (item["name"], item["employeeId"]))
    pending = [
        employee for employee in eligible if employee.id not in submitted_ids
    ]
    return {
        "total": len(eligible),
        "submitted": len(submitted_ids),
        "pending": len(pending),
        "reports": report_items,
        "pendingEmployees": [
            {"employeeId": employee.id, "name": employee.name}
            for employee in pending
        ],
    }


@router.get("/overview")
def weekly_report_overview(
    week_key: str | None = Query(None, alias="weekKey"),
    db: Session = Depends(get_db),
    user: Employee = Depends(get_current_user),
) -> dict[str, Any]:
    """汇总页：各部门主管交没交 + 员工周报已交/未交名单。

    权限沿用 ``_require_reader``：HR / 管理员看全公司，部门主管只看
    ``Department.leader_id == user.id`` 的部门，其余 403。
    """
    _require_reader(db, user)
    week_key = week_key or week_key_for(date.today())
    if not WEEK_KEY_RE.match(week_key):
        raise HTTPException(status_code=400, detail="weekKey 格式应为 YYYY-Www")

    departments_query = (
        select(Department)
        .where(Department.active.is_(True))
        .order_by(Department.name, Department.id)
    )
    if not has_weekly_report_manage(db, user):
        departments_query = departments_query.where(
            Department.leader_id == user.id
        )
    departments = list(db.scalars(departments_query).all())

    return {
        "weekKey": week_key,
        "departments": [
            {
                "departmentId": department.id,
                "departmentName": department.name,
                "leaderReport": _leader_report_view(db, department.id, week_key),
                "employeeReports": _employee_report_view(db, department, week_key),
            }
            for department in departments
        ],
    }


@router.get("/{report_id}")
def get_report(
    report_id: str,
    db: Session = Depends(get_db),
    user: Employee = Depends(get_current_user),
) -> dict[str, Any]:
    """读一期周报详情。部门负责人可读本部门，HR/管理员可读全部。

    ⚠️ 主管周报与员工周报共用这张表：这里只按 **部门 / 汇报人** 判权，
    不按 ``report_type`` 猜权限 —— 别的部门主管、同部门普通同事即使拿到
    员工报告 id 也读不到；员工本人（``reporter_id``）可读自己的报告。
    """
    report = db.get(WeeklyReport, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="周报不存在")
    if not has_weekly_report_manage(db, user):
        # 主管可读**自己管辖部门**的报告（可能不止主部门）；汇报人可读自己的。
        led = db.scalar(
            select(Department.id).where(
                Department.id == report.department_id,
                Department.leader_id == user.id,
            )
        )
        if led is None and report.reporter_id != user.id:
            raise HTTPException(status_code=403, detail="无权查看该周报")
    return {"item": _serialize_report(db, report)}
