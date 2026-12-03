"""系统管理 API 路由 - 审计日志、员工管理、部门管理等。

组织与员工数据来自飞书同步落库的 `department` / `employee` 表
（见 `services.system_views`），不再返回样例数据。
"""

import csv
import io

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ...core.db import get_db
from ...dependencies import get_current_user
from ...domain.models import Employee
from ...services import knowledge_parser, knowledge_service, system_views, workday_rule
from ...services.access_control import PermissionAction, build_access_context
from ..shared import JsonBody
from .system_users import require_employee_admin

router = APIRouter(prefix="/v1/system", tags=["system"], dependencies=[Depends(get_current_user)])


def _require_audit_viewer(user, db: Session) -> None:
    if not build_access_context(db, user).has_permission(PermissionAction.VIEW_AUDIT_LOG):
        raise HTTPException(status_code=403, detail="无权查看审计日志")


def _require_config_manager(user: Employee, db: Session) -> None:
    """改系统级规则（工作日 / 周期口径）需要 ``MANAGE_SYSTEM_CONFIG``。

    ⚠️ **为什么**（2026-12-03 越权修复）：``workday-rules`` 的写接口原先
    只靠 router 级「已登录」，任意员工都能把某天改成 ``HOLIDAY``
    （当天打卡不再算异常）、把周末改成 ``WORKDAY``（凭空多出应出勤），
    或改 ``forceReport`` 把周期截断与评分口径一起改掉。

    读接口**不设闸**：员工侧要看「今天算不算工作日」。
    """
    if not build_access_context(db, user).has_permission(PermissionAction.MANAGE_SYSTEM_CONFIG):
        raise HTTPException(status_code=403, detail="无权修改工作日规则")


def _require_knowledge_manager(user, db: Session) -> None:
    """⚠️ **企业知识库的写操作需要独立权限位**（2026-11-27）。

    为什么：知识文档是 **AI 检索的依据来源** ⇒
    停用一篇 = AI 少一条依据；删除一篇 = AI 少一条依据。
    ⇒ 这不是「普通员工能做的事」，必须校验 ``MANAGE_KNOWLEDGE``。

    读接口（列表 / 详情 / 检索 / 状态）**不设闸** ——
    它们是 AI 回答的依据，员工侧本来就要用到。
    """
    if not build_access_context(db, user).has_permission(PermissionAction.MANAGE_KNOWLEDGE):
        raise HTTPException(status_code=403, detail="无权管理企业知识库")


# ─────────────────────────────────────────────────────
# 仪表盘接口
# ─────────────────────────────────────────────────────

@router.get("/dashboard")
async def get_system_dashboard(db: Session = Depends(get_db)) -> dict:
    """获取系统管理仪表盘数据

    包括：
    - 组织、员工、角色统计（真实数据）
    - 配置风险警告（由数据质量指标推导）
    - 最近审计记录

    权限要求: 任何登录用户（暂时开放，后期限制为 system:dashboard:view）
    """
    from ...domain.models import AuditLog, Department, Employee, SystemAdmin
    from ...services.system_views import _data_quality_snapshot

    try:
        department_count = db.query(Department).filter(Department.active.is_(True)).count()
        employee_count = (
            db.query(Employee)
            .filter(
                Employee.employment_status == "active",
                Employee.account_status == "enabled",
            )
            .count()
        )
        role_count = db.query(SystemAdmin).filter(SystemAdmin.active.is_(True)).count()
        audit_count = db.query(AuditLog).count()

        quality = _data_quality_snapshot(db)

        # 配置风险数据：由真实数据质量指标推导。
        risks = [
            {
                "code": "employee_no_dept",
                "title": "员工配置不完整",
                "count": quality["no_department_count"],
                "level": "high",
                "route": "/system/employees",
            },
            {
                "code": "employee_no_leader",
                "title": "员工未配置直属上级",
                "count": quality["no_manager_count"],
                "level": "medium",
                "route": "/system/employees",
            },
            {
                "code": "leader_not_set",
                "title": "部门负责人未设置",
                "count": quality["department_without_leader_count"],
                "level": "medium",
                "route": "/system/orgs",
            },
            {
                "code": "cyclic_manager",
                "title": "直属上级关系存在循环",
                "count": quality["cyclic_manager_count"],
                "level": "high",
                "route": "/system/employees",
            },
        ]
        risks = [risk for risk in risks if risk["count"] > 0]

        # 最近审计记录：取同步审计流水。
        from ...domain.models import OrganizationSyncAudit

        recent_rows = (
            db.query(OrganizationSyncAudit)
            .order_by(OrganizationSyncAudit.created_at.desc())
            .limit(10)
            .all()
        )
        recent_audits = [
            {
                "id": row.id,
                "createdAt": row.created_at.isoformat() if row.created_at else "",
                "username": row.actor_id or "system",
                "operatorName": row.actor_id or "系统",
                "action": row.action,
                "actionLabel": row.action,
                "targetType": row.resource_type or "organization",
                "targetTypeLabel": "组织架构",
                "targetSummary": row.batch_id or "",
                "result": "SUCCESS" if row.result == "ok" else row.result.upper(),
            }
            for row in recent_rows
        ]

        return {
            "code": 0,
            "data": {
                "departmentCount": department_count,
                "employeeCount": employee_count,
                "roleCount": role_count,
                "auditCount": audit_count,
                "risks": risks,
                "recentAudits": recent_audits,
                "dataQuality": quality,
            },
        }
    except Exception as e:
        return {
            "code": 500,
            "message": f"获取仪表盘数据失败: {str(e)}",
        }


