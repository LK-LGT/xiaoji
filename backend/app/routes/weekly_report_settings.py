"""周报维度设置 API（2026-12-09）。

管理员在后台配置「每个部门的主管按哪些维度汇报」——指标名/目标/单位/顺序，
以及部门额外列（如直播部「场次/主播」）。

⚠️ **为什么不写死在代码里**
各部门指标本来就不同，且会随时调整（GMV 换成交额、满意度换好评率）。
写死意味着每次调整都要发版 ⇒ 配置化，前端动态渲染、飞书表格按配置生成。

⚠️ **权限口径与前端菜单一致**
前端菜单用 ``system:weekly-report:manage`` ⇒ 后端用同一个权限串判定，
避免「菜单看不见但能调」或「菜单能看见但 403」。

主管端读取用 ``GET /v1/weekly-report-settings/my`` —— 只看自己部门，登录即可。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.db import get_db
from ..dependencies import get_current_user
from ..domain.models import Department, Employee
from ..domain.weekly_report_models import (
    REPORT_TYPE_DEPARTMENT,
    REPORT_TYPE_EMPLOYEE,
)
from ..services.weekly_report_config import (
    has_weekly_report_manage,
    latest_general_version,
    latest_published,
    list_metrics,
    publish_dept_config,
    publish_general_fields,
    replace_dept_config,
    replace_general_fields,
    serialize_dept_config,
    serialize_effective_config,
    serialize_general_config,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/weekly-report-settings", tags=["weekly-report-settings"])


# ─────────────────────────────────────────────────────────────────────────
# 请求模型
# ─────────────────────────────────────────────────────────────────────────


class MetricInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    #: 空 = 新指标；带 key = 原地更新（改名/调目标不换 key）
    metric_key: str | None = Field(default=None, alias="metricKey", max_length=64)
    name: str = Field(min_length=1, max_length=128)
    target: str = Field(default="", max_length=64)
    unit: str = Field(default="", max_length=32)
    active: bool = True


class FieldInput(BaseModel):
    """周报模板里的一个字段（管理员可改标题/类型/选项/必填/顺序）。"""

    model_config = ConfigDict(populate_by_name=True)

    #: 空 = 新字段；带 key = 原地更新（改名不换 key，历史数据按 key 对齐）
    key: str | None = Field(default=None, max_length=64)
    title: str = Field(min_length=1, max_length=32)
    placeholder: str = Field(default="", max_length=200)
    required: bool = False
    #: text / number / select / multiselect / metric_table
    type: str = Field(default="text", max_length=16)
    options: list[str] = Field(default_factory=list)
    sheet_column: bool = Field(default=False, alias="sheetColumn")
    sort_order: int | None = Field(default=None, alias="sortOrder")


#: 兼容旧名字
TextSectionInput = FieldInput


class DeptConfigRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    extra_columns: list[str] = Field(default_factory=list, alias="extraColumns")
    metrics: list[MetricInput] = Field(default_factory=list)
    #: 新字段名（页面上的整张字段表：通用字段覆盖 + 部门字段）
    fields: list[FieldInput] | None = None
    #: 兼容旧字段名
    text_sections: list[FieldInput] = Field(
        default_factory=list, alias="textSections"
    )
    enabled: bool = True


class GeneralConfigRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    fields: list[FieldInput] = Field(default_factory=list)


# ─────────────────────────────────────────────────────────────────────────
# 权限
# ─────────────────────────────────────────────────────────────────────────


def _resolve_report_type(
    report_type: str = Query(
        default=REPORT_TYPE_DEPARTMENT,
        alias="reportType",
        description="department=主管周报（默认），employee=员工周报",
    ),
) -> str:
    """校验 ``reportType`` —— 只认主管/员工两套模板。

    不传时默认 ``department``，与 2026-12-09 的旧行为完全一致。
    """
    if report_type not in (REPORT_TYPE_DEPARTMENT, REPORT_TYPE_EMPLOYEE):
        raise HTTPException(
            status_code=400,
            detail="reportType 只能是 department 或 employee",
        )
    return report_type


def _require_manage(db: Session, user: Employee) -> None:
    """通用模板、主管周报部门模板：仅 HR / 系统管理员。"""
    if has_weekly_report_manage(db, user):
        return
    raise HTTPException(status_code=403, detail="仅HR与系统管理员可维护周报维度")


def _get_department(db: Session, department_id: str) -> Department:
    department = db.get(Department, department_id)
    if department is None:
        raise HTTPException(status_code=404, detail="部门不存在")
    return department


def _require_dept_or_manage(
    db: Session,
    user: Employee,
    department_id: str,
    report_type: str,
) -> Department:
    """部门模板写权限。

    - ``department``（主管周报）：仅 ``system:weekly-report:manage``；
    - ``employee``（员工周报）：HR / 管理员，或**本部门负责人**
      （``Department.leader_id == user.id``）。

    返回已取出的部门，避免调用方再查一次。
    """
    department = _get_department(db, department_id)
    if has_weekly_report_manage(db, user):
        return department
    if report_type == REPORT_TYPE_EMPLOYEE and department.leader_id == user.id:
        return department
    if report_type == REPORT_TYPE_EMPLOYEE:
        raise HTTPException(
            status_code=403, detail="仅本部门负责人或HR/系统管理员可维护员工模板"
        )
    raise HTTPException(status_code=403, detail="仅HR与系统管理员可维护周报维度")


# ─────────────────────────────────────────────────────────────────────────
# 端点
# ─────────────────────────────────────────────────────────────────────────


@router.get("/departments")
def list_department_configs(
    db: Session = Depends(get_db),
    user: Employee = Depends(get_current_user),
    report_type: str = Depends(_resolve_report_type),
) -> dict[str, Any]:
    """所有部门的周报配置概览（后台左侧列表）。

    ⚠️ 列表只能由 HR / 管理员看：部门负责人若也放行，就会暴露
    全部部门的员工模板。负责人在自己的编辑页用 ``GET /departments/{id}``。
    """
    _require_manage(db, user)
    departments = list(
        db.scalars(
            select(Department)
            .where(Department.active.is_(True))
            .order_by(Department.name)
        ).all()
    )
    items = []
    for department in departments:
        metrics = list_metrics(
            db, department.id, active_only=False, report_type=report_type
        )
        config = serialize_dept_config(db, department, report_type=report_type)
        items.append(
            {
                "departmentId": department.id,
                "departmentName": department.name,
                "enabled": config["enabled"],
                "extraColumns": config["extraColumns"],
                "metricCount": len(metrics),
                "textSectionCount": len(config["textSections"]),
                "fieldCount": len(config["fields"]),
                "publishedVersion": config["publishedVersion"],
                "hasUnpublishedChanges": config["hasUnpublishedChanges"],
            }
        )
    return {"items": items}


@router.get("/departments/{department_id}")
def get_department_config(
    department_id: str,
    db: Session = Depends(get_db),
    user: Employee = Depends(get_current_user),
    report_type: str = Depends(_resolve_report_type),
) -> dict[str, Any]:
    """某个部门的完整配置（后台右侧编辑区）。

    员工模板下本部门负责人可读自己的部门。
    """
    department = _require_dept_or_manage(
        db, user, department_id, report_type
    )
    return {
        "item": serialize_dept_config(
            db, department, report_type=report_type
        )
    }


@router.put("/departments/{department_id}")
def save_department_config(
    department_id: str,
    payload: DeptConfigRequest,
    db: Session = Depends(get_db),
    user: Employee = Depends(get_current_user),
    report_type: str = Depends(_resolve_report_type),
) -> dict[str, Any]:
    """保存**草稿**（不生效 —— 要调 ``/publish`` 才下发主管端）。

    ⚠️ 删掉的指标**只删配置行**；历史周报的实填值存在
    ``weekly_report_metric_value``（已带名称/目标/单位快照），不受影响。
    """
    department = _require_dept_or_manage(
        db, user, department_id, report_type
    )
    fields = payload.fields if payload.fields is not None else payload.text_sections
    replace_dept_config(
        db,
        department,
        extra_columns=payload.extra_columns,
        # ⚠️ by_alias=True —— 服务层按 "metricKey" 匹配已有指标，
        # 用字段名 "metric_key" 会匹配不上 ⇒ 每次保存都生成新 key，历史趋势断掉。
        metrics=[m.model_dump(by_alias=True) for m in payload.metrics],
        fields=[f.model_dump(by_alias=True) for f in fields],
        enabled=payload.enabled,
        report_type=report_type,
    )
    db.commit()
    logger.info(
        "周报模板草稿已保存 report_type=%s department_id=%s metric_count=%s field_count=%s operator=%s",
        report_type,
        department_id,
        len(payload.metrics),
        len(fields),
        user.id,
    )
    return {
        "item": serialize_dept_config(
            db, department, report_type=report_type
        )
    }


@router.post("/departments/{department_id}/publish")
def publish_department_config(
    department_id: str,
    db: Session = Depends(get_db),
    user: Employee = Depends(get_current_user),
    report_type: str = Depends(_resolve_report_type),
) -> dict[str, Any]:
    """把草稿发布成新版本 —— **主管端只认发布版本**。

    内容与上一版一致时不新增版本（避免反复点发布堆版本号）。
    员工模板下本部门负责人可发布自己的部门。
    """
    department = _require_dept_or_manage(
        db, user, department_id, report_type
    )
    before = latest_published(
        db, department.id, report_type=report_type
    )
    row = publish_dept_config(
        db, department, publisher_id=user.id, report_type=report_type
    )
    db.commit()
    logger.info(
        "周报模板已发布 report_type=%s department_id=%s version=%s created=%s operator=%s",
        report_type,
        department_id,
        row.version,
        before is None or before.id != row.id,
        user.id,
    )
    return {
        "item": serialize_dept_config(
            db, department, report_type=report_type
        )
    }


@router.get("/general")
def get_general_config(
    db: Session = Depends(get_db),
    user: Employee = Depends(get_current_user),
    report_type: str = Depends(_resolve_report_type),
) -> dict[str, Any]:
    """通用字段模板（所有部门继承的那一套）—— 后台编辑区用。

    ⚠️ 员工通用字段同样只有 HR / 管理员可改；部门负责人 403。
    """
    _require_manage(db, user)
    return {"item": serialize_general_config(db, report_type=report_type)}


@router.put("/general")
def save_general_config(
    payload: GeneralConfigRequest,
    db: Session = Depends(get_db),
    user: Employee = Depends(get_current_user),
    report_type: str = Depends(_resolve_report_type),
) -> dict[str, Any]:
    """保存通用字段**草稿**（不生效，要调 ``/general/publish``）。"""
    _require_manage(db, user)
    replace_general_fields(
        db,
        [f.model_dump(by_alias=True) for f in payload.fields],
        report_type=report_type,
    )
    db.commit()
    logger.info(
        "周报通用字段草稿已保存 report_type=%s field_count=%s operator=%s",
        report_type,
        len(payload.fields),
        user.id,
    )
    return {"item": serialize_general_config(db, report_type=report_type)}


@router.post("/general/publish")
def publish_general_config(
    db: Session = Depends(get_db),
    user: Employee = Depends(get_current_user),
    report_type: str = Depends(_resolve_report_type),
) -> dict[str, Any]:
    """发布通用字段 —— 所有部门继承的字段立刻按这一版显示。

    ⚠️ 部门自己的字段/指标仍要各自发布；通用字段只是「公共那一层」。
    """
    _require_manage(db, user)
    before = latest_general_version(db, report_type=report_type)
    row = publish_general_fields(
        db, publisher_id=user.id, report_type=report_type
    )
    db.commit()
    logger.info(
        "周报通用字段已发布 report_type=%s version=%s created=%s operator=%s",
        report_type,
        row.version,
        before is None or before.id != row.id,
        user.id,
    )
    return {"item": serialize_general_config(db, report_type=report_type)}


@router.get("/my")
def get_my_department_config(
    db: Session = Depends(get_db),
    user: Employee = Depends(get_current_user),
    report_type: str = Depends(_resolve_report_type),
) -> dict[str, Any]:
    """主管/员工端读取自己部门的**已发布**配置 —— 动态渲染周报。

    登录即可读，但只能读自己部门的；读的是最新发布快照，
    管理员改了草稿没发布时这里看不到（发布才生效）。
    ``reportType`` 决定读主管模板还是员工模板。
    """
    department_id = getattr(user, "department_id", None)
    if not department_id:
        raise HTTPException(status_code=400, detail="当前账号未归属部门")
    department = db.get(Department, department_id)
    if department is None:
        raise HTTPException(status_code=404, detail="部门不存在")
    config = serialize_effective_config(
        db, department, report_type=report_type
    )
    config["metrics"] = [m for m in config["metrics"] if m["active"]]
    return {"item": config}
