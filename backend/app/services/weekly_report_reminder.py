"""员工周报提醒配置服务（2026-12-10）。

职责
----
1. **单行配置的懒创建** —— ``weekly_report_reminder_config`` 固定 id=1，
   首次读取（管理页打开 / 调度器首轮）时用模型默认值建行，之后只更新。
2. **序列化 / 更新** —— API 用 camelCase，数据库用 snake_case；
   写入时记录操作人 ``updated_by`` 与 ``updated_at``，便于追溯「谁改的提醒时间」。
3. **时钟可注入** —— ``update_config(..., now=...)`` / ``due_reminder(..., now)``
   便于测试固定时间，不依赖系统时钟、不 sleep。
4. **到点判定与发送** —— ``due_reminder`` 判断窗口，``collect_targets`` 找
   「有资格 + 未提交 + 有飞书号」的人，``send_reminders`` / ``send_hr_digest``
   发卡并按 ``(kind, week_key, employee_id)`` 唯一键去重；失败不重试。

⚠️ 星期口径：``first_weekday`` / ``second_weekday`` 采用 **1=周一 … 7=周日**
（ISO ``date.isoweekday()``），默认 5 = 周五、1 = 周一。
调度器（Task 8）必须用同一口径比较，不要混用 ``datetime.weekday()``（0=周一）。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.observability import safe_exception_text
from ..domain.models import Department, Employee
from ..domain.weekly_report_models import (
    REPORT_TYPE_DEPARTMENT,
    REPORT_TYPE_EMPLOYEE,
    WeeklyReport,
    WeeklyReportReminderConfig,
    WeeklyReportReminderLog,
)
from .access_control import build_access_context
from .feishu_card import (
    build_weekly_report_digest_card,
    build_weekly_report_reminder_card,
)
from .weekly_report_config import serialize_effective_config, week_key_for
from .weekly_report_eligibility import ACCOUNT_ENABLED, eligible_employees

logger = logging.getLogger(__name__)

#: 单行配置固定主键
CONFIG_ID = 1

#: 提醒类型：首次 / 补提醒（第二次）/ HR 汇总卡
KIND_FIRST = "first"
KIND_SECOND = "second"
KIND_HR_DIGEST = "hr_digest"

#: 提醒时间是业务本地时间（Asia/Shanghai，UTC+8）；
#: ``_now()`` 是 naive UTC，比较前必须先换算，否则整体偏 8 小时。
_LOCAL_TZ = timezone(timedelta(hours=8))

#: 提醒对象类型
TARGET_EMPLOYEE = "employee"
TARGET_LEADER = "leader"
TARGET_HR = "hr"

#: 周报状态
STATUS_SUBMITTED = "SUBMITTED"

#: 到点后的触发窗口（分钟）—— 重启晚了也不漏提醒
REMINDER_WINDOW_MINUTES = 10

#: API camelCase → 模型属性
_FIELD_MAP: dict[str, str] = {
    "enabled": "enabled",
    "firstWeekday": "first_weekday",
    "firstTime": "first_time",
    "secondEnabled": "second_enabled",
    "secondWeekday": "second_weekday",
    "secondTime": "second_time",
    "hrDigestEnabled": "hr_digest_enabled",
}


def _utcnow() -> datetime:
    """与模型 ``_now`` 保持一致：UTC、去掉 tzinfo（数据库存 naive UTC）。"""
    return datetime.now(UTC).replace(tzinfo=None)


def get_or_create_config(db: Session) -> WeeklyReportReminderConfig:
    """取单行配置；不存在则按模型默认值创建。

    并发安全：两处同时首读时，唯一主键会让其中一个 commit 失败；
    此时回滚并重新读取已存在的行，而不是把 500 抛给调用方。
    """
    config = db.get(WeeklyReportReminderConfig, CONFIG_ID)
    if config is not None:
        return config

    config = WeeklyReportReminderConfig(id=CONFIG_ID)
    db.add(config)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        config = db.get(WeeklyReportReminderConfig, CONFIG_ID)
        if config is None:  # pragma: no cover - 理论上不可达
            raise
        return config
    db.refresh(config)
    return config


def serialize_config(config: WeeklyReportReminderConfig) -> dict[str, Any]:
    """转成前端使用的 camelCase 结构。"""
    return {
        "enabled": bool(config.enabled),
        "firstWeekday": int(config.first_weekday),
        "firstTime": config.first_time,
        "secondEnabled": bool(config.second_enabled),
        "secondWeekday": int(config.second_weekday),
        "secondTime": config.second_time,
        "hrDigestEnabled": bool(config.hr_digest_enabled),
    }


def update_config(
    db: Session,
    *,
    data: dict[str, Any],
    actor_id: str,
    now: datetime | None = None,
) -> WeeklyReportReminderConfig:
    """写入配置并记录操作人。

    ``data`` 使用 API 的 camelCase 键（路由 ``model_dump(by_alias=True)``）；
    PUT 语义是整体替换：路由模型给缺省字段填了默认值，调用方应提交完整配置。
    """
    config = get_or_create_config(db)
    for api_key, attr in _FIELD_MAP.items():
        if api_key in data and data[api_key] is not None:
            setattr(config, attr, data[api_key])
    config.updated_by = actor_id
    config.updated_at = now or _utcnow()
    db.commit()
    db.refresh(config)
    return config


# ---------------------------------------------------------------------------
# 提醒调度：到点判定
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReminderTarget:
    """一条待提醒对象。``target_type`` = employee / leader / hr。"""

    employee_id: str
    target_type: str
    department_id: str | None = None


def _parse_hhmm(raw: str) -> tuple[int, int] | None:
    """解析 ``HH:MM``；配置异常时返回 ``None``（本轮不提醒，不炸线程）。"""
    text = (raw or "").strip()
    try:
        hour_text, minute_text = text.split(":", 1)
        hour, minute = int(hour_text), int(minute_text)
    except (ValueError, AttributeError):
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


def local_now() -> datetime:
    """当前业务本地时间（naive，UTC+8），供调度器按本地时间判断。"""
    return datetime.now(UTC).astimezone(_LOCAL_TZ).replace(tzinfo=None)


def _as_local(now: datetime) -> datetime:
    """统一成本地 naive 时间。

    - aware datetime（如 UTC）：显式换算到 UTC+8；
    - naive datetime：视为调用方已给出的本地时间（测试固定时钟用）。
    """
    if now.tzinfo is None:
        return now
    return now.astimezone(_LOCAL_TZ).replace(tzinfo=None)


def _in_window(now: datetime, hhmm: str) -> bool:
    """``[到点, 到点+10 分钟)`` —— 与每日推送保持同一套窗口语义。"""
    parsed = _parse_hhmm(hhmm)
    if parsed is None:
        return False
    hour, minute = parsed
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return target <= now < target + timedelta(minutes=REMINDER_WINDOW_MINUTES)


def due_reminder(
    config: WeeklyReportReminderConfig,
    now: datetime,
) -> tuple[str, str] | None:
    """当前时刻该发哪种提醒 → ``(kind, week_key)``；不在窗口返回 ``None``。

    ⚠️ **星期口径是 ISO**：``now.isoweekday()``（1=周一 … 7=周日），
    与配置表口径一致。不要改成 ``datetime.weekday()``（0=周一）。
    ⚠️ 配置里的时间按业务本地时间（UTC+8）解释；aware ``now`` 会先换算，
    naive ``now`` 视为本地时间。
    """
    if not config.enabled:
        return None

    local = _as_local(now)
    weekday = local.isoweekday()
    if weekday == int(config.first_weekday) and _in_window(local, config.first_time):
        return (KIND_FIRST, week_key_for(local.date()))

    if (
        config.second_enabled
        and weekday == int(config.second_weekday)
        and _in_window(local, config.second_time)
    ):
        # 补提醒针对**上一周**：周一补的是上周没交的周报。
        return (KIND_SECOND, week_key_for(local.date() - timedelta(days=7)))

    return None


# ---------------------------------------------------------------------------
# 对象收集：只催「有资格 + 未提交 + 有飞书 open_id」的人
# ---------------------------------------------------------------------------


def _active_departments(db: Session) -> list[Department]:
    return list(
        db.scalars(
            select(Department)
            .where(Department.active.is_(True))
            .order_by(Department.name, Department.id)
        ).all()
    )


def _submitted_employee_ids(db: Session, week_key: str) -> set[str]:
    return set(
        db.scalars(
            select(WeeklyReport.reporter_id).where(
                WeeklyReport.report_type == REPORT_TYPE_EMPLOYEE,
                WeeklyReport.week_key == week_key,
                WeeklyReport.status == STATUS_SUBMITTED,
            )
        ).all()
    )


def _submitted_department_ids(db: Session, week_key: str) -> set[str]:
    return set(
        db.scalars(
            select(WeeklyReport.department_id).where(
                WeeklyReport.report_type == REPORT_TYPE_DEPARTMENT,
                WeeklyReport.week_key == week_key,
                WeeklyReport.status == STATUS_SUBMITTED,
            )
        ).all()
    )


def collect_targets(db: Session, week_key: str) -> list[ReminderTarget]:
    """本周期该催的人：有资格员工 + 未交的部门主管。

    跳过：停用部门、模板未发布/停用、账号停用、无飞书 open_id、已提交。
    同一人最多一条（多部门负责人只收一条主管提醒）。
    """
    submitted_employee_ids = _submitted_employee_ids(db, week_key)
    submitted_department_ids = _submitted_department_ids(db, week_key)

    targets: list[ReminderTarget] = []
    seen: set[str] = set()

    for department in _active_departments(db):
        employee_config = serialize_effective_config(
            db, department, report_type=REPORT_TYPE_EMPLOYEE
        )
        if employee_config["published"] and employee_config["enabled"]:
            for employee in eligible_employees(db, department.id):
                if employee.id in seen or employee.id in submitted_employee_ids:
                    continue
                if not (employee.feishu_open_id or "").strip():
                    continue
                seen.add(employee.id)
                targets.append(
                    ReminderTarget(
                        employee_id=employee.id,
                        target_type=TARGET_EMPLOYEE,
                        department_id=department.id,
                    )
                )

        leader_config = serialize_effective_config(
            db, department, report_type=REPORT_TYPE_DEPARTMENT
        )
        if (
            not (leader_config["published"] and leader_config["enabled"])
            or department.id in submitted_department_ids
            or not department.leader_id
        ):
            continue
        leader = db.get(Employee, department.leader_id)
        if leader is None or leader.id in seen:
            continue
        if (leader.account_status or "") != ACCOUNT_ENABLED:
            continue
        if not (leader.feishu_open_id or "").strip():
            continue
        seen.add(leader.id)
        targets.append(
            ReminderTarget(
                employee_id=leader.id,
                target_type=TARGET_LEADER,
                department_id=department.id,
            )
        )

    return targets


# ---------------------------------------------------------------------------
# 发送：唯一键去重 / 失败不重试
# ---------------------------------------------------------------------------


def _web_url(*, is_leader: bool, week_key: str) -> str:
    """「去网页填写」链接；未配置前端地址时返回空串（卡片只留飞书按钮）。"""
    base = (settings.weekly_report_web_base_url or "").strip().rstrip("/")
    if not base:
        return ""
    path = "/leader/weekly-report" if is_leader else "/employee/weekly-reports"
    return f"{base}{path}?weekKey={week_key}"


def _reserve_log(
    db: Session,
    *,
    kind: str,
    week_key: str,
    employee_id: str,
    target_type: str,
) -> WeeklyReportReminderLog | None:
    """先插 pending 日志占位；唯一键冲突 = 已经发过（或失败过）→ 跳过。"""
    row = WeeklyReportReminderLog(
        reminder_kind=kind,
        week_key=week_key,
        employee_id=employee_id,
        target_type=target_type,
        status="pending",
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        # SAVEPOINT 回滚已把 row 从 session 移除，无需清理。
        return None
    return row


def _send_one(
    db: Session,
    client: Any,
    *,
    kind: str,
    week_key: str,
    employee: Employee,
    target_type: str,
    card: dict[str, Any],
) -> str:
    """发一张卡并落日志；返回 ``sent`` / ``skipped`` / ``failed``。"""
    row = _reserve_log(
        db,
        kind=kind,
        week_key=week_key,
        employee_id=employee.id,
        target_type=target_type,
    )
    if row is None:
        return "skipped"

    open_id = employee.feishu_open_id or ""
    try:
        client.send_card_message(open_id, card)
    except Exception as exc:  # noqa: BLE001 - 单人失败不能阻塞当天其余人
        row.status = "failed"
        row.error = safe_exception_text(exc)[:1000]
        db.commit()
        logger.warning(
            "周报提醒发送失败 employee_id=%s week_key=%s kind=%s target_type=%s",
            employee.id,
            week_key,
            kind,
            target_type,
        )
        return "failed"

    row.status = "sent"
    db.commit()
    return "sent"


def send_reminders(
    db: Session,
    client: Any,
    *,
    kind: str,
    week_key: str,
) -> dict[str, int]:
    """给本周期未交的人发提醒卡；同一人同类型同周只发一次。"""
    counts = {"sent": 0, "skipped": 0, "failed": 0}
    for target in collect_targets(db, week_key):
        employee = db.get(Employee, target.employee_id)
        if employee is None or not (employee.feishu_open_id or "").strip():
            counts["skipped"] += 1
            continue
        is_leader = target.target_type == TARGET_LEADER
        card = build_weekly_report_reminder_card(
            week_key=week_key,
            is_leader=is_leader,
            url=_web_url(is_leader=is_leader, week_key=week_key),
        )
        outcome = _send_one(
            db,
            client,
            kind=kind,
            week_key=week_key,
            employee=employee,
            target_type=target.target_type,
            card=card,
        )
        counts[outcome] += 1

    logger.info(
        "周报提醒发送完成 kind=%s week_key=%s sent=%s skipped=%s failed=%s",
        kind,
        week_key,
        counts["sent"],
        counts["skipped"],
        counts["failed"],
    )
    return counts


# ---------------------------------------------------------------------------
# HR 汇总卡
# ---------------------------------------------------------------------------


def _hr_recipients(db: Session) -> list[Employee]:
    """账号启用 + 有飞书 open_id + 角色含 hr 的人（管理员不收业务汇总）。"""
    candidates = list(
        db.scalars(
            select(Employee)
            .where(
                Employee.account_status == ACCOUNT_ENABLED,
                Employee.feishu_open_id.is_not(None),
            )
            .order_by(Employee.id)
        ).all()
    )
    return [
        employee
        for employee in candidates
        if (employee.feishu_open_id or "").strip()
        and "hr" in build_access_context(db, employee).roles
    ]


def _digest_departments(db: Session, week_key: str) -> list[dict[str, Any]]:
    """各部门汇总数据（只含有已发布周报模板的部门）。"""
    submitted_by_department: dict[str, set[str]] = {}
    rows = db.execute(
        select(WeeklyReport.department_id, WeeklyReport.reporter_id).where(
            WeeklyReport.report_type == REPORT_TYPE_EMPLOYEE,
            WeeklyReport.week_key == week_key,
            WeeklyReport.status == STATUS_SUBMITTED,
        )
    ).all()
    for department_id, reporter_id in rows:
        submitted_by_department.setdefault(department_id, set()).add(reporter_id)

    submitted_department_ids = _submitted_department_ids(db, week_key)

    digest: list[dict[str, Any]] = []
    for department in _active_departments(db):
        employee_config = serialize_effective_config(
            db, department, report_type=REPORT_TYPE_EMPLOYEE
        )
        leader_config = serialize_effective_config(
            db, department, report_type=REPORT_TYPE_DEPARTMENT
        )
        employee_active = bool(
            employee_config["published"] and employee_config["enabled"]
        )
        leader_active = bool(leader_config["published"] and leader_config["enabled"])
        if not employee_active and not leader_active:
            continue

        eligible = eligible_employees(db, department.id) if employee_active else []
        submitted_ids = submitted_by_department.get(department.id, set())
        pending_names = [
            employee.name
            for employee in eligible
            if employee.id not in submitted_ids
        ]
        digest.append(
            {
                "departmentId": department.id,
                "departmentName": department.name,
                "leaderSubmitted": department.id in submitted_department_ids,
                "employeeSubmitted": sum(
                    1 for employee in eligible if employee.id in submitted_ids
                ),
                "employeeTotal": len(eligible),
                "pendingNames": pending_names,
            }
        )
    return digest


def send_hr_digest(
    db: Session,
    client: Any,
    *,
    kind: str,
    week_key: str,
) -> dict[str, int]:
    """给 HR 发本周期汇总卡（受 ``hr_digest_enabled`` 控制，按人唯一去重）。

    ⚠️ 汇总卡用自己的 ``reminder_kind="hr_digest"``，**不占用** first/second
    的键 —— 否则同一人既是未交主管又是 HR 时，主管提醒会把汇卡片吞掉。
    ``kind`` 参数仅为调用对称保留，不再参与日志键。
    """
    counts = {"sent": 0, "skipped": 0, "failed": 0}
    config = get_or_create_config(db)
    if not (config.enabled and config.hr_digest_enabled):
        return counts

    recipients = _hr_recipients(db)
    if not recipients:
        return counts

    departments = _digest_departments(db, week_key)
    if not departments:
        return counts
    card = build_weekly_report_digest_card(
        week_key=week_key, departments=departments
    )

    for employee in recipients:
        outcome = _send_one(
            db,
            client,
            kind=KIND_HR_DIGEST,
            week_key=week_key,
            employee=employee,
            target_type=TARGET_HR,
            card=card,
        )
        counts[outcome] += 1

    logger.info(
        "周报 HR 汇总卡发送完成 kind=%s week_key=%s sent=%s skipped=%s failed=%s",
        KIND_HR_DIGEST,
        week_key,
        counts["sent"],
        counts["skipped"],
        counts["failed"],
    )
    return counts
