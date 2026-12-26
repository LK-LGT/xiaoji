"""业务数据多维表格 API（周报汇报 / 月度考勤核对 / 考勤异议，2026-12-26）。

权限：仅人事部（HR）与系统管理员可访问（与人事台账一致）。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ...core.config import settings
from ...core.db import get_db
from ...core.observability import log_exception, safe_exception_text
from ...dependencies import get_current_user
from ...domain.models import Employee
from ...services.access_control import PermissionAction, build_access_context
from ...services.work_bitable_scheduler import get_scheduler_status, run_once
from ...services.work_bitable_sync import sync_work_bitable

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/v1/work-bitable",
    tags=["work-bitable"],
    dependencies=[Depends(get_current_user)],
)


def _ok(data: Any) -> dict:
    return {"code": 0, "data": data}


def _ensure_access(db: Session, current_user: Employee) -> None:
    context = build_access_context(db, current_user)
    if not context.has_permission(PermissionAction.VIEW_HR_LEDGER):
        raise HTTPException(status_code=403, detail="无权访问业务多维表格")


@router.post("/sync")
async def sync_work_bitable_now(
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    """立即把周报 / 月度考勤核对 / 考勤异议同步到多维表格。"""
    _ensure_access(db, current_user)
    app_token = (settings.work_bitable_app_token or "").strip()
    if not app_token:
        raise HTTPException(status_code=400, detail="未配置业务多维表格（WORK_BITABLE_APP_TOKEN）")
    try:
        summary = run_once(db=db, app_token=app_token)
    except Exception as exc:  # noqa: BLE001 - 返回安全错误信息
        db.rollback()
        log_exception(logger, "手动同步业务多维表格失败", exc=exc)
        raise HTTPException(
            status_code=502,
            detail=f"同步业务多维表格失败：{safe_exception_text(exc)[:200]}",
        ) from exc
    if summary.get("status") == "error":
        raise HTTPException(
            status_code=502,
            detail=f"同步业务多维表格失败：{summary.get('error') or 'unknown'}",
        )
    logger.info(
        "work_bitable manual sync by=%s status=%s total=%s created=%s updated=%s",
        current_user.id,
        summary.get("status"),
        summary.get("total"),
        summary.get("created"),
        summary.get("updated"),
    )
    return _ok(summary)


@router.get("/status")
async def get_work_bitable_status(
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    _ensure_access(db, current_user)
    return _ok(get_scheduler_status())


__all__ = ["router", "sync_work_bitable"]
