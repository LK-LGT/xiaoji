"""考勤域 API —— 阶段二（考勤与证据域）。

接口清单：
- POST /v1/attendance/sync            触发飞书考勤同步（HR / 管理员）
- GET  /v1/attendance/summary         某员工的周期考勤统计
- GET  /v1/attendance/records         原始打卡记录明细
- GET  /v1/attendance/anomalies       六类异常证据（主管评分页视图）
- GET  /v1/attendance/adjustment      考勤调整分建议（仅供参考，需人工确认）
- GET  /v1/attendance/visible-records 工作台考勤明细（按角色限定可见范围）

红线：考勤相关接口只产出 reference_only 证据与**建议**，
任何接口都不会把考勤数据写进 MetricValue 算分集。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...core.config import settings
from ...core.db import get_db
from ...dependencies import get_current_user
from ...domain.enums import AttendanceAnomalyType, EvidenceUsage
from ...domain.models import (
    AttendanceRecord,
    Department,
    Employee,
)
from ...exceptions import PermissionDenied, RecordNotFound
from ...services import (
    attendance_evidence,
    attendance_management,
    attendance_stats,
    evidence_service,
)
from ...services.access_control import (
    AccessContext,
    PermissionAction,
    build_access_context,
    can_access_employee,
)
from ...services.attendance_sync import AttendanceSyncService
from ...services.attendance_visibility import (
    can_view_all_attendance,
    visible_employee_ids,
)
from ...services.feishu_client import FeishuClient, FeishuError

router = APIRouter(prefix="/v1/attendance", tags=["attendance"])


# ---------------------------------------------------------------------------
# 请求模型
# ---------------------------------------------------------------------------


class AttendanceSyncRequest(BaseModel):
    """考勤同步请求。"""

    start_date: str = Field(..., description="起始日期 YYYY-MM-DD")
    end_date: str = Field(..., description="结束日期 YYYY-MM-DD")
    employee_ids: list[str] | None = Field(
        default=None, description="指定员工；为空则同步全部在职员工"
    )
    limit: int | None = Field(default=None, ge=1, description="最多同步人数（调试用）")
    generate_evidence: bool = Field(
        default=True, description="是否同步生成 reference_only 证据"
    )
    need_overtime_result: bool = Field(default=True, description="是否拉取加班班段")


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def _parse_date(value: str, field_name: str) -> date:
    """解析 YYYY-MM-DD 日期；格式非法时返回 400 而不是 500。"""
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"{field_name} 必须是 YYYY-MM-DD 格式：{value}",
        ) from exc


def _build_client() -> FeishuClient:
    return FeishuClient(
        app_id=settings.feishu_app_id,
        app_secret=settings.feishu_app_secret,
        tenant_id=settings.feishu_tenant_id,
    )


def _require_sync_permission(db: Session, current_user: Employee) -> None:
    context = build_access_context(db, current_user)
    if not context.has_permission(PermissionAction.SYNC_ATTENDANCE):
        raise PermissionDenied(
            user_id=current_user.id,
            action="sync_attendance",
            resource="attendance synchronization",
        )


def _require_management_permission(db: Session, current_user: Employee) -> None:
    """【考勤管理】板块接口权限：仅人事部（hr）与系统管理员（admin）。"""
    context = build_access_context(db, current_user)
    if not context.has_permission(PermissionAction.VIEW_ATTENDANCE_MANAGEMENT):
        raise PermissionDenied(
            user_id=current_user.id,
            action="view_attendance_management",
            resource="attendance management dashboard",
        )


def _require_employee_access(
    db: Session, current_user: Employee, target_employee_id: str
) -> None:
    """校验当前用户能否查看目标员工的考勤数据。"""
    if target_employee_id == current_user.id:
        return
    context = build_access_context(db, current_user)
    if context.has_permission(PermissionAction.VIEW_ALL_SCORES):
        return
    target = db.query(Employee).filter_by(id=target_employee_id).first()
    if target is None:
        raise RecordNotFound("Employee", target_employee_id)
    if not can_access_employee(context, target, db):
        raise PermissionDenied(
            user_id=current_user.id,
            action="view_attendance",
            resource=f"employee:{target_employee_id}",
        )


def _visible_employee_ids(
    db: Session,
    current_user: Employee,
    context: AccessContext,
    *,
    can_view_all: bool,
) -> set[str]:
    """计算当前用户在考勤明细里**可见的员工范围**。

    口径集中在 ``services.attendance_visibility``，飞书端考勤查询共用同一套。
    """
    return visible_employee_ids(
        db, current_user, context, can_view_all=can_view_all
    )


_SCOPE_LABELS = {
    "self": "仅本人",
    "team": "我的下属",
    "all": "全部员工",
}


# ---------------------------------------------------------------------------
# 接口
# ---------------------------------------------------------------------------


@router.post("/sync")
def sync_attendance(
    req: AttendanceSyncRequest,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """从飞书同步考勤数据。

    幂等：重复同步同一区间不会产生重复记录，也不会重复累加证据。
    """
    _require_sync_permission(db, current_user)

    start_date = _parse_date(req.start_date, "start_date")
    end_date = _parse_date(req.end_date, "end_date")
    if end_date < start_date:
        raise HTTPException(status_code=400, detail="end_date 不能早于 start_date")

    client = _build_client()
    try:
        service = AttendanceSyncService(db, client)
        report = service.sync(
            start_date,
            end_date,
            employee_ids=req.employee_ids,
            limit=req.limit,
            generate_evidence=req.generate_evidence,
            need_overtime_result=req.need_overtime_result,
        )
        db.commit()
    except FeishuError as exc:
        db.rollback()
        raise HTTPException(
            status_code=502, detail=f"飞书考勤同步失败：{exc.message}"
        ) from exc
    finally:
        client.close()

    return {"code": 0, "data": report.as_dict()}


@router.get("/management/dashboard")
def get_attendance_management_dashboard(
    date: str | None = Query(default=None, description="日期 YYYY-MM-DD，默认今天"),
    department_id: str | None = Query(default=None, description="按部门筛选"),
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """【考勤管理】独立板块数据面板（仅 HR / 系统管理员）。

    数据来自已有考勤同步写入的 ``attendance_record``，统计口径沿用现有
    出勤逻辑。非 hr / admin 直接访问一律 403。
    """
    _require_management_permission(db, current_user)
    target_date = (
        _parse_date(date, "date") if date else datetime.now().astimezone().date()
    )
    data = attendance_management.build_management_dashboard(
        db, target_date, department_id=department_id
    )
    return {"code": 0, "data": data}


@router.get("/summary")
def get_attendance_summary(
    employee_id: str = Query(..., description="员工 ID"),
    start_date: str = Query(..., description="起始日期 YYYY-MM-DD"),
    end_date: str = Query(..., description="结束日期 YYYY-MM-DD"),
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """某员工在日期区间的考勤统计（六类异常次数 + 异常天数）。"""
    _require_employee_access(db, current_user, employee_id)
    start = _parse_date(start_date, "start_date")
    end = _parse_date(end_date, "end_date")

    service = attendance_stats.AttendanceStatisticsService(db)
    summary = service.summarize(employee_id, start, end)
    return {"code": 0, "data": summary.as_dict()}


@router.get("/records")
def list_attendance_records(
    employee_id: str = Query(..., description="员工 ID"),
    start_date: str = Query(..., description="起始日期 YYYY-MM-DD"),
    end_date: str = Query(..., description="结束日期 YYYY-MM-DD"),
    limit: int = Query(default=200, ge=1, le=1000),
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """原始打卡记录明细（含班次、打卡时间、结果、异常标记）。"""
    _require_employee_access(db, current_user, employee_id)
    start = _parse_date(start_date, "start_date")
    end = _parse_date(end_date, "end_date")

    rows = list(
        db.execute(
            select(AttendanceRecord)
            .where(
                AttendanceRecord.employee_id == employee_id,
                AttendanceRecord.work_date >= start,
                AttendanceRecord.work_date <= end,
            )
            .order_by(AttendanceRecord.work_date, AttendanceRecord.shift_seq)
            .limit(limit)
        ).scalars().all()
    )

    employee = db.get(Employee, employee_id)
    effective_by_day = (
        attendance_evidence.effective_types_by_day(db, employee, start, end)
        if employee is not None
        else None
    )
    return {
        "code": 0,
        "data": [
            {
                "id": row.id,
                "work_date": row.work_date.isoformat(),
                "shift_seq": row.shift_seq,
                "task_shift_type": row.task_shift_type,
                "check_in_result": row.check_in_result,
                "check_out_result": row.check_out_result,
                "check_in_time": row.check_in_time,
                "check_out_time": row.check_out_time,
                "check_in_location": row.check_in_location,
                "check_out_location": row.check_out_location,
                "is_field": row.is_field,
                "anomaly_types": (
                    list(effective_by_day.get(row.work_date, ()))
                    if effective_by_day is not None
                    else list(row.anomaly_types or [])
                ),
                "raw_anomaly_types": list(row.anomaly_types or []),
                "as_of": row.as_of.isoformat() if row.as_of else None,
            }
            for row in rows
        ],
    }


@router.get("/visible-records")
def list_visible_attendance_records(
    start_date: str = Query(..., description="起始日期 YYYY-MM-DD"),
    end_date: str = Query(..., description="结束日期 YYYY-MM-DD"),
    employee_id: str | None = Query(
        default=None, description="按员工筛选；不传则返回全部可见员工"
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """工作台「考勤记录」板块的数据源。

    可见范围严格按角色隔离（需求 2026-12-07）：

    - 普通员工：仅本人；
    - 主管：汇报线全链下属（＋代理授权范围）；
    - 部门负责人：所管理部门成员；
    - HR / 管理员：全部在职员工。

    返回体同时带 ``employees``（供前端筛选下拉）与分页后的 ``records``，
    以及 ``scope`` / ``scope_label`` 供前端展示当前数据范围。

    考勤数据只作绩效参考，不参与算分（``disclaimer`` 原样透出）。
    """
    start = _parse_date(start_date, "start_date")
    end = _parse_date(end_date, "end_date")
    if end < start:
        raise HTTPException(status_code=400, detail="end_date 不能早于 start_date")
    if (end - start).days > 366:
        raise HTTPException(status_code=400, detail="查询区间不能超过 366 天")

    context = build_access_context(db, current_user)
    can_view_all = can_view_all_attendance(context)
    allowed_ids = _visible_employee_ids(
        db, current_user, context, can_view_all=can_view_all
    )

    if can_view_all:
        scope = "all"
    elif len(allowed_ids) > 1:
        scope = "team"
    else:
        scope = "self"

    employees = list(
        db.execute(select(Employee).where(Employee.id.in_(allowed_ids))).scalars()
    )
    employee_map = {row.id: row for row in employees}

    if employee_id is not None:
        if employee_id not in employee_map:
            raise PermissionDenied(
                user_id=current_user.id,
                action="view_attendance",
                resource=f"employee:{employee_id}",
            )
        target_ids = [employee_id]
    else:
        target_ids = list(allowed_ids)

    dept_ids = {row.department_id for row in employees if row.department_id}
    dept_names: dict[str, str] = {}
    if dept_ids:
        dept_names = {
            dept_id: name
            for dept_id, name in db.execute(
                select(Department.id, Department.name).where(
                    Department.id.in_(dept_ids)
                )
            ).all()
        }

    filters = [
        AttendanceRecord.employee_id.in_(target_ids),
        AttendanceRecord.work_date >= start,
        AttendanceRecord.work_date <= end,
    ]
    total = (
        db.scalar(
            select(func.count()).select_from(AttendanceRecord).where(*filters)
        )
        or 0
    )

    rows = list(
        db.execute(
            select(AttendanceRecord)
            .where(*filters)
            .order_by(
                AttendanceRecord.work_date.desc(),
                AttendanceRecord.shift_seq.desc(),
                AttendanceRecord.employee_id,
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).scalars().all()
    )

    effective_by_employee: dict[str, dict[date, tuple[str, ...]] | None] = {}
    for eid in {row.employee_id for row in rows}:
        employee_obj = employee_map.get(eid)
        effective_by_employee[eid] = (
            attendance_evidence.effective_types_by_day(
                db, employee_obj, start, end
            )
            if employee_obj is not None
            else None
        )
    return {
        "code": 0,
        "data": {
            "scope": scope,
            "scope_label": _SCOPE_LABELS[scope],
            "can_view_all": can_view_all,
            "employees": [
                {
                    "id": row.id,
                    "name": row.name,
                    "position": row.position,
                    "department_name": dept_names.get(row.department_id or ""),
                    "is_self": row.id == current_user.id,
                }
                for row in sorted(
                    employees,
                    key=lambda item: (item.id != current_user.id, item.name),
                )
            ],
            "records": [
                {
                    "id": row.id,
                    "employee_id": row.employee_id,
                    "employee_name": employee_map[row.employee_id].name
                    if row.employee_id in employee_map
                    else row.employee_id,
                    "department_name": dept_names.get(
                        employee_map[row.employee_id].department_id or "", ""
                    )
                    if row.employee_id in employee_map
                    else "",
                    "work_date": row.work_date.isoformat(),
                    "shift_seq": row.shift_seq,
                    "task_shift_type": row.task_shift_type,
                    "check_in_result": row.check_in_result,
                    "check_out_result": row.check_out_result,
                    "check_in_time": row.check_in_time,
                    "check_out_time": row.check_out_time,
                    "check_in_location": row.check_in_location,
                    "check_out_location": row.check_out_location,
                    "is_field": row.is_field,
                    "anomaly_types": (
                        list(
                            effective_by_employee[row.employee_id].get(
                                row.work_date, ()
                            )
                        )
                        if effective_by_employee.get(row.employee_id)
                        is not None
                        else list(row.anomaly_types or [])
                    ),
                    "raw_anomaly_types": list(row.anomaly_types or []),
                    "as_of": row.as_of.isoformat() if row.as_of else None,
                }
                for row in rows
            ],
            "total": total,
            "page": page,
            "page_size": page_size,
            "date_range": {"start": start.isoformat(), "end": end.isoformat()},
            "disclaimer": evidence_service.ATTENDANCE_DISCLAIMER,
        },
    }


@router.get("/anomalies")
def list_attendance_anomalies(
    employee_id: str = Query(..., description="员工 ID"),
    period: str = Query(..., description="考核周期 YYYY-MM"),
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """六类异常证据（主管评分页视图）。

    全部为 reference_only，带免责标注，不参与算分。
    """
    _require_employee_access(db, current_user, employee_id)

    view = attendance_evidence.effective_attendance_view(db, employee_id, period)
    return {
        "code": 0,
        "data": {
            "employee_id": employee_id,
            "period": period,
            "anomalies": view,
            "disclaimer": evidence_service.ATTENDANCE_DISCLAIMER,
            "usage": EvidenceUsage.REFERENCE_ONLY.value,
        },
    }


@router.get("/adjustment")
def get_attendance_adjustment(
    employee_id: str = Query(..., description="员工 ID"),
    start_date: str = Query(..., description="起始日期 YYYY-MM-DD"),
    end_date: str = Query(..., description="结束日期 YYYY-MM-DD"),
    preset: str = Query(default="progressive_weekly", description="考勤规则预设"),
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """考勤调整分**建议**。

    仅供人工确认参考；系统不会自动把它写进算分集。
    """
    _require_employee_access(db, current_user, employee_id)
    start = _parse_date(start_date, "start_date")
    end = _parse_date(end_date, "end_date")

    service = attendance_stats.AttendanceStatisticsService(db)
    summary = service.summarize(employee_id, start, end)
    context = attendance_stats.build_adjustment_context(summary, preset=preset)
    return {"code": 0, "data": context}


@router.get("/scheduler")
def get_attendance_scheduler_status(
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """考勤每日同步调度器状态（HR / 管理员）。

    用于确认定时任务是否启用、上次执行时间、失败原因。
    """
    _require_sync_permission(db, current_user)
    from ...services.feishu_attendance_scheduler import get_scheduler_status

    return {"code": 0, "data": get_scheduler_status()}


_NOTICE_LOG_STATUSES = {
    "pending",
    "sending",
    "sent",
    "failed",
    "skipped_no_open_id",
    "skipped_corrected",
}


@router.get("/anomaly-notice/status")
def get_attendance_anomaly_notice_status(
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """考勤异常次日提醒调度器状态（HR / 管理员）。"""
    _require_sync_permission(db, current_user)
    from ...services.attendance_anomaly_notice_scheduler import get_scheduler_status

    return {"code": 0, "data": get_scheduler_status()}


@router.get("/anomaly-notice/logs")
def list_attendance_anomaly_notice_logs(
    work_date: str | None = Query(default=None, alias="workDate"),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100, alias="pageSize"),
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """考勤异常提醒逐人日志（HR / 管理员）。"""
    _require_sync_permission(db, current_user)
    from ...domain.attendance_notice_models import AttendanceAnomalyNoticeLog
    from ...services.attendance_anomaly_notice import to_local_naive

    filters = []
    if work_date:
        filters.append(
            AttendanceAnomalyNoticeLog.work_date
            == _parse_date(work_date, "workDate")
        )
    if status:
        if status not in _NOTICE_LOG_STATUSES:
            raise HTTPException(status_code=400, detail=f"未知状态：{status}")
        filters.append(AttendanceAnomalyNoticeLog.status == status)

    total = (
        db.scalar(
            select(func.count())
            .select_from(AttendanceAnomalyNoticeLog)
            .where(*filters)
        )
        or 0
    )
    rows = db.execute(
        select(AttendanceAnomalyNoticeLog, Employee)
        .join(Employee, Employee.id == AttendanceAnomalyNoticeLog.employee_id)
        .where(*filters)
        .order_by(
            AttendanceAnomalyNoticeLog.work_date.desc(),
            AttendanceAnomalyNoticeLog.id.desc(),
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    dept_ids = {employee.department_id for _, employee in rows if employee.department_id}
    dept_names: dict[str, str] = {}
    if dept_ids:
        dept_names = {
            dept_id: name
            for dept_id, name in db.execute(
                select(Department.id, Department.name).where(
                    Department.id.in_(dept_ids)
                )
            ).all()
        }

    items = []
    for log, employee in rows:
        sent_at = to_local_naive(log.sent_at)
        items.append(
            {
                "id": log.id,
                "workDate": log.work_date.isoformat(),
                "employeeId": log.employee_id,
                "employeeName": employee.name,
                "departmentName": dept_names.get(employee.department_id or "", ""),
                "status": log.status,
                "attempts": log.attempts,
                "sentAt": sent_at.isoformat() if sent_at else None,
                "lastError": log.last_error,
                "anomalyDetail": list(log.anomaly_detail or []),
            }
        )

    return {
        "code": 0,
        "data": {
            "items": items,
            "total": total,
            "page": page,
            "pageSize": page_size,
        },
    }


# ── 周期提醒：周卡 / 月卡 / 月度核对（2026-12-14）──────────────

_PERIOD_KEY_RE = r"^(\d{4}-W\d{2}|\d{4}-\d{2}|\d{4}-\d{2}-\d{2})$"


def _parse_period_key(value: str) -> str:
    import re as _re

    text = (value or "").strip()
    if not _re.match(_PERIOD_KEY_RE, text):
        raise HTTPException(status_code=400, detail=f"周期格式不正确：{value}")
    if "-W" not in text:
        month = int(text[5:7])
        if not 1 <= month <= 12:
            raise HTTPException(status_code=400, detail=f"周期格式不正确：{value}")
    if len(text) == 10:
        from datetime import date as _date

        try:
            _date.fromisoformat(text)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"周期格式不正确：{value}") from exc
    return text


@router.get("/hr-daily-notice/status")
def get_attendance_hr_daily_notice_status(
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """人事部每日考勤异常日报调度器状态（HR / 管理员）。"""
    _require_sync_permission(db, current_user)
    from ...services.attendance_hr_daily_notice_scheduler import get_scheduler_status

    return {"code": 0, "data": get_scheduler_status()}


@router.get("/period-notice/status")
def get_attendance_period_notice_status(
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """周期提醒调度器状态（HR / 管理员）。"""
    _require_sync_permission(db, current_user)
    from ...services.attendance_period_notice_scheduler import get_scheduler_status

    return {"code": 0, "data": get_scheduler_status()}


@router.get("/period-notice/logs")
def list_attendance_period_notice_logs(
    notice_type: str | None = Query(default=None, alias="noticeType"),
    period_key: str | None = Query(default=None, alias="periodKey"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100, alias="pageSize"),
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """周期提醒逐人日志（HR / 管理员）。"""
    _require_sync_permission(db, current_user)
    from ...domain.attendance_period_models import AttendancePeriodNoticeLog
    from ...services.attendance_anomaly_notice import to_local_naive

    filters = []
    if notice_type:
        if notice_type not in (
            "weekly",
            "monthly",
            "reconcile",
            "hr_daily",
            "rest_work",
        ):
            raise HTTPException(status_code=400, detail=f"未知提醒类型：{notice_type}")
        filters.append(AttendancePeriodNoticeLog.notice_type == notice_type)
    if period_key:
        filters.append(
            AttendancePeriodNoticeLog.period_key == _parse_period_key(period_key)
        )

    total = (
        db.scalar(
            select(func.count())
            .select_from(AttendancePeriodNoticeLog)
            .where(*filters)
        )
        or 0
    )
    rows = db.execute(
        select(AttendancePeriodNoticeLog, Employee)
        .join(Employee, Employee.id == AttendancePeriodNoticeLog.employee_id)
        .where(*filters)
        .order_by(
            AttendancePeriodNoticeLog.period_key.desc(),
            AttendancePeriodNoticeLog.id.desc(),
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    items = []
    for log, employee in rows:
        sent_at = to_local_naive(log.sent_at)
        summary = log.summary or {}
        items.append(
            {
                "id": log.id,
                "noticeType": log.notice_type,
                "periodKey": log.period_key,
                "periodStart": log.period_start.isoformat() if log.period_start else None,
                "periodEnd": log.period_end.isoformat() if log.period_end else None,
                "employeeId": log.employee_id,
                "employeeName": employee.name,
                "status": log.status,
                "attempts": log.attempts,
                "sentAt": sent_at.isoformat() if sent_at else None,
                "lastError": log.last_error,
                "absentDays": summary.get("absent_days"),
                "totalDays": summary.get("total_days"),
                "candidateCount": summary.get("candidate_count"),
                "late": summary.get("late"),
                "earlyLeave": summary.get("early_leave"),
                "missingPunch": summary.get("missing"),
                "absent": summary.get("absent"),
            }
        )

    return {
        "code": 0,
        "data": {"items": items, "total": total, "page": page, "pageSize": page_size},
    }


@router.get("/reconcile")
def list_attendance_reconcile(
    period_key: str = Query(alias="periodKey"),
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """月度考勤核对：状态汇总 + 名单（HR / 管理员）。"""
    _require_sync_permission(db, current_user)
    from ...domain.models import Department
    from ...services.attendance_reconcile import list_reconciles, summarize

    key = _parse_period_key(period_key)
    rows = list_reconciles(db, key)
    dept_ids = {row["department_id"] for row in rows if row["department_id"]}
    dept_names: dict[str, str] = {}
    if dept_ids:
        dept_names = {
            dept_id: name
            for dept_id, name in db.execute(
                select(Department.id, Department.name).where(Department.id.in_(dept_ids))
            ).all()
        }
    items = [
        {
            "employeeId": row["employee_id"],
            "employeeName": row["employee_name"],
            "departmentName": dept_names.get(row["department_id"] or "", ""),
            "status": row["status"],
            "confirmedAt": row["confirmed_at"],
            "remindSentAt": row["remind_sent_at"],
            "lockedAt": row["locked_at"],
            "disputeCount": row["dispute_count"],
        }
        for row in rows
    ]

    return {"code": 0, "data": {"periodKey": key, "summary": summarize(db, key), "items": items}}


class _ReconcileActionBody(BaseModel):
    periodKey: str


@router.post("/reconcile/remind")
def remind_attendance_reconcile(
    body: _ReconcileActionBody,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """手动催办（只催未确认的人；已催过的不重复发）。"""
    _require_sync_permission(db, current_user)
    from ...services.attendance_reconcile import run_reconcile_stage
    from ...services.weekly_report_reminder import local_now

    key = _parse_period_key(body.periodKey)
    result = run_reconcile_stage(db, "remind", key, now=local_now(), client=_build_client())
    return {"code": 0, "data": result}


@router.post("/reconcile/lock")
def lock_attendance_reconcile(
    body: _ReconcileActionBody,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """手动锁定（HR 明确要求才用；默认由调度器在截止 +3 天自动锁）。"""
    _require_sync_permission(db, current_user)
    from ...services.attendance_reconcile import run_reconcile_stage
    from ...services.weekly_report_reminder import local_now

    key = _parse_period_key(body.periodKey)
    result = run_reconcile_stage(db, "lock", key, now=local_now(), client=None)
    return {"code": 0, "data": result}


@router.get("/reconcile/disputes")
def list_attendance_reconcile_disputes(
    period_key: str = Query(alias="periodKey"),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200, alias="pageSize"),
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """异议列表（HR 处理用）。"""
    _require_sync_permission(db, current_user)
    from ...domain.attendance_period_models import AttendanceMonthDispute

    key = _parse_period_key(period_key)
    filters = [AttendanceMonthDispute.period_key == key]
    if status:
        if status not in ("pending", "handled", "rejected"):
            raise HTTPException(status_code=400, detail=f"未知异议状态：{status}")
        filters.append(AttendanceMonthDispute.status == status)

    total = (
        db.scalar(select(func.count()).select_from(AttendanceMonthDispute).where(*filters))
        or 0
    )
    rows = db.execute(
        select(AttendanceMonthDispute, Employee)
        .join(Employee, Employee.id == AttendanceMonthDispute.employee_id)
        .where(*filters)
        .order_by(AttendanceMonthDispute.work_date, AttendanceMonthDispute.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items = [
        {
            "id": dispute.id,
            "employeeId": dispute.employee_id,
            "employeeName": employee.name,
            "workDate": dispute.work_date.isoformat(),
            "reason": dispute.reason,
            "note": dispute.note,
            "source": dispute.source,
            "status": dispute.status,
            "handledAt": dispute.handled_at.isoformat() if dispute.handled_at else None,
        }
        for dispute, employee in rows
    ]
    return {"code": 0, "data": {"items": items, "total": total, "page": page, "pageSize": page_size}}


@router.get("/anomaly-types")
def list_anomaly_types(
    current_user: Employee = Depends(get_current_user),
) -> dict[str, Any]:
    """六类异常类型定义（前端下拉/展示用）。"""
    labels = {
        AttendanceAnomalyType.LATE.value: "迟到",
        AttendanceAnomalyType.EARLY_LEAVE.value: "早退",
        AttendanceAnomalyType.MISSING_PUNCH.value: "缺卡",
        AttendanceAnomalyType.LEAVE.value: "请假",
        AttendanceAnomalyType.OVERTIME.value: "加班",
        AttendanceAnomalyType.OUTSIDE.value: "外勤",
    }
    return {
        "code": 0,
        "data": [
            {"value": value, "label": labels[value]} for value in labels
        ],
    }


@router.get("/rules")
def get_attendance_rules(
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """多部门差异化考勤规则配置（HR / 管理员）。"""
    _require_management_permission(db, current_user)
    from ...services.attendance_rule_config import list_rules

    return {"code": 0, "data": list_rules(db)}


@router.put("/rules")
def update_attendance_rules(
    payload: dict[str, Any],
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """全量保存规则与部门绑定（校验失败返回 400，不落库）。"""
    _require_management_permission(db, current_user)
    from ...services.attendance_rule_config import (
        RuleConfigError,
        list_rules,
        replace_rules,
    )

    try:
        replace_rules(db, payload, operator_id=current_user.id)
    except RuleConfigError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return {"code": 0, "data": list_rules(db)}


# ---------------------------------------------------------------------------
# 考勤设置（人事部管理员在工作台直接配置，改完立即生效）
# ---------------------------------------------------------------------------


@router.get("/settings")
def get_attendance_settings(
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """考勤记录模板/口径设置（现月休规则、默认工时、免排班部门）。"""
    _require_management_permission(db, current_user)
    from ...services.attendance_settings import serialize_settings

    return {"code": 0, "data": serialize_settings(db)}


@router.put("/settings")
def update_attendance_settings(
    payload: dict[str, Any],
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """保存考勤设置；校验失败返回 400，不落库。"""
    _require_management_permission(db, current_user)
    from ...services.attendance_settings import (
        AttendanceSettingError,
        save_settings,
        serialize_settings,
    )

    try:
        data = save_settings(db, payload, operator_id=current_user.id)
    except AttendanceSettingError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return {"code": 0, "data": serialize_settings(db, data)}


@router.post("/settings/rest-rules")
def upsert_attendance_rest_rule(
    payload: dict[str, Any],
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """新增/更新部门或个人的休息制度（大小周、单双休不同等）。"""
    _require_management_permission(db, current_user)
    from ...services.attendance_settings import (
        AttendanceSettingError,
        save_rest_rule,
        serialize_settings,
    )

    try:
        save_rest_rule(db, payload, operator_id=current_user.id)
    except AttendanceSettingError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return {"code": 0, "data": serialize_settings(db)}


@router.delete("/settings/rest-rules/{rule_id}")
def delete_attendance_rest_rule(
    rule_id: int,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """删除部门/个人的休息制度覆盖，回退到上级规则。"""
    _require_management_permission(db, current_user)
    from ...services.attendance_settings import delete_rest_rule, serialize_settings

    if not delete_rest_rule(db, rule_id, operator_id=current_user.id):
        raise HTTPException(status_code=404, detail="规则不存在")
    db.commit()
    return {"code": 0, "data": serialize_settings(db)}


@router.post("/reconcile/approve")
def approve_attendance_reconcile(
    body: _ReconcileActionBody,
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """人事部审核通过：把已确认员工的余休（天→小时）结转到次月。"""
    _require_sync_permission(db, current_user)
    from ...services.attendance_rest_balance import approve_and_carry
    from ...services.weekly_report_reminder import local_now

    key = _parse_period_key(body.periodKey)
    result = approve_and_carry(
        db, key, approved_by=current_user.id, now=local_now()
    )
    return {"code": 0, "data": result}


@router.get("/rest-balances")
def list_attendance_rest_balances(
    period_key: str = Query(alias="periodKey"),
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """某生效月份的余休结转余额（小时口径，含次月请假抵扣）。"""
    _require_management_permission(db, current_user)
    from ...domain.models import Department
    from ...services.attendance_rest_balance import list_balances

    key = _parse_period_key(period_key)
    items = list_balances(db, key)
    dept_ids = {item["department_id"] for item in items if item["department_id"]}
    dept_names: dict[str, str] = {}
    if dept_ids:
        dept_names = {
            str(dept_id): name
            for dept_id, name in db.execute(
                select(Department.id, Department.name).where(Department.id.in_(dept_ids))
            ).all()
        }
    for item in items:
        item["department_name"] = dept_names.get(str(item["department_id"] or ""), "")
    return {
        "code": 0,
        "data": {"periodKey": key, "items": items, "total": len(items)},
    }
