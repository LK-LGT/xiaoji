"""员工生命周期（入职—试用—转正—离职）本地状态机与公共工具（2026-12-30）。

本模块只做**本地 employee 表**的状态与字段联动，不调用飞书接口：

- 常量：生命周期阶段取值；
- 日期换算：转正日期 = 入职日期 + 试用期（月）；
- 待入职信息台账行 → 办理入职预填资料；
- 本地员工匹配：飞书 open_id → 手机号 → 唯一姓名；
- 转正 / 离职审批通过后的本地联动（由 ``hr_ledger_apply`` 调用）；
- 试用期列表查询（供转正看板与转正提醒使用）。

口径：
- 存量员工 ``lifecycle_stage`` 为 NULL，表示未纳管，不进入试用期看板与提醒；
- 转正联动不覆盖「已离职」员工；离职联动会禁用账号并递增 token_version；
- 账号停用/启用统一走 :func:`sync_identity_activation`。
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..core.config import settings
from ..domain.models import Department, Employee, ProbationReminderLog
from .access_control import PermissionAction, build_access_context
from .offboarding_policy import should_disable_identity

logger = logging.getLogger(__name__)

# ── 生命周期阶段 ──────────────────────────────────────────────────────
STAGE_PROBATION = "probation"
STAGE_REGULAR = "regular"
STAGE_RESIGNED = "resigned"

#: 飞书《员工在职花名册》「员工状态」取值
ROSTER_STATUS_PROBATION = "试用期"
ROSTER_STATUS_REGULAR = "在职"
ROSTER_STATUS_RESIGNED = "已离职"

#: 飞书《待入职信息》数据表
PENDING_TABLE_ID = "tblMyl24BprzaeL7"

_CST = timezone(timedelta(hours=8))


# ─────────────────────────────────────────────────────────────────
# 日期工具
# ─────────────────────────────────────────────────────────────────


def add_months(start: date, months: int) -> date:
    """日期加 N 个月；目标月没有对应日时取该月最后一天（1/31 + 1 月 → 2/28）。"""
    total = (start.year * 12 + (start.month - 1)) + int(months)
    year, month0 = divmod(total, 12)
    month = month0 + 1
    if month == 12:
        next_month_first = date(year + 1, 1, 1)
    else:
        next_month_first = date(year, month + 1, 1)
    last_day = (next_month_first - timedelta(days=1)).day
    return date(year, month, min(start.day, last_day))


def compute_probation_end(hire_date: date, months: int) -> date:
    """转正日期 = 入职日期 + 试用期（月）。"""
    return add_months(hire_date, max(1, int(months)))


def date_to_ms(value: date) -> int:
    """日期 → 飞书日期字段毫秒时间戳（业务本地 UTC+8 的 00:00）。"""
    return int(datetime(value.year, value.month, value.day, tzinfo=_CST).timestamp() * 1000)


def ms_to_date(value: Any) -> date | None:
    """飞书日期字段毫秒时间戳 / 日期文本 → date（按 UTC+8 取日期）。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if value <= 0:
            return None
        try:
            return datetime.fromtimestamp(float(value) / 1000, tz=UTC).astimezone(_CST).date()
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        return parse_date_text(value)
    return None


