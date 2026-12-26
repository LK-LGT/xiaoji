"""人事台账 API 路由（飞书多维表格同步展示）。

权限：仅人事部（HR）与系统管理员可访问；其他角色接口 403 且菜单不可见。
数据：由 ``hr_ledger_sync`` 从飞书多维表格只读同步落库，前端按数据表页签展示。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...core.config import settings
from ...core.db import get_db
from ...core.observability import log_exception, safe_exception_text
from ...dependencies import get_current_user
from ...domain.models import Employee, HrLedgerRecord, HrLedgerTable
from ...services.access_control import PermissionAction, build_access_context
from ...services.hr_analytics import (
    ROSTER_TABLE_ID,
    ROSTER_TABLE_NAME,
    SUPPORTED_DRILLDOWN_DIMENSIONS,
    build_employee_summary,
    build_hr_analytics,
    employee_matches,
)
from ...services.feishu_client import FeishuClient, FeishuError
from ...services.hr_ledger_apply import apply_from_settings
from ...services.hr_ledger_approval import decide_approval_task, get_approval_detail
from ...services.hr_ledger_sync import (
    DEFAULT_TABLE_SPECS,
    STATUS_FILTER_FIELD,
    STATUS_FILTER_OPTIONS,
    STATUS_FILTER_TABLE_IDS,
    list_table_metadata,
    sync_from_settings,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/v1/hr-ledger",
    tags=["hr-ledger"],
    dependencies=[Depends(get_current_user)],
)


def _ok(data: Any) -> dict:
    return {"code": 0, "data": data}


def _ensure_access(db: Session, current_user: Employee) -> None:
    context = build_access_context(db, current_user)
    if not context.has_permission(PermissionAction.VIEW_HR_LEDGER):
        raise HTTPException(status_code=403, detail="无权访问人事台账")


@router.get("/analytics")
async def get_hr_analytics(
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    """基于员工在职花名册的统计分析（数据看板/星座/部门/在职状态共用）。"""
    _ensure_access(db, current_user)
    table = db.get(HrLedgerTable, ROSTER_TABLE_ID)
    rows = (
        db.execute(
            select(HrLedgerRecord)
            .where(HrLedgerRecord.table_id == ROSTER_TABLE_ID)
            .order_by(HrLedgerRecord.sort_index.asc(), HrLedgerRecord.id.asc())
        )
        .scalars()
        .all()
    )
    analytics = build_hr_analytics(
        [row.data or {} for row in rows],
        table_name=table.name if table else ROSTER_TABLE_NAME,
        last_synced_at=table.last_synced_at if table else None,
    )
    return _ok(analytics)


@router.get("/analytics/employees")
async def get_hr_analytics_employees(
    dimension: str = Query("all", max_length=50),
    value: str = Query("", max_length=100),
    keyword: str | None = Query(None, max_length=100),
    pageNo: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    """统计分析下钻：按维度筛选花名册员工摘要（不返回联系方式/证件等敏感字段）。"""
    _ensure_access(db, current_user)
    if dimension not in SUPPORTED_DRILLDOWN_DIMENSIONS:
        raise HTTPException(status_code=400, detail="不支持的统计维度")
    records = (
        db.execute(
            select(HrLedgerRecord)
            .where(HrLedgerRecord.table_id == ROSTER_TABLE_ID)
            .order_by(HrLedgerRecord.sort_index.asc(), HrLedgerRecord.id.asc())
        )
        .scalars()
        .all()
    )
    matched = [row for row in records if employee_matches(row.data or {}, dimension, value)]
    needle = (keyword or "").strip().casefold()
    if needle:
        matched = [
            row
            for row in matched
            if needle
            in " ".join(
                (
                    str((row.data or {}).get("人员") or (row.data or {}).get("姓名") or ""),
                    str((row.data or {}).get("岗位") or ""),
                    str((row.data or {}).get("所属部门") or ""),
                )
            ).casefold()
        ]
    total = len(matched)
    start = (pageNo - 1) * pageSize
    page_rows = matched[start : start + pageSize]
    return _ok(
        {
            "dimension": dimension,
            "value": value,
            "total": total,
            "pageNo": pageNo,
            "pageSize": pageSize,
            "employees": [
                build_employee_summary(row.data or {}, row.record_id) for row in page_rows
            ],
        }
    )


@router.get("/tables")
async def list_hr_ledger_tables(
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    _ensure_access(db, current_user)
    return _ok({"tables": list_table_metadata(db)})


@router.get("/tables/{table_id}")
async def get_hr_ledger_table(
    table_id: str,
    keyword: str | None = Query(None, max_length=100),
    status: str | None = Query(None, max_length=50),
    pageNo: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    _ensure_access(db, current_user)
    table = db.get(HrLedgerTable, table_id)
    spec = next((item for item in DEFAULT_TABLE_SPECS if item["tableId"] == table_id), None)
    if table is None and spec is None:
        raise HTTPException(status_code=404, detail="台账数据表不存在")

    rows = (
        db.execute(
            select(HrLedgerRecord)
            .where(HrLedgerRecord.table_id == table_id)
            .order_by(HrLedgerRecord.sort_index.asc(), HrLedgerRecord.id.asc())
        )
        .scalars()
        .all()
    )
    needle = (keyword or "").strip().casefold()
    if needle:
        rows = [
            row
            for row in rows
            if needle in " ".join(str(v) for v in (row.data or {}).values()).casefold()
        ]
    status_value = (status or "").strip()
    status_counts: dict[str, int] = {}
    if table_id in STATUS_FILTER_TABLE_IDS:
        for row in rows:
            key = str((row.data or {}).get(STATUS_FILTER_FIELD) or "").strip() or "未填写"
            status_counts[key] = status_counts.get(key, 0) + 1
        if status_value:
            rows = [
                row
                for row in rows
                if str((row.data or {}).get(STATUS_FILTER_FIELD) or "").strip() == status_value
            ]
    total = len(rows)
    start = (pageNo - 1) * pageSize
    page_rows = rows[start : start + pageSize]

    columns: list[str] = list(table.columns or []) if table else []
    if not columns:
        seen: set[str] = set()
        for row in rows:
            for key in (row.data or {}).keys():
                if key not in seen:
                    seen.add(key)
                    columns.append(key)

    return _ok(
        {
            "tableId": table_id,
            "name": table.name if table else str(spec["name"]),  # type: ignore[index]
            "columns": columns,
            "records": [
                {"recordId": row.record_id, "fields": row.data or {}} for row in page_rows
            ],
            "total": total,
            "pageNo": pageNo,
            "pageSize": pageSize,
            "statusOptions": (
                list(STATUS_FILTER_OPTIONS) if table_id in STATUS_FILTER_TABLE_IDS else []
            ),
            "statusCounts": status_counts,
            "lastSyncedAt": (
                table.last_synced_at.isoformat()
                if table and table.last_synced_at
                else None
            ),
            "lastError": (table.last_error or "") if table else "",
        }
    )


def _build_feishu_client() -> FeishuClient:
    app_id = (settings.feishu_app_id or "").strip()
    app_secret = (settings.feishu_app_secret or "").strip()
    if not app_id or not app_secret:
        raise HTTPException(status_code=400, detail="飞书应用凭证未配置")
    return FeishuClient(
        app_id=app_id,
        app_secret=app_secret,
        tenant_id=(settings.feishu_tenant_id or "").strip() or None,
    )


@router.get("/approvals/detail")
async def get_hr_ledger_approval_detail(
    tableId: str = Query(..., max_length=64),
    serial: str | None = Query(None, max_length=64),
    instanceCode: str | None = Query(None, max_length=128),
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    """查看转正/离职申请对应的飞书审批实例详情（实时读取）。"""
    _ensure_access(db, current_user)
    try:
        client = _build_feishu_client()
        detail = get_approval_detail(
            db,
            client=client,
            table_id=tableId,
            serial=serial,
            instance_code=instanceCode,
            viewer_open_id=(current_user.feishu_open_id or "").strip(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - 返回安全错误信息
        log_exception(logger, "查看审批详情失败", exc=exc)
        raise HTTPException(
            status_code=502,
            detail=f"查看审批详情失败：{safe_exception_text(exc)[:200]}",
        ) from exc
    if detail is None:
        raise HTTPException(status_code=404, detail="未找到对应的飞书审批实例")
    return _ok(detail)


class ApprovalDecisionRequest(BaseModel):
    tableId: str = Field(..., max_length=64)
    action: str = Field(..., pattern="^(approve|reject)$")
    instanceCode: str | None = Field(default=None, max_length=128)
    serial: str | None = Field(default=None, max_length=64)
    comment: str = Field(default="", max_length=500)


@router.post("/approvals/decision")
async def decide_hr_ledger_approval(
    payload: ApprovalDecisionRequest,
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    """在系统内直接同意/拒绝飞书转正/离职审批，并回传台账与花名册。"""
    _ensure_access(db, current_user)
    approver_open_id = (current_user.feishu_open_id or "").strip()
    if not approver_open_id:
        raise HTTPException(status_code=403, detail="当前账号未绑定飞书身份，无法代为审批")
    try:
        client = _build_feishu_client()
        detail = decide_approval_task(
            db,
            client=client,
            table_id=payload.tableId,
            action=payload.action,
            approver_open_id=approver_open_id,
            instance_code=payload.instanceCode,
            serial=payload.serial,
            comment=payload.comment,
            operator_id=current_user.id,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FeishuError as exc:
        log_exception(logger, "系统内审批失败（飞书接口）", exc=exc)
        raise HTTPException(
            status_code=502,
            detail=f"飞书审批失败：{safe_exception_text(exc)[:200]}",
        ) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - 返回安全错误信息
        db.rollback()
        log_exception(logger, "系统内审批失败", exc=exc)
        raise HTTPException(
            status_code=502,
            detail=f"审批失败：{safe_exception_text(exc)[:200]}",
        ) from exc
    logger.info(
        "hr_ledger approval decision by=%s action=%s table=%s serial=%s status=%s",
        current_user.id,
        payload.action,
        payload.tableId,
        payload.serial or payload.instanceCode or "-",
        detail.get("statusLabel"),
    )
    return _ok(detail)


@router.post("/sync")
async def sync_hr_ledger_now(
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    _ensure_access(db, current_user)
    try:
        summary = sync_from_settings(db)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 返回安全错误信息
        log_exception(logger, "手动同步人事台账失败", exc=exc)
        raise HTTPException(
            status_code=502,
            detail=f"同步人事台账失败：{safe_exception_text(exc)[:200]}",
        ) from exc
    logger.info(
        "hr_ledger manual sync by=%s status=%s ok=%s failed=%s records=%s",
        current_user.id,
        summary.get("status"),
        summary.get("okCount"),
        summary.get("failedCount"),
        summary.get("totalRecords"),
    )
    if settings.hr_ledger_apply_enabled:
        try:
            summary["apply"] = apply_from_settings(db)
        except Exception as exc:  # noqa: BLE001 - 回写失败不推翻同步结果
            db.rollback()
            log_exception(logger, "手动同步后自动回写异常", exc=exc)
            summary["apply"] = {
                "status": "error",
                "error": safe_exception_text(exc)[:500],
            }
    return _ok(summary)


@router.post("/apply")
async def apply_hr_ledger_now(
    dryRun: bool = Query(False, description="只计算回写计划，不写飞书也不落日志"),
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    """立即把已通过的转正/离职申请回写飞书花名册（dryRun=true 仅预演）。"""
    _ensure_access(db, current_user)
    try:
        summary = apply_from_settings(db, dry_run=bool(dryRun))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 返回安全错误信息
        db.rollback()
        log_exception(logger, "手动回写人事台账失败", exc=exc)
        raise HTTPException(
            status_code=502,
            detail=f"回写人事台账失败：{safe_exception_text(exc)[:200]}",
        ) from exc
    logger.info(
        "hr_ledger manual apply by=%s dry_run=%s status=%s processed=%s applied=%s skipped=%s failed=%s",
        current_user.id,
        dryRun,
        summary.get("status"),
        summary.get("processed"),
        summary.get("applied"),
        summary.get("skipped"),
        summary.get("failed"),
    )
    return _ok(summary)