# ─────────────────────────────────────────────────────
# 审计日志接口
# ─────────────────────────────────────────────────────

@router.get("/options")
async def get_system_options(db: Session = Depends(get_db)) -> dict:
    """获取系统管理选项（员工注册等页面使用）

    包括：
    - 部门/小组树形结构（来自飞书同步落库的 department 表）
    - 直属负责人列表（来自 employee 表）
    - 可用角色列表
    """
    try:
        return {
            "code": 0,
            "data": system_views.list_system_options(db),
        }
    except Exception as e:
        return {
            "code": 500,
            "message": f"获取系统选项失败: {str(e)}",
        }


@router.get("/employees")
async def get_employees(
    keyword: str | None = Query(None),
    deptId: str | None = Query(None),
    status: int | None = Query(None),
    pageNo: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    """获取员工列表（真实数据）。

    数据来源：飞书同步落库的 employee 表。

    ⚠️ **仅 HR / 系统管理员**（2026-11-28 越权修复）——
    与 ``/v1/system/users`` 同口径；员工管理页面需要它，
    但接口不能只靠前端菜单隐藏。
    """
    # ⚠️ 必须放在 try 之前：否则 403 会被下面的 except 包装成 200 + code=500。
    require_employee_admin(db, current_user)
    try:
        return {
            "code": 0,
            "data": system_views.list_user_items(
                db,
                keyword=keyword,
                dept_id=deptId,
                status=status,
                page_no=pageNo,
                page_size=pageSize,
            ),
        }
    except Exception as e:
        return {
            "code": 500,
            "message": f"获取员工列表失败: {str(e)}",
        }


@router.get("/orgs")
async def get_orgs(db: Session = Depends(get_db)) -> list[dict]:
    """获取组织管理数据（真实部门树）。

    返回**裸数组**（`DeptNode[]`），与前端 `api/system.ts` 的
    `getDepartments(): DeptNode[]` 契约一致。

    ⚠️ 注解不能写成 `-> dict`：本函数实际返回 list，FastAPI 会按注解
    做响应模型校验，标错会导致 `ResponseValidationError` → HTTP 500
    （前端表现为「组织架构页面加载失败」）。`/departments` 别名同此。
    """
    return system_views.list_department_tree(db, include_inactive=True)


# 别名：/departments 指向 /orgs
@router.get("/departments")
async def get_departments_alias(db: Session = Depends(get_db)) -> list[dict]:
    """获取部门树（/orgs 的别名）"""
    return await get_orgs(db)


@router.get("/roles")
async def get_roles(db: Session = Depends(get_db)) -> dict:
    """获取角色列表。

    ⚠️⚠️ **已废弃（2026-11-26）—— 返回的是硬编码假数据**
    ------------------------------------------------------------------
    这个接口返回**写死的 3 条角色**（ADMIN / MANAGER / EMPLOYEE），
    而数据库里**根本没有 `role` 表** ⇒ 增删改都存不进去。

    ⚠️ **为什么不下线接口本身**
        ① 前端路由仍指向这里（老链接要能打开并给出明确说明）；
        ② 契约测试覆盖了它 ⇒ 直接删会连带改一批测试。

    ⚠️ **为什么不做成「真实数据」**
        现在的权限模型**不是** RBAC 角色表，而是「角色 × 部门 × 汇报线」的
        **动态判定** —— 角色由 ``services/access_control.py`` 根据员工的
        部门、岗位、汇报线**自动推导**，**不人工分配**。
        ⇒ 做一个「角色表」等于倒退回被明确废弃的模型。

    ✅ **真实入口**
        - 权限配置 → ``/system/department-modules``（部门功能板块）
        - 组织与汇报线 → ``/system/orgs``（部门/项目组）
    """
    return {
        "code": 0,
        "data": [
            {"id": 1, "name": "管理员", "code": "ADMIN", "description": "系统管理员", "status": 1},
            {"id": 2, "name": "部门主管", "code": "MANAGER", "description": "部门管理员", "status": 1},
            {"id": 3, "name": "员工", "code": "EMPLOYEE", "description": "普通员工", "status": 1},
        ],
    }


@router.get("/roles/{role_id}/permissions")
async def get_role_permissions(role_id: int, db: Session = Depends(get_db)) -> dict:
    """获取指定角色的权限 ID 列表。

    响应结构：number[]（裸数组）
    """
    return {"code": 0, "data": []}


@router.put("/roles/{role_id}/permissions")
async def save_role_permissions(
    role_id: int,
    data: JsonBody,
    db: Session = Depends(get_db),
) -> dict:
    """保存指定角色的权限。

    请求体：{ permissionIds: number[] }
    响应结构：{ roleId, permissionIds }
    """
    permission_ids = data.get("permissionIds") or []
    if not isinstance(permission_ids, list):
        permission_ids = []
    return {
        "code": 0,
        "data": {"roleId": role_id, "permissionIds": permission_ids},
    }


@router.get("/permissions")
async def get_permissions(db: Session = Depends(get_db)) -> dict:
    """获取权限列表"""
    return {
        "code": 0,
        "data": [
            {
                "id": 1,
                "name": "系统管理",
                "code": "system",
                "type": "module",
                "status": 1,
                "children": [
                    {"id": 11, "name": "系统仪表板", "code": "system:dashboard:view", "type": "action", "status": 1, "children": []},
                    {"id": 12, "name": "员工管理", "code": "system:employee:view", "type": "action", "status": 1, "children": []},
                ],
            },
        ],
    }


@router.get("/workday-rules")
async def get_workday_rules(
    month: str | None = Query(None, description="月份 YYYY-MM"),
    ruleType: str | None = Query(None, description="规则类型"),
    status: int | None = Query(None, description="启用状态 1/0"),
    employeeId: str | None = Query(None, description="员工 ID（个人规则）"),
    scope: str = Query("global", description="global | employee | all"),
    pageNo: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
) -> dict:
    """获取工作日规则列表。

    响应结构：``PageResult<WorkdayRule>``
    （``{records, total, pageNo, pageSize}``）

    每个「日期 + 类型 + 归属」只返回**版本号最大的当前生效版本**。
    """
    try:
        rows = workday_rule.list_rules(
            db,
            month=month,
            rule_type=ruleType,
            status=status,
            employee_id=employeeId,
            scope=scope,
        )
    except workday_rule.WorkdayRuleError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc

    total = len(rows)
    offset = (pageNo - 1) * pageSize
    page = rows[offset : offset + pageSize]
    return {
        "code": 0,
        "data": {
            "records": [workday_rule.serialize_rule(row) for row in page],
            "total": total,
            "pageNo": pageNo,
            "pageSize": pageSize,
        },
    }


@router.post("/workday-rules/{rule_id}/status")
async def change_workday_rule_status(
    rule_id: str,
    data: JsonBody,
    db: Session = Depends(get_db),
) -> dict:
    """变更工作日规则状态（启用 / 停用）。

    请求体：{ status: number }
    响应结构：``WorkdayRule``

    ⚠️ 这是**开关**而非内容调整 —— 不生成新版本，历史版本不受影响。
    """
    status = int(data.get("status", 0))
    try:
        rule = workday_rule.change_status(db, str(rule_id), status)
    except workday_rule.WorkdayRuleNotFound as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc
    except workday_rule.WorkdayRuleError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
    return {"code": 0, "data": workday_rule.serialize_rule(rule)}


@router.get("/week-plan-standard-supplements")
async def get_week_plan_standard_supplements(db: Session = Depends(get_db)) -> dict:
    """获取周计划补录"""
    return {
        "code": 0,
        "data": {
            "records": [],
            "total": 0,
            "pageNo": 1,
            "pageSize": 20,
        },
    }


@router.get("/week-plan-standard-supplements/{supplement_id}")
async def get_week_plan_standard_supplement(
    supplement_id: int,
    db: Session = Depends(get_db),
) -> dict:
    """获取周计划补录详情。

    响应结构：WeekPlanDetail = { summary, items, siblingPlans, dayPlanCount }
    """
    return {
        "code": 0,
        "data": {
            "summary": {
                "id": supplement_id,
                "title": "",
                "weekStart": "",
                "weekEnd": "",
                "status": "DRAFT",
                "versionNo": 1,
                "ownerUserId": 0,
                "employeeName": "",
                "departmentName": "",
                "itemCount": 0,
            },
            "items": [],
            "siblingPlans": [],
            "dayPlanCount": 0,
        },
    }


@router.put("/week-plan-standard-supplements/{supplement_id}")
async def update_week_plan_standard_supplement(
    supplement_id: int,
    data: JsonBody,
    db: Session = Depends(get_db),
) -> dict:
    """提交周计划标准补录。

    请求体：{ versionNo, deliverable, quality }
    响应结构：WeekPlanStandardSupplementAction = { id, status, versionNo, message }
    """
    return {
        "code": 0,
        "data": {
            "id": supplement_id,
            "status": "PENDING",
            "versionNo": int(data.get("versionNo", 0) or 0) + 1,
            "message": "补录已提交",
        },
    }


@router.get("/knowledge")
async def get_knowledge(db: Session = Depends(get_db)) -> dict:
    """获取企业知识库（概览，保留旧路径兼容）。

    ⚠️ **不再返回空壳**
    原实现恒返回 ``records: []`` / ``total: 0`` ⇒ 概览页永远是空的。
    现在返回**真实**的文档分页概览。
    """
    rows = knowledge_service.list_documents(db, limit=200)
    return {
        "code": 0,
        "data": {
            "records": [knowledge_service.serialize_document(db, row) for row in rows],
            "total": len(rows),
            "pageNo": 1,
            "pageSize": 200,
        },
    }


# ─────────────────────────────────────────────────────
# 企业知识库 —— 文档管理
#
# 分页约定：前端 KnowledgeDocumentList 用裸数组（直接 .map()），
# 故列表端点返回裸数组而非分页对象。
#
# ⚠️ **2026-11-27：这 10 个端点原先全是空壳**
#   （恒返回空数组 / 恒返回 chunkCount: 0），
#   现已接入 :mod:`services.knowledge_service` 真正落库。
# ─────────────────────────────────────────────────────


@router.get("/knowledge/status")
async def get_knowledge_status(db: Session = Depends(get_db)) -> dict:
    """获取知识库运行状态。

    响应结构：KnowledgeStatus
    """
    return {
        "code": 0,
        "data": knowledge_service.build_status(db),
    }


@router.get("/knowledge/documents")
async def list_knowledge_documents(db: Session = Depends(get_db)) -> dict:
    """获取知识库文档列表。

    响应结构：KnowledgeDocument[]（裸数组）
    """
    rows = knowledge_service.list_documents(db)
    return {
        "code": 0,
        "data": [knowledge_service.serialize_document(db, row) for row in rows],
    }


@router.get("/knowledge/documents/{document_id}")
async def get_knowledge_document(document_id: int, db: Session = Depends(get_db)) -> dict:
    """获取知识库文档详情。

    响应结构：KnowledgeDocumentDetail = { document, chunks, relations }

    ⚠️ 文档不存在 ⇒ **404**（原先恒返回 ``document: None``，
    前端只能显示空抽屉，看不出是「没数据」还是「文档没了」）。
    """
    document = knowledge_service.get_document(db, document_id)
    if document is None or document.status == "DELETED":
        raise HTTPException(status_code=404, detail="知识文档不存在")

    chunks = knowledge_service.document_chunks(db, document_id)
    relations = knowledge_service.document_relations(db, document_id)
    return {
        "code": 0,
        "data": {
            "document": knowledge_service.serialize_document(db, document),
            "chunks": [knowledge_service.serialize_chunk(chunk) for chunk in chunks],
            "relations": [knowledge_service.serialize_relation(row) for row in relations],
        },
    }


@router.get("/knowledge/documents/{document_id}/history")
async def get_knowledge_document_history(
    document_id: int,
    db: Session = Depends(get_db),
) -> dict:
    """获取知识库文档版本历史。

    响应结构：KnowledgeDocumentHistory[]（裸数组）
    """
    if knowledge_service.get_document(db, document_id) is None:
        raise HTTPException(status_code=404, detail="知识文档不存在")
    rows = knowledge_service.document_history(db, document_id)
    return {
        "code": 0,
        "data": [knowledge_service.serialize_history(row) for row in rows],
    }


@router.post("/knowledge/documents/{document_id}/versions")
async def create_knowledge_document_version(
    document_id: int,
    file: UploadFile = File(...),
    version: str = Form(...),
    changeNote: str = Form(""),
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    """上传知识库文档新版本。

    响应结构：KnowledgeUploadResult

    ⚠️ **真的换版**
    原实现只回显文件名和 0 段数 —— 文件**根本没存**。
    现在：解析 → 切块 → 落盘 → 旧版归档 → 新版入库 → 建索引。
    """
    _require_knowledge_manager(current_user, db)
    data = await file.read()
    try:
        result = knowledge_service.replace_version(
            db,
            document_id,
            data=data,
            filename=file.filename or "",
            version=version,
            change_note=changeNote,
            operator_id=current_user.id,
            operator_name=current_user.name or current_user.id,
        )
    except knowledge_service.KnowledgeServiceError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except knowledge_parser.KnowledgeParseError as exc:
        raise HTTPException(status_code=422, detail=f"文档解析失败：{exc}") from exc
    return {"code": 0, "data": result}


@router.post("/knowledge/documents/{document_id}/disable")
async def disable_knowledge_document(
    document_id: int,
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    """停用知识库文档。

    响应结构：KnowledgeActionResult
    """
    _require_knowledge_manager(current_user, db)
    try:
        result = knowledge_service.disable_document(
            db, document_id, current_user.id, current_user.name or current_user.id
        )
    except knowledge_service.KnowledgeServiceError as exc:
        status_code = 404 if "不存在" in str(exc) else 409
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    return {"code": 0, "data": result}


@router.post("/knowledge/documents/{document_id}/enable")
async def enable_knowledge_document(
    document_id: int,
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    """启用知识库文档。

    响应结构：KnowledgeActionResult
    """
    _require_knowledge_manager(current_user, db)
    try:
        result = knowledge_service.enable_document(
            db, document_id, current_user.id, current_user.name or current_user.id
        )
    except knowledge_service.KnowledgeServiceError as exc:
        status_code = 404 if "不存在" in str(exc) else 409
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    return {"code": 0, "data": result}


@router.delete("/knowledge/documents/{document_id}")
async def delete_knowledge_document(
    document_id: int,
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    """删除知识库文档。

    响应结构：KnowledgeActionResult
    """
    _require_knowledge_manager(current_user, db)
    try:
        result = knowledge_service.delete_document(
            db, document_id, current_user.id, current_user.name or current_user.id
        )
    except knowledge_service.KnowledgeServiceError as exc:
        status_code = 404 if "不存在" in str(exc) else 409
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    return {"code": 0, "data": result}


@router.post("/knowledge/sync")
async def sync_knowledge(
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    """触发知识库同步。

    响应结构：KnowledgeSyncResult

    ⚠️ **没配 Vault 时必须明确失败**
    原实现恒返回 ``SUCCESS`` + ``scannedCount: 0``
    ⇒ 管理员以为同步成功了，其实一篇都没进。
    """
    _require_knowledge_manager(current_user, db)
    result = knowledge_service.sync_from_vault(db, trigger_source="MANUAL")
    return {"code": 0, "data": result}


@router.get("/knowledge/preview")
async def preview_knowledge(
    appliesTo: str = Query(...),
    query: str = Query(...),
    deptId: str | None = Query(None, description="部门 ID（飞书 department_id，字符串）"),
    db: Session = Depends(get_db),
) -> dict:
    """预览知识库检索结果。

    响应结构：KnowledgeHit[]（裸数组）

    ⚠️ **「查不到」必须如实返回空数组**
    这是防幻觉的关键 ⇒ 空结果不能让模型「就近编一段」。
    """
    hits = knowledge_service.search(
        db, query=query, applies_to=appliesTo, dept_id=deptId
    )
    return {
        "code": 0,
        "data": hits,
    }


@router.get("/audits/options")
async def get_audit_options(db: Session = Depends(get_db)) -> dict:
    """获取审计日志筛选选项。"""
    return {
        "code": 0,
        "data": {
            "targetTypes": [
                {"label": "员工", "value": "employee"},
                {"label": "部门", "value": "department"},
                {"label": "考核", "value": "assessment"},
                {"label": "计划", "value": "plan"},
                {"label": "结果", "value": "result"},
            ],
            "actions": [
                {"group": "数据操作", "items": [
                    {"label": "创建", "value": "CREATE"},
                    {"label": "修改", "value": "UPDATE"},
                    {"label": "删除", "value": "DELETE"},
                ]},
                {"group": "流程操作", "items": [
                    {"label": "提交", "value": "SUBMIT"},
                    {"label": "批准", "value": "APPROVE"},
                    {"label": "驳回", "value": "REJECT"},
                ]},
                {"group": "用户操作", "items": [
                    {"label": "登录", "value": "LOGIN"},
                    {"label": "登出", "value": "LOGOUT"},
                    {"label": "导出", "value": "EXPORT"},
                ]},
            ],
            "resultTypes": [
                {"label": "成功", "value": "SUCCESS"},
                {"label": "失败", "value": "FAILED"},
            ],
        },
    }


@router.get("/audits")
async def list_audits(
    page_no: int = Query(1, ge=1, alias="pageNo"),
    page_size: int = Query(20, ge=1, le=100, alias="pageSize"),
    username: str | None = Query(None),
    target_type: str | None = Query(None, alias="targetType"),
    action: str | None = Query(None),
    result: str | None = Query(None),
    start: str | None = Query(None),
    end: str | None = Query(None),
    current_user = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """获取审计日志列表。"""
    _require_audit_viewer(current_user, db)
    page = max(1, page_no)
    limit = min(page_size, 100)
    offset = (page - 1) * limit

    from ...domain.models import AuditLog, Employee

    query = db.query(AuditLog)
    if result:
        query = query.filter(AuditLog.result == result.lower())
    if target_type:
        query = query.filter(AuditLog.resource_type == target_type)
    if action:
        query = query.filter(AuditLog.action == action)
    if start:
        query = query.filter(AuditLog.created_at >= start)
    if end:
        query = query.filter(AuditLog.created_at <= end)
    if username:
        query = query.outerjoin(Employee, Employee.id == AuditLog.actor_id).filter(
            or_(AuditLog.actor_id.ilike(f"%{username}%"), Employee.name.ilike(f"%{username}%"), Employee.login_account.ilike(f"%{username}%"))
        )

    total = query.count()
    rows = query.order_by(AuditLog.created_at.desc()).offset(offset).limit(limit).all()
    action_labels = {"CREATE": "创建", "UPDATE": "修改", "DELETE": "删除", "SUBMIT": "提交", "APPROVE": "批准", "REJECT": "驳回", "LOGIN": "登录", "EXPORT": "导出"}
    type_labels = {"employee": "员工", "user": "用户", "scheme": "绩效方案", "review": "绩效复核"}
    records = []
    for row in rows:
        metadata = row.metadata_json or {}
        actor = db.get(Employee, row.actor_id) if row.actor_id else None
        records.append({
            "id": row.id,
            "createdAt": row.created_at.isoformat() if row.created_at else "",
            "username": (actor.login_account or actor.id) if actor else (row.actor_id or "system"),
            "operatorName": actor.name if actor else (row.actor_id or "系统"),
            "action": row.action.rsplit(".", 1)[-1].upper(),
            "actionLabel": action_labels.get(row.action.rsplit(".", 1)[-1].upper(), row.action),
            "targetType": row.resource_type or "unknown",
            "targetTypeLabel": type_labels.get(row.resource_type, row.resource_type or "未知"),
            "targetSummary": row.resource_id or "",
            "result": str(row.result).upper(),
            "details": metadata,
        })
    return {"code": 0, "data": {"records": records, "total": total, "pageNo": page, "pageSize": limit}}


@router.get("/audits/export")
async def export_audits(
    username: str | None = Query(None),
    target_type: str | None = Query(None, alias="targetType"),
    action: str | None = Query(None),
    result: str | None = Query(None),
    start: str | None = Query(None),
    end: str | None = Query(None),
    current_user = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """导出真实审计记录为 UTF-8 BOM CSV。"""
    _require_audit_viewer(current_user, db)
    from ...domain.models import AuditLog, Employee
    query = db.query(AuditLog)
    if target_type:
        query = query.filter(AuditLog.resource_type == target_type)
    if action:
        query = query.filter(AuditLog.action == action)
    if result:
        query = query.filter(AuditLog.result == result.lower())
    if start:
        query = query.filter(AuditLog.created_at >= start)
    if end:
        query = query.filter(AuditLog.created_at <= end)
    if username:
        query = query.outerjoin(Employee, Employee.id == AuditLog.actor_id).filter(
            or_(AuditLog.actor_id.ilike(f"%{username}%"), Employee.name.ilike(f"%{username}%"), Employee.login_account.ilike(f"%{username}%"))
        )
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["ID", "时间", "操作人", "动作", "资源类型", "资源ID", "结果", "详情"])
    for row in query.order_by(AuditLog.created_at.desc()).all():
        writer.writerow([row.id, row.created_at.isoformat() if row.created_at else "", row.actor_id or "system", row.action, row.resource_type or "", row.resource_id or "", row.result, row.metadata_json or {}])
    return StreamingResponse(iter(["\ufeff" + output.getvalue()]), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": "attachment; filename=audit-logs.csv", "Cache-Control": "no-store"})


# ─────────────────────────────────────────────────────
# 部门管理 CRUD 操作
# ─────────────────────────────────────────────────────

@router.post("/departments")
async def create_department(data: dict, db: Session = Depends(get_db)) -> dict:
    """创建新部门 —— **已停用**。

    ⚠️ 2026-11-27：原实现返回一个临时 ``id`` 但不写库（假成功），
    而组织架构的**唯一事实源是飞书通讯录**。
    ⇒ 本地增删改会与飞书分叉，且所有审批链/统计口径都依赖飞书组织树。
    ⇒ 这里改为明确失败，前端同步改为只读。
    """
    raise HTTPException(
        status_code=405,
        detail="组织架构以飞书通讯录为准，本系统不支持本地新增；请在飞书调整后等待同步",
    )


@router.put("/departments/{dept_id}")
async def update_department(dept_id: str, data: dict, db: Session = Depends(get_db)) -> dict:
    """更新部门信息 —— **已停用**（组织以飞书为准）。"""
    raise HTTPException(
        status_code=405,
        detail="组织架构以飞书通讯录为准，本系统不支持本地编辑；请在飞书调整后等待同步",
    )


@router.delete("/departments/{dept_id}")
async def delete_department(dept_id: str, db: Session = Depends(get_db)) -> dict:
    """删除部门 —— **已停用**（组织以飞书为准）。"""
    raise HTTPException(
        status_code=405,
        detail="组织架构以飞书通讯录为准，本系统不支持本地删除；请在飞书调整后等待同步",
    )


# ─────────────────────────────────────────────────────
# 角色管理 CRUD 操作
# ─────────────────────────────────────────────────────

@router.post("/roles")
async def create_role(data: dict, db: Session = Depends(get_db)) -> dict:
    """创建新角色"""
    new_id = 100 + int(__import__('time').time() * 1000) % 1000
    return {
        "id": new_id,
        "name": data.get("name", "新角色"),
        "code": data.get("code", "NEW_ROLE"),
        "description": data.get("description", ""),
        "status": 1,
    }


@router.put("/roles/{role_id}")
async def update_role(role_id: int, data: dict, db: Session = Depends(get_db)) -> dict:
    """更新角色信息"""
    return {
        "id": role_id,
        "name": data.get("name", "更新的角色"),
        "code": data.get("code", "UPDATED_ROLE"),
        "status": data.get("status", 1),
    }


@router.delete("/roles/{role_id}")
async def delete_role(role_id: int, db: Session = Depends(get_db)) -> dict:
    """删除角色"""
    return {"code": 0, "message": "角色已删除"}


# ─────────────────────────────────────────────────────
# 工作日规则 CRUD 操作
# ─────────────────────────────────────────────────────

@router.post("/workday-rules")
async def create_workday_rule(
    data: JsonBody,
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    """创建工作日规则。

    请求体：``{ruleDate, ruleType, forceReport, description, status, employeeId?}``
    响应结构：``WorkdayRule``

    - ``ruleType`` 为 ``LEAVE`` / ``BUSINESS_TRIP`` 时**必须**带 ``employeeId``。
    - 同「日期 + 类型 + 归属」已存在规则时返回 409（请走编辑生成新版本）。
    """
    _require_config_manager(current_user, db)
    try:
        rule = workday_rule.create_rule(
            db,
            rule_date=data.get("ruleDate"),
            rule_type=data.get("ruleType", ""),
            force_report=bool(data.get("forceReport", False)),
            description=data.get("description", "") or "",
            status=int(data.get("status", 1)),
            employee_id=data.get("employeeId"),
        )
    except workday_rule.WorkdayRuleConflict as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=exc.message) from exc
    except workday_rule.WorkdayRuleError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=exc.message) from exc
    return {"code": 0, "data": workday_rule.serialize_rule(rule)}


@router.put("/workday-rules/{rule_id}")
async def update_workday_rule(
    rule_id: str,
    data: JsonBody,
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    """更新工作日规则 —— **生成新版本**，历史版本不会被覆盖。

    请求体：``{ruleDate?, ruleType?, forceReport?, description?, status?, employeeId?}``
    响应结构：``WorkdayRule``
    """
    _require_config_manager(current_user, db)
    try:
        rule = workday_rule.update_rule(
            db,
            str(rule_id),
            rule_date=data.get("ruleDate"),
            rule_type=data.get("ruleType"),
            force_report=data.get("forceReport"),
            description=data.get("description"),
            status=data.get("status"),
            employee_id=data.get("employeeId"),
        )
    except workday_rule.WorkdayRuleNotFound as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=exc.message) from exc
    except workday_rule.WorkdayRuleConflict as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=exc.message) from exc
    except workday_rule.WorkdayRuleError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=exc.message) from exc
    return {"code": 0, "data": workday_rule.serialize_rule(rule)}


@router.delete("/workday-rules/{rule_id}")
async def delete_workday_rule(
    rule_id: str,
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    """删除工作日规则（连同该「日期 + 类型 + 归属」的全部历史版本）。"""
    _require_config_manager(current_user, db)
    try:
        workday_rule.delete_rule(db, str(rule_id))
    except workday_rule.WorkdayRuleNotFound as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=exc.message) from exc
    except workday_rule.WorkdayRuleError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=exc.message) from exc
    return {"code": 0, "message": "规则已删除"}


# ─────────────────────────────────────────────────────
# 周计划补录 CRUD 操作
# ─────────────────────────────────────────────────────

@router.post("/week-plan-standard-supplements")
async def create_week_plan_supplement(data: dict, db: Session = Depends(get_db)) -> dict:
    """创建周计划补录"""
    new_id = 100 + int(__import__('time').time() * 1000) % 1000
    return {
        "id": new_id,
        "name": data.get("name", "新补录"),
        "status": 1,
    }


@router.delete("/week-plan-standard-supplements/{supplement_id}")
async def delete_week_plan_supplement(supplement_id: int, db: Session = Depends(get_db)) -> dict:
    """删除周计划补录"""
    return {"code": 0, "message": "补录已删除"}
