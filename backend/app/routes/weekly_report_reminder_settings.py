"""员工周报提醒配置 API（2026-12-10）。

HR / 系统管理员在后台设置「每周什么时候提醒员工交周报」：
首次提醒 + 可选的补提醒（如周一早上），以及是否给 HR 发本周汇总卡。
调度器（Task 8）定时读取这份配置决定何时发消息。

权限口径与前端菜单一致：``system:weekly-report:manage``。
普通员工、部门负责人一律 403 —— 提醒时间是全公司统一口径，
不能由某个部门单独改。

校验分两层：
1. Pydantic（422）—— 星期 1–7、时间 ``HH:MM``；错误提示为中文；
2. 业务规则（400）—— 补提醒与首次提醒**同一天**时，时间必须晚于首次。
"""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from ..core.db import get_db
from ..dependencies import get_current_user
from ..domain.models import Employee
from ..services.weekly_report_config import has_weekly_report_manage
from ..services.weekly_report_reminder import (
    get_or_create_config,
    serialize_config,
    update_config,
)

router = APIRouter(
    prefix="/v1/weekly-report-reminder",
    tags=["weekly-report-reminder"],
)

#: ``HH:MM``（00:00–23:59），与模型 String(5) 对齐
TIME_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d$"
_TIME_RE = re.compile(TIME_PATTERN)

WEEKDAY_ERROR = "星期需为 1–7 的整数（1=周一，7=周日）"
TIME_ERROR = "时间需为 HH:MM 格式（00:00–23:59）"


class ReminderConfigRequest(BaseModel):
    """提醒配置入参（与读接口同一套 camelCase 字段）。"""

    model_config = ConfigDict(populate_by_name=True)

    enabled: bool = True
    #: 1=周一 … 7=周日；默认 5 = 周五
    first_weekday: int = Field(default=5, ge=1, le=7, alias="firstWeekday")
    first_time: str = Field(default="17:00", pattern=TIME_PATTERN, alias="firstTime")
    second_enabled: bool = Field(default=False, alias="secondEnabled")
    #: 补提醒默认周一
    second_weekday: int = Field(default=1, ge=1, le=7, alias="secondWeekday")
    second_time: str = Field(default="10:00", pattern=TIME_PATTERN, alias="secondTime")
    hr_digest_enabled: bool = Field(default=True, alias="hrDigestEnabled")

    @field_validator("first_weekday", "second_weekday", mode="before")
    @classmethod
    def _validate_weekday(cls, value: Any) -> Any:
        """先于字段约束执行 ⇒ 保证 422 的提示是中文。"""
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 7:
            raise ValueError(WEEKDAY_ERROR)
        return value

    @field_validator("first_time", "second_time", mode="before")
    @classmethod
    def _validate_time(cls, value: Any) -> Any:
        if not isinstance(value, str) or _TIME_RE.fullmatch(value) is None:
            raise ValueError(TIME_ERROR)
        return value


def _require_manage(db: Session, user: Employee) -> None:
    """提醒配置只有 HR / 系统管理员可读写。"""
    if has_weekly_report_manage(db, user):
        return
    raise HTTPException(status_code=403, detail="仅HR与系统管理员可维护周报提醒配置")


@router.get("/config")
def get_reminder_config(
    db: Session = Depends(get_db),
    user: Employee = Depends(get_current_user),
) -> dict[str, Any]:
    """读取提醒配置；首次访问自动创建默认配置（周五 17:00）。"""
    _require_manage(db, user)
    return serialize_config(get_or_create_config(db))


@router.put("/config")
def put_reminder_config(
    payload: ReminderConfigRequest,
    db: Session = Depends(get_db),
    user: Employee = Depends(get_current_user),
) -> dict[str, Any]:
    """保存提醒配置。

    ⚠️ 补提醒只在开启时校验先后：同一天必须晚于首次提醒；
    不同天（如周五提醒、周一补提醒）不受时间先后限制。
    """
    _require_manage(db, user)

    if (
        payload.second_enabled
        and payload.second_weekday == payload.first_weekday
        and payload.second_time <= payload.first_time
    ):
        raise HTTPException(
            status_code=400,
            detail="补提醒时间必须晚于首次提醒时间（同一天时）",
        )

    config = update_config(
        db,
        data=payload.model_dump(by_alias=True),
        actor_id=user.id,
    )
    return serialize_config(config)
