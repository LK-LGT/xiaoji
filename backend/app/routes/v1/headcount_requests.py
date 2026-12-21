"""增员需求模块 API 路由。

流程：仅人事部（HR）与系统管理员可访问。提交增员需求 → 状态 pending →
审批（approved / rejected），申请人或管理员可在待审批时撤销（cancelled）。

权限：
- 仅 HR / 系统管理员可查看、提交、审批；其他角色接口 403 且菜单不可见
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, date, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ...core.db import get_db
from ...dependencies import get_current_user
from ...domain.models import (
    Department,
    Employee,
    HeadcountRequest,
    HeadcountRequestApproval,
)
from ...services.access_control import PermissionAction, build_access_context

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/v1/headcount-requests",
    tags=["headcount-requests"],
    dependencies=[Depends(get_current_user)],
)

VALID_STATUSES = ("pending", "approved", "rejected", "cancelled")
VALID_PRIORITIES = ("normal", "urgent")
ACTION_LABELS = {
    "submitted": "提交申请",
    "approved": "审批通过",
    "rejected": "审批驳回",
    "cancelled": "撤销申请",
}


def _ok(data: Any) -> dict:
    return {"code": 0, "data": data}


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class HeadcountRequestCreate(BaseModel):
    departmentId: str = Field(..., min_length=1, max_length=64)
    position: str = Field(..., min_length=1, max_length=128)
    headcount: int = Field(..., ge=1, le=999)
    reason: str = Field(..., min_length=1)
    requirements: str | None = Field(default=None, max_length=2000)
    expectedOn: date | None = None
    priority: str = Field(default="normal")


class HeadcountDecision(BaseModel):
    comment: str | None = Field(default=None, max_length=1000)


def _ensure_permissions(db: Session, current_user: Employee):
    context = build_access_context(db, current_user)
    can_submit = context.has_permission(PermissionAction.SUBMIT_HEADCOUNT_REQUEST)
    can_approve = context.has_permission(PermissionAction.APPROVE_HEADCOUNT_REQUEST)
    if not can_submit and not can_approve:
        raise HTTPException(status_code=403, detail="无权访问增员需求")
    return context, can_submit, can_approve


def _can_view(row: HeadcountRequest, current_user: Employee, context, can_approve: bool) -> bool:
    if can_approve or row.applicant_id == current_user.id:
        return True
    return row.department_id in context.managed_department_ids


def _generate_request_no(db: Session) -> str:
    prefix = f"HC-{_now():%Y%m%d}-"
    for _ in range(10):
        candidate = f"{prefix}{uuid.uuid4().hex[:4].upper()}"
        exists = db.execute(
            select(HeadcountRequest.id).where(HeadcountRequest.request_no == candidate)
        ).first()
        if exists is None:
            return candidate
    return f"{prefix}{uuid.uuid4().hex[:8].upper()}"


def _employee_names(db: Session, ids: set[str]) -> dict[str, str]:
    if not ids:
        return {}
    rows = db.execute(
        select(Employee.id, Employee.name).where(Employee.id.in_(ids))
    ).all()
    return {str(emp_id): str(name) for emp_id, name in rows}


def _serialize_many(
    db: Session,
    rows: list[HeadcountRequest],
    current_user: Employee,
    context,
    can_approve: bool,
    *,
    include_approvals: bool = False,
) -> list[dict]:
    dept_ids = {row.department_id for row in rows}
    departments = {
        str(dept_id): str(name)
        for dept_id, name in db.execute(
            select(Department.id, Department.name).where(Department.id.in_(dept_ids or {"__none__"}))
        ).all()
    }
    person_ids = {row.applicant_id for row in rows} | {
        row.decided_by for row in rows if row.decided_by
    }
    names = _employee_names(db, person_ids)

    approvals_by_request: dict[str, list[HeadcountRequestApproval]] = {}
    if include_approvals and rows:
        request_ids = [row.id for row in rows]
        approval_rows = db.execute(
            select(HeadcountRequestApproval)
            .where(HeadcountRequestApproval.request_id.in_(request_ids))
            .order_by(HeadcountRequestApproval.created_at.asc())
        ).scalars().all()
        for item in approval_rows:
            approvals_by_request.setdefault(item.request_id, []).append(item)
        names.update(
            _employee_names(
                db, {item.operator_id for item in approval_rows}
            )
        )

    result: list[dict] = []
    for row in rows:
        payload = {
            "id": row.id,
            "requestNo": row.request_no,
            "departmentId": row.department_id,
            "departmentName": departments.get(row.department_id, ""),
            "position": row.position,
            "headcount": row.headcount,
            "reason": row.reason,
            "requirements": row.requirements or "",
            "expectedOn": row.expected_on.isoformat() if row.expected_on else None,
            "priority": row.priority,
            "status": row.status,
            "applicantId": row.applicant_id,
            "applicantName": names.get(row.applicant_id, ""),
            "decidedBy": row.decided_by,
            "decidedByName": names.get(row.decided_by or "", ""),
            "decidedAt": row.decided_at.isoformat() if row.decided_at else None,
            "createdAt": row.created_at.isoformat() if row.created_at else None,
            "updatedAt": row.updated_at.isoformat() if row.updated_at else None,
            "canApprove": bool(can_approve and row.status == "pending"),
            "canCancel": bool(
                row.status == "pending"
                and (row.applicant_id == current_user.id or can_approve)
            ),
        }
        if include_approvals:
            payload["approvals"] = [
                {
                    "id": item.id,
                    "action": item.action,
                    "actionLabel": ACTION_LABELS.get(item.action, item.action),
                    "operatorId": item.operator_id,
                    "operatorName": names.get(item.operator_id, ""),
                    "comment": item.comment or "",
                    "createdAt": item.created_at.isoformat(),
                }
                for item in approvals_by_request.get(row.id, [])
            ]
        result.append(payload)
    return result


def _add_approval(
    db: Session,
    request_id: str,
    action: str,
    operator_id: str,
    comment: str | None = None,
) -> None:
    db.add(
        HeadcountRequestApproval(
            request_id=request_id,
            action=action,
            operator_id=operator_id,
            comment=comment,
            created_at=_now(),
        )
    )


@router.get("/options")
async def get_headcount_request_options(
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    """可提交的部门选项与当前用户操作能力。"""
    context, can_submit, can_approve = _ensure_permissions(db, current_user)
    query = select(Department.id, Department.name, Department.parent_id).where(
        Department.active.is_(True)
    )
    if not can_approve:
        allowed = context.managed_department_ids or {"__none__"}
        query = query.where(Department.id.in_(allowed))
    rows = db.execute(query.order_by(Department.name.asc())).all()
    return _ok(
        {
            "departments": [
                {"id": str(dept_id), "name": str(name), "parentId": str(parent_id or "")}
                for dept_id, name, parent_id in rows
            ],
            "canSubmit": can_submit,
            "canApprove": can_approve,
        }
    )


@router.get("")
async def list_headcount_requests(
    status: str | None = Query(None),
    department_id: str | None = Query(None),
    keyword: str | None = Query(None),
    pageNo: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    context, _can_submit, can_approve = _ensure_permissions(db, current_user)
    if status and status not in VALID_STATUSES:
        raise HTTPException(status_code=400, detail="无效的需求状态")

    conditions = []
    if not can_approve:
        conditions.append(
            or_(
                HeadcountRequest.department_id.in_(context.managed_department_ids or {"__none__"}),
                HeadcountRequest.applicant_id == current_user.id,
            )
        )
    if status:
        conditions.append(HeadcountRequest.status == status)
    if department_id:
        conditions.append(HeadcountRequest.department_id == department_id)
    if keyword and keyword.strip():
        pattern = f"%{keyword.strip()}%"
        conditions.append(
            or_(
                HeadcountRequest.request_no.like(pattern),
                HeadcountRequest.position.like(pattern),
                HeadcountRequest.reason.like(pattern),
            )
        )

    base_query = select(HeadcountRequest)
    count_query = select(func.count()).select_from(HeadcountRequest)
    for condition in conditions:
        base_query = base_query.where(condition)
        count_query = count_query.where(condition)

    total = int(db.execute(count_query).scalar_one())
    rows = (
        db.execute(
            base_query.order_by(HeadcountRequest.created_at.desc())
            .offset((pageNo - 1) * pageSize)
            .limit(pageSize)
        )
        .scalars()
        .all()
    )
    return _ok(
        {
            "records": _serialize_many(
                db, list(rows), current_user, context, can_approve
            ),
            "total": total,
            "pageNo": pageNo,
            "pageSize": pageSize,
        }
    )


@router.post("")
async def create_headcount_request(
    payload: HeadcountRequestCreate,
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    context, can_submit, can_approve = _ensure_permissions(db, current_user)
    if not can_submit:
        raise HTTPException(status_code=403, detail="无权提交增员需求")

    department_id = payload.departmentId.strip()
    department = db.get(Department, department_id)
    if department is None or not department.active:
        raise HTTPException(status_code=400, detail="所选部门不存在或已停用")
    if not can_approve and department_id not in context.managed_department_ids:
        raise HTTPException(status_code=403, detail="只能为本部门及下级部门提交增员需求")

    position = payload.position.strip()
    reason = payload.reason.strip()
    if not position:
        raise HTTPException(status_code=400, detail="请填写增员岗位")
    if not reason:
        raise HTTPException(status_code=400, detail="请填写增员原因")
    if payload.priority not in VALID_PRIORITIES:
        raise HTTPException(status_code=400, detail="无效的紧急程度")

    now = _now()
    row = HeadcountRequest(
        request_no=_generate_request_no(db),
        department_id=department_id,
        position=position,
        headcount=payload.headcount,
        reason=reason,
        requirements=(payload.requirements or "").strip() or None,
        expected_on=payload.expectedOn,
        priority=payload.priority,
        status="pending",
        applicant_id=current_user.id,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    _add_approval(db, row.id, "submitted", current_user.id)
    db.commit()
    db.refresh(row)
    logger.info(
        "headcount_request created id=%s request_no=%s department_id=%s status=pending",
        row.id,
        row.request_no,
        row.department_id,
    )
    return _ok(
        _serialize_many(
            db, [row], current_user, context, can_approve, include_approvals=True
        )[0]
    )


@router.get("/{request_id}")
async def get_headcount_request(
    request_id: str,
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    context, _can_submit, can_approve = _ensure_permissions(db, current_user)
    row = db.get(HeadcountRequest, request_id)
    if row is None:
        raise HTTPException(status_code=404, detail="增员需求不存在")
    if not _can_view(row, current_user, context, can_approve):
        raise HTTPException(status_code=403, detail="无权查看该增员需求")
    return _ok(
        _serialize_many(
            db, [row], current_user, context, can_approve, include_approvals=True
        )[0]
    )


def _get_pending_for_decision(
    db: Session, request_id: str, current_user: Employee
):
    context, _can_submit, can_approve = _ensure_permissions(db, current_user)
    if not can_approve:
        raise HTTPException(status_code=403, detail="无权审批增员需求")
    row = db.get(HeadcountRequest, request_id)
    if row is None:
        raise HTTPException(status_code=404, detail="增员需求不存在")
    if row.status != "pending":
        raise HTTPException(status_code=400, detail="该需求已处理，不能重复审批")
    return context, can_approve, row


@router.post("/{request_id}/approve")
async def approve_headcount_request(
    request_id: str,
    payload: HeadcountDecision,
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    context, can_approve, row = _get_pending_for_decision(db, request_id, current_user)
    now = _now()
    row.status = "approved"
    row.decided_by = current_user.id
    row.decided_at = now
    row.updated_at = now
    _add_approval(db, row.id, "approved", current_user.id, (payload.comment or "").strip() or None)
    db.commit()
    db.refresh(row)
    logger.info("headcount_request approved id=%s by=%s", row.id, current_user.id)
    return _ok(
        _serialize_many(
            db, [row], current_user, context, can_approve, include_approvals=True
        )[0]
    )


@router.post("/{request_id}/reject")
async def reject_headcount_request(
    request_id: str,
    payload: HeadcountDecision,
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    context, can_approve, row = _get_pending_for_decision(db, request_id, current_user)
    comment = (payload.comment or "").strip()
    if not comment:
        raise HTTPException(status_code=400, detail="请填写驳回原因")
    now = _now()
    row.status = "rejected"
    row.decided_by = current_user.id
    row.decided_at = now
    row.updated_at = now
    _add_approval(db, row.id, "rejected", current_user.id, comment)
    db.commit()
    db.refresh(row)
    logger.info("headcount_request rejected id=%s by=%s", row.id, current_user.id)
    return _ok(
        _serialize_many(
            db, [row], current_user, context, can_approve, include_approvals=True
        )[0]
    )


@router.post("/{request_id}/cancel")
async def cancel_headcount_request(
    request_id: str,
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    context, _can_submit, can_approve = _ensure_permissions(db, current_user)
    row = db.get(HeadcountRequest, request_id)
    if row is None:
        raise HTTPException(status_code=404, detail="增员需求不存在")
    if row.status != "pending":
        raise HTTPException(status_code=400, detail="仅待审批的需求可以撤销")
    if row.applicant_id != current_user.id and not can_approve:
        raise HTTPException(status_code=403, detail="只能撤销本人提交的增员需求")
    now = _now()
    row.status = "cancelled"
    row.updated_at = now
    _add_approval(db, row.id, "cancelled", current_user.id)
    db.commit()
    db.refresh(row)
    logger.info("headcount_request cancelled id=%s by=%s", row.id, current_user.id)
    return _ok(
        _serialize_many(
            db, [row], current_user, context, can_approve, include_approvals=True
        )[0]
    )