def parse_date_text(text: str) -> date | None:
    """解析 ``2026-12-30`` / ``2026/12/30`` / ``2026-12-30 00:00`` 等日期文本。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    if raw.isdigit():
        # 可能是毫秒时间戳字符串
        return ms_to_date(int(raw)) if len(raw) >= 10 else None
    candidate = raw.replace("/", "-").replace("年", "-").replace("月", "-").replace("日", "")
    candidate = candidate.split(" ")[0].split("T")[0].strip()
    try:
        return date.fromisoformat(candidate)
    except ValueError:
        return None


def parse_reminder_days(raw: str | None = None) -> list[int]:
    """解析 ``HR_LIFECYCLE_PROBATION_REMIND_DAYS``（如 ``15,7,1``），去重降序。"""
    text = settings.hr_lifecycle_probation_remind_days if raw is None else raw
    days: set[int] = set()
    for part in str(text or "").split(","):
        token = part.strip()
        if token.isdigit() and int(token) > 0:
            days.add(int(token))
    if not days:
        # 配置为空/写错时不静默关闭提醒，回落到默认 15/7/1
        days = {15, 7, 1}
    return sorted(days, reverse=True)


# ─────────────────────────────────────────────────────────────────
# 待入职信息预填
# ─────────────────────────────────────────────────────────────────

# 2026-12-30 已用真实《待入职信息》表（tblMyl24BprzaeL7）核对：列为
# 编号(自动编号)、待入职姓名-自动、待入职岗位-自动、待入职时间-自动(日期)、状态确认-手动
# （单选：已到岗/放弃入职/待入职）；没有部门/手机/试用期列，这几项由 HR 在办理表单里填。
_NAME_KEYS = (
    "待入职姓名-自动",
    "待入职姓名",
    "姓名",
    "员工姓名",
    "名字",
    "新员工姓名",
    "入职人",
    "候选人",
    "人员",
)
_POSITION_KEYS = (
    "待入职岗位-自动",
    "待入职岗位",
    "岗位",
    "职位",
    "入职岗位",
    "拟入职岗位",
    "应聘岗位",
    "岗位名称",
)
_DEPT_KEYS = ("部门", "所属部门", "入职部门", "拟入职部门", "用人部门", "归属部门")
_HIRE_DATE_KEYS = (
    "待入职时间-自动",
    "待入职时间",
    "入职日期",
    "预计入职日期",
    "预计到岗日期",
    "到岗日期",
    "报到日期",
    "预计报到日期",
)
_PROBATION_KEYS = ("试用期（月）", "试用期(月)", "试用期月数", "试用期")
_MOBILE_KEYS = ("手机号", "手机号码", "联系方式", "联系电话", "电话")
_PENDING_STATUS_KEYS = ("状态确认-手动", "状态确认", "入职状态")


def _first_text(data: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = data.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def _first_date_text(data: dict[str, Any], keys: tuple[str, ...]) -> str:
    """按候选列名取日期，兼容 ``YYYY-MM-DD`` 文本、毫秒时间戳、``[毫秒]`` 列表。"""
    for key in keys:
        value = data.get(key)
        if value is None or value == "" or value == []:
            continue
        if isinstance(value, (int, float)):
            parsed = ms_to_date(value)
            if parsed is not None:
                return parsed.isoformat()
        if isinstance(value, (list, tuple)) and value and isinstance(value[0], (int, float)):
            parsed = ms_to_date(value[0])
            if parsed is not None:
                return parsed.isoformat()
        parsed = parse_date_text(str(value))
        if parsed is not None:
            return parsed.isoformat()
    return ""


def _parse_months(text: str) -> int | None:
    digits = "".join(ch for ch in str(text or "") if ch.isdigit())
    if not digits:
        return None
    months = int(digits)
    return months if 1 <= months <= 24 else None


def extract_pending_profile(data: dict[str, Any] | None) -> dict[str, Any]:
    """从「待入职信息」台账行提取办理入职的预填资料。

    台账落库的是展示文本（人员字段只剩姓名、日期为 ``YYYY-MM-DD`` 文本）；
    直接读飞书记录时日期是毫秒时间戳，这里两种都兼容。
    只用来**预填**；最终以 HR 在办理表单里提交的值为准。
    """
    fields = data or {}
    mobile = _first_text(fields, _MOBILE_KEYS)
    # 脱敏后的手机号（含 *）不能用于建号
    if "*" in mobile:
        mobile = ""
    return {
        "realName": _first_text(fields, _NAME_KEYS),
        "positionName": _first_text(fields, _POSITION_KEYS),
        "departmentName": _first_text(fields, _DEPT_KEYS),
        "hireDate": _first_date_text(fields, _HIRE_DATE_KEYS),
        "probationMonths": _parse_months(_first_text(fields, _PROBATION_KEYS)),
        "mobile": mobile,
        "pendingStatus": _first_text(fields, _PENDING_STATUS_KEYS),
    }


# ─────────────────────────────────────────────────────────────────
# 本地员工匹配与身份激活
# ─────────────────────────────────────────────────────────────────


def person_ids(value: Any) -> set[str]:
    """飞书人员字段 → open_id 集合。"""
    ids: set[str] = set()
    if isinstance(value, dict):
        if value.get("id"):
            ids.add(str(value["id"]))
        return ids
    if isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, dict):
                if item.get("id"):
                    ids.add(str(item["id"]))
            elif isinstance(item, str) and item.startswith("ou_"):
                ids.add(item)
    elif isinstance(value, str) and value.startswith("ou_"):
        ids.add(value)
    return ids


def person_name(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("name") or "").strip()
    if isinstance(value, (list, tuple)):
        for item in value:
            name = person_name(item)
            if name:
                return name
        return ""
    return str(value or "").strip()


def resolve_local_employee(
    db: Session, *, open_ids: set[str] | None = None, name: str = ""
) -> tuple[Employee | None, str]:
    """按 飞书 open_id → 唯一姓名 匹配本地员工。

    返回 ``(employee | None, matched_by)``，matched_by 取值
    ``open_id`` / ``name`` / ``not_found`` / ``ambiguous_name``。
    """
    ids = {item for item in (open_ids or set()) if item}
    if ids:
        matched = list(
            db.execute(select(Employee).where(Employee.feishu_open_id.in_(ids))).scalars()
        )
        if len(matched) == 1:
            return matched[0], "open_id"
        if len(matched) > 1:
            return None, "ambiguous_open_id"
    clean_name = str(name or "").strip()
    if clean_name:
        matched = list(
            db.execute(select(Employee).where(Employee.name == clean_name)).scalars()
        )
        if len(matched) == 1:
            return matched[0], "name"
        if len(matched) > 1:
            return None, "ambiguous_name"
    return None, "not_found"


def sync_identity_activation(db: Session, employee_id: str, employment_status: str) -> dict[str, Any]:
    """按在职状态同步本地员工的身份激活状态（登录开关）。

    规则（与 ``offboarding_policy`` / ``organization_sync`` 同口径）：
    - 离职 / 停用：``account_status='disabled'``、``employment_status`` 更新为入参、
      ``token_version += 1``（已签发的登录令牌立即失效）；
    - 在职：恢复 ``account_status='enabled'``，不改 token_version。
    返回 ``{"changed": bool, "disabled": bool, "tokenInvalidated": bool}``。
    """
    employee = db.get(Employee, employee_id)
    if employee is None:
        return {"changed": False, "disabled": False, "tokenInvalidated": False}
    disable = should_disable_identity(employment_status)
    changed = False
    token_invalidated = False
    if disable:
        # 之前已经处于停用态则不重复递增 token_version（保证重复调用幂等）
        already_disabled = employee.account_status == "disabled" and should_disable_identity(
            employee.employment_status
        )
        if employee.employment_status != employment_status:
            employee.employment_status = employment_status
            changed = True
        if employee.account_status != "disabled":
            employee.account_status = "disabled"
            changed = True
        if not already_disabled:
            employee.token_version = int(employee.token_version or 1) + 1
            token_invalidated = True
            changed = True
    else:
        if employee.employment_status != employment_status:
            employee.employment_status = employment_status
            changed = True
        if employee.account_status != "enabled":
            employee.account_status = "enabled"
            changed = True
    return {"changed": changed, "disabled": disable, "tokenInvalidated": token_invalidated}


def sync_local_regularized(
    db: Session,
    *,
    open_ids: set[str] | None = None,
    name: str = "",
    target_date: date | None = None,
) -> dict[str, Any]:
    """转正审批通过后的本地联动：阶段→regular、记录转正日期、恢复被停用账号。

    幂等：已一致返回 ``skipped / already_in_sync``；已离职不回写（``skipped /
    stage_resigned``）。
    """
    employee, matched_by = resolve_local_employee(db, open_ids=open_ids, name=name)
    if employee is None:
        return {"outcome": "skipped", "reason": f"local_{matched_by}"}
    if employee.lifecycle_stage == STAGE_RESIGNED or should_disable_identity(
        employee.employment_status
    ):
        return {
            "outcome": "skipped",
            "reason": "local_stage_resigned",
            "employeeId": employee.id,
        }
    regular_date = target_date or date.today()
    changes: dict[str, Any] = {}
    if employee.lifecycle_stage != STAGE_REGULAR:
        changes["lifecycle_stage"] = STAGE_REGULAR
        employee.lifecycle_stage = STAGE_REGULAR
    if employee.regularized_at != regular_date:
        changes["regularized_at"] = regular_date.isoformat()
        employee.regularized_at = regular_date
    if employee.probation_end_date is None:
        employee.probation_end_date = regular_date
    if employee.employment_status != "active":
        employee.employment_status = "active"
        changes["employment_status"] = "active"
    if employee.account_status != "enabled":
        employee.account_status = "enabled"
        changes["account_status"] = "enabled"
    if not changes:
        return {
            "outcome": "skipped",
            "reason": "already_in_sync",
            "employeeId": employee.id,
            "matchedBy": matched_by,
        }
    return {
        "outcome": "updated",
        "reason": "",
        "employeeId": employee.id,
        "matchedBy": matched_by,
        "changes": changes,
    }


def sync_local_resigned(
    db: Session,
    *,
    open_ids: set[str] | None = None,
    name: str = "",
    leave_date: date | None = None,
    handover_ids: list[str] | None = None,
    handover_name: str = "",
) -> dict[str, Any]:
    """离职审批通过后的本地联动：阶段→resigned、禁用账号、令牌失效、记录交接人。

    幂等：已一致返回 ``skipped / already_in_sync``。
    """
    employee, matched_by = resolve_local_employee(db, open_ids=open_ids, name=name)
    if employee is None:
        return {"outcome": "skipped", "reason": f"local_{matched_by}"}
    resigned_date = leave_date or date.today()
    changes: dict[str, Any] = {}
    if employee.lifecycle_stage != STAGE_RESIGNED:
        employee.lifecycle_stage = STAGE_RESIGNED
        changes["lifecycle_stage"] = STAGE_RESIGNED
    if employee.resigned_at != resigned_date:
        employee.resigned_at = resigned_date
        changes["resigned_at"] = resigned_date.isoformat()
    if employee.employment_status != "exited":
        employee.employment_status = "exited"
        changes["employment_status"] = "exited"
    if employee.account_status != "disabled":
        employee.account_status = "disabled"
        changes["account_status"] = "disabled"
        employee.token_version = int(employee.token_version or 1) + 1
        changes["tokenInvalidated"] = True

    # 交接人：优先用离职申请表单里的（open_id 精确）
    handover_employee: Employee | None = None
    for open_id in handover_ids or []:
        handover_employee = db.execute(
            select(Employee).where(Employee.feishu_open_id == open_id)
        ).scalar_one_or_none()
        if handover_employee is not None:
            break
    if handover_employee is None and handover_name:
        handover_employee, _ = resolve_local_employee(db, name=handover_name.split(",")[0])
    if handover_employee is not None and handover_employee.id != employee.id:
        if employee.handover_to_employee_id != handover_employee.id:
            employee.handover_to_employee_id = handover_employee.id
            changes["handover_to_employee_id"] = handover_employee.id
        if employee.handover_to_name != handover_employee.name:
            employee.handover_to_name = handover_employee.name
            changes["handover_to_name"] = handover_employee.name
    elif handover_name and not employee.handover_to_name:
        employee.handover_to_name = handover_name
        changes["handover_to_name"] = handover_name

    if not changes:
        return {
            "outcome": "skipped",
            "reason": "already_in_sync",
            "employeeId": employee.id,
            "matchedBy": matched_by,
        }
    return {
        "outcome": "updated",
        "reason": "",
        "employeeId": employee.id,
        "matchedBy": matched_by,
        "changes": changes,
    }


# ─────────────────────────────────────────────────────────────────
# 试用期列表
# ─────────────────────────────────────────────────────────────────


def probation_status_of(days_left: int | None) -> str:
    if days_left is None:
        return "unset"
    if days_left < 0:
        return "overdue"
    if days_left <= 7:
        return "due_soon"
    return "normal"


def list_probations(
    db: Session,
    *,
    today: date | None = None,
    keyword: str | None = None,
    status: str | None = None,
    page_no: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """试用期员工列表（带剩余天数）；仅包含 ``lifecycle_stage='probation'``。"""
    current = today or datetime.now(_CST).date()
    stmt = (
        select(Employee)
        .where(
            Employee.lifecycle_stage == STAGE_PROBATION,
            Employee.employment_status == "active",
            Employee.probation_end_date.isnot(None),
        )
        .order_by(Employee.probation_end_date.asc(), Employee.id.asc())
    )
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                Employee.name.like(like),
                Employee.login_account.like(like),
                Employee.id.like(like),
            )
        )
    employees = list(db.execute(stmt).scalars().all())
    last_reminders: dict[str, ProbationReminderLog] = {}
    if employees:
        logs = db.execute(
            select(ProbationReminderLog)
            .where(
                ProbationReminderLog.employee_id.in_([e.id for e in employees]),
                ProbationReminderLog.status == "sent",
                ProbationReminderLog.sent_at.isnot(None),
            )
            .order_by(ProbationReminderLog.sent_at.desc())
        ).scalars()
        for log in logs:
            emp = next((e for e in employees if e.id == log.employee_id), None)
            if emp is None or log.probation_end_date != emp.probation_end_date:
                continue
            last_reminders.setdefault(log.employee_id, log)
    items: list[dict[str, Any]] = []
    for employee in employees:
        days_left = (
            (employee.probation_end_date - current).days
            if employee.probation_end_date is not None
            else None
        )
        item_status = probation_status_of(days_left)
        if status and status != "all" and item_status != status:
            continue
        manager = db.get(Employee, employee.manager_id) if employee.manager_id else None
        department = (
            db.get(Department, employee.department_id) if employee.department_id else None
        )
        last_log = last_reminders.get(employee.id)
        items.append(
            {
                "id": employee.id,
                "employeeId": employee.id,
                "name": employee.name,
                "loginAccount": employee.login_account or "",
                "position": employee.position or "",
                "departmentId": employee.department_id or "",
                "departmentName": department.name if department else "",
                "managerId": employee.manager_id or "",
                "managerName": manager.name if manager else "",
                "joinedAt": employee.joined_at.isoformat() if employee.joined_at else "",
                "probationMonths": employee.probation_months,
                "probationEndDate": (
                    employee.probation_end_date.isoformat()
                    if employee.probation_end_date
                    else ""
                ),
                "daysLeft": days_left,
                "daysRemaining": days_left,
                "lastRemindedAt": (
                    last_log.sent_at.isoformat()
                    if last_log is not None and last_log.sent_at is not None
                    else ""
                ),
                "lastMilestone": last_log.milestone if last_log is not None else "",
                "status": item_status,
                "rosterRecordId": employee.roster_record_id or "",
                "onboardingRecordId": employee.onboarding_record_id or "",
                "feishuBound": bool(employee.feishu_open_id),
            }
        )
    total = len(items)
    start = max(0, (page_no - 1) * page_size)
    return {
        "records": items[start : start + page_size],
        "total": total,
        "pageNo": page_no,
        "pageSize": page_size,
        "today": current.isoformat(),
    }


# ─────────────────────────────────────────────────────────────────
# 转正提醒收件人
# ─────────────────────────────────────────────────────────────────


def hr_recipients(db: Session) -> list[Employee]:
    """人事/管理员收件人：在职、账号启用且有查看人事台账权限的人。"""
    employees = list(
        db.execute(
            select(Employee)
            .where(
                Employee.employment_status == "active",
                Employee.account_status == "enabled",
            )
            .order_by(Employee.id)
        ).scalars()
    )
    recipients: list[Employee] = []
    for employee in employees:
        context = build_access_context(db, employee)
        if context.has_permission(PermissionAction.VIEW_HR_LEDGER):
            recipients.append(employee)
    return recipients


__all__ = [
    "PENDING_TABLE_ID",
    "ROSTER_STATUS_PROBATION",
    "ROSTER_STATUS_REGULAR",
    "ROSTER_STATUS_RESIGNED",
    "STAGE_PROBATION",
    "STAGE_REGULAR",
    "STAGE_RESIGNED",
    "add_months",
    "compute_probation_end",
    "date_to_ms",
    "extract_pending_profile",
    "hr_recipients",
    "list_probations",
    "ms_to_date",
    "parse_date_text",
    "parse_reminder_days",
    "person_ids",
    "person_name",
    "probation_status_of",
    "resolve_local_employee",
    "sync_identity_activation",
    "sync_local_regularized",
    "sync_local_resigned",
]
