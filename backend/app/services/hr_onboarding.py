"""入职办理：建本地账号 + 写飞书花名册（2026-12-30）。

之前的「入职办理」只做两件事：建一个本地登录账号、把两张台账读出来给人看。
「待入职信息」里的人办完入职以后，飞书《员工在职花名册》里不会多出这一行，
试用期、转正日期也没人算 ⇒ 试用提醒、转正联动都接不上。

现在一次「入职办理」（设计见 docs/superpowers/specs/2026-12-30-employee-lifecycle-workflow-design.md §5）：
1. 读待入职信息表的记录（姓名/手机号/岗位/部门/入职日期/试用期月数/飞书人员）；
2. 匹配或新建本地 Employee（open_id → 手机号 → 唯一姓名；离职员工再入职拒绝）；
3. 写飞书花名册：员工状态=试用期、入职日期、试用期（月）、转正日期；
   花名册里已有匹配行则只更新有差异的核心字段；
4. 回填本地 Employee 的生命周期字段（lifecycle_stage=probation 等）；
5. 写 HrLedgerApplyLog（flow=onboarding），同一待入职记录已办过 → 409。

花名册写入失败时本地账号保留，返回 200 + roster.status=failed，用同一
pendingRecordId 再调一次即可续做（复用账号，只重试花名册回写）。
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.observability import log_exception, safe_exception_text
from ..domain.models import Department, Employee, HrLedgerApplyLog, HrLedgerRecord
from ..exceptions import BaseAppError
from . import password_hasher
from .employee_accounts import (
    MOBILE_PATTERN,
    generate_initial_password,
    new_local_employee_id,
    next_login_account,
)
from .employee_lifecycle import (
    PENDING_TABLE_ID,
    STAGE_PROBATION,
    add_months,
    date_to_ms,
    extract_pending_profile,
    parse_date_text,
    person_ids,
    person_name,
    resolve_local_employee,
)

logger = logging.getLogger(__name__)

ROSTER_TABLE_ID = "tbltFhKQCJMTnjQi"
ROSTER_STATUS_ONBOARDING = "试用期"

#: 入职时写入花名册的「核心字段」，任何情况下都必须写成功。
CORE_ROSTER_FIELDS = ("人员", "员工状态", "入职日期", "试用期（月）", "转正日期")
PERSON_CANDIDATE_KEYS = ("人员", "员工", "待入职人员", "入职人", "飞书账号")


class OnboardingError(BaseAppError):
    """入职办理的业务错误。"""


def _find_department_by_name(db: Session, name: str) -> Department | None:
    text = (name or "").strip()
    if not text:
        return None
    matches = [
        dept for dept in db.execute(select(Department)).scalars().all()
        if (dept.name or "").strip() == text
    ]
    return matches[0] if len(matches) == 1 else None


def _int_or_none(value: Any) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _as_ms(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            return int(text)
        parsed = parse_date_text(text)
        if parsed is not None:
            return date_to_ms(parsed)
    if isinstance(value, datetime):
        return int(value.timestamp() * 1000)
    return None


def _roster_diff(existing_fields: dict[str, Any], target_fields: dict[str, Any]) -> dict[str, Any]:
    """只更新与目标不一致的核心字段，避免无谓的写请求。"""
    diff: dict[str, Any] = {}
    for key, value in target_fields.items():
        current = existing_fields.get(key)
        if key == "员工状态":
            if str(current or "").strip() != value:
                diff[key] = value
        elif key == "试用期（月）":
            if _int_or_none(current) != value:
                diff[key] = value
        else:
            if _as_ms(current) != value:
                diff[key] = value
    return diff


def _match_roster_row(
    roster: list[dict[str, Any]],
    *,
    open_ids: set[str],
    name: str,
    linked_record_id: str | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """在花名册里找这个人的行：已关联 record_id → open_id → 唯一姓名。"""
    if linked_record_id:
        for record in roster:
            if record.get("record_id") == linked_record_id:
                return record, "linked"
    if open_ids:
        hits = [
            r for r in roster
            if person_ids((r.get("fields") or {}).get("人员")) & open_ids
        ]
        if len(hits) > 1:
            raise OnboardingError(
                "roster_match_ambiguous",
                "花名册中有多行匹配该员工，请先人工核对后再办理",
                status_code=409,
            )
        if len(hits) == 1:
            return hits[0], "open_id"
    if name:
        hits = [
            r for r in roster
            if person_name((r.get("fields") or {}).get("人员")) == name
        ]
        if len(hits) > 1:
            raise OnboardingError(
                "roster_match_ambiguous",
                f"花名册中有多名同名员工「{name}」，请先人工核对后再办理",
                status_code=409,
            )
        if len(hits) == 1:
            return hits[0], "name"
    return None, "not_found"


def _pending_open_ids(pending_data: dict[str, Any]) -> set[str]:
    ids: set[str] = set()
    for key in PERSON_CANDIDATE_KEYS:
        ids |= person_ids(pending_data.get(key))
    return ids


def _write_roster(
    reader: Any,
    app_token: str,
    *,
    roster_row: dict[str, Any] | None,
    open_ids: set[str],
    real_name: str,
    position_name: str,
    department_name: str,
    mobile: str,
    target_fields: dict[str, Any],
) -> dict[str, Any]:
    """写花名册，返回 roster 区块（status/action/recordId/updatedFields/warnings/error）。

    真实花名册列（2026-12-30 核对）：人员(人员字段)、员工状态(单选)、入职日期/转正日期(日期)、
    试用期（月）(文本)、岗位(文本)、联系方式(电话)、所属部门(单选)；没有「直属上级」列。
    """
    warnings: list[str] = []
    if roster_row is not None:
        record_id = roster_row["record_id"]
        diff = _roster_diff(roster_row.get("fields") or {}, target_fields)
        if not diff:
            return {
                "status": "skipped",
                "action": "update",
                "recordId": record_id,
                "updatedFields": [],
                "warnings": [],
                "error": "already_in_sync",
            }
        reader.update_bitable_record(app_token, ROSTER_TABLE_ID, record_id, diff)
        return {
            "status": "updated",
            "action": "update",
            "recordId": record_id,
            "updatedFields": sorted(diff.keys()),
            "warnings": warnings,
            "error": None,
        }

    # 人员字段只接受人员 ID 列表；不知道 open_id 时宁可不填，让 HR 在飞书补选
    core_fields: dict[str, Any] = dict(target_fields)
    if len(open_ids) == 1:
        core_fields = {"人员": [{"id": next(iter(open_ids))}], **core_fields}
    else:
        warnings.append("未找到飞书 open_id，花名册「人员」未填，请在飞书里补选人员")
    optional_fields: dict[str, Any] = {}
    if position_name:
        optional_fields["岗位"] = position_name
    if mobile:
        optional_fields["联系方式"] = mobile
    if department_name:
        optional_fields["所属部门"] = department_name

    full_fields = {**core_fields, **optional_fields}
    try:
        created = reader.create_bitable_record(app_token, ROSTER_TABLE_ID, full_fields)
        action = "create"
    except Exception as exc:  # noqa: BLE001 - 可选字段不兼容时降级为只写核心字段
        logger.info(
            "hr_onboarding roster create with optional fields failed, retry core-only: %s",
            type(exc).__name__,
        )
        core_only_error: Exception | None = None
        try:
            created = reader.create_bitable_record(app_token, ROSTER_TABLE_ID, core_fields)
            action = "create"
            warnings.append(f"可选字段写入失败，已丢弃：{','.join(sorted(optional_fields))}")
            warnings.append(f"原错误：{safe_exception_text(exc)[:200]}")
        except Exception as core_exc:  # noqa: BLE001
            core_only_error = core_exc
            created = None
            action = "create"
        if created is None:
            raise (core_only_error or exc) from exc

    record_id = str(
        (created or {}).get("record_id")
        or ((created or {}).get("record") or {}).get("record_id")
        or ""
    )
    if not record_id:
        raise RuntimeError("飞书花名册创建成功但未返回记录 ID")
    used_optional = not any("可选字段写入失败" in w for w in warnings)
    return {
        "status": "created",
        "action": action,
        "recordId": record_id,
        "updatedFields": sorted(full_fields.keys()) if used_optional else sorted(core_fields.keys()),
        "warnings": warnings,
        "error": None,
    }


def _load_log(db: Session, record_id: str) -> HrLedgerApplyLog | None:
    return db.execute(
        select(HrLedgerApplyLog).where(
            HrLedgerApplyLog.source_table_id == PENDING_TABLE_ID,
            HrLedgerApplyLog.record_id == record_id,
        )
    ).scalar_one_or_none()


def _write_log(
    db: Session,
    existing: HrLedgerApplyLog | None,
    *,
    record_id: str,
    status: str,
    target_record_id: str | None,
    summary: dict[str, Any],
    error: str | None,
    now: datetime,
) -> None:
    if existing is None:
        existing = HrLedgerApplyLog(
            source_table_id=PENDING_TABLE_ID,
            record_id=record_id,
            flow="onboarding",
            status=status,
            target_record_id=target_record_id,
            summary=summary,
            attempts=1,
            last_error=error,
            applied_at=now if status == "applied" else None,
        )
        db.add(existing)
    else:
        existing.flow = "onboarding"
        existing.status = status
        existing.target_record_id = target_record_id or existing.target_record_id
        existing.summary = summary
        existing.attempts = (existing.attempts or 0) + 1
        existing.last_error = error
        if status == "applied":
            existing.applied_at = now
    try:
        db.commit()
    except Exception:  # noqa: BLE001 - 日志写失败不影响主结果
        db.rollback()
        logger.exception("hr_onboarding log persist failed record_id=%s", record_id)


def complete_onboarding(
    db: Session,
    payload: dict[str, Any],
    *,
    reader: Any,
    operator_id: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    """完成一次入职办理。``reader`` 需提供 read/update/create bitable records。"""
    started = time.perf_counter()
    now = now or datetime.now()
    today = now.date()

    pending_record_id = str(payload.get("pendingRecordId") or "").strip() or None
    pending_record: HrLedgerRecord | None = None
    profile: dict[str, Any] = {}
    pending_open_ids: set[str] = set()
    if pending_record_id:
        pending_record = db.execute(
            select(HrLedgerRecord).where(
                HrLedgerRecord.table_id == PENDING_TABLE_ID,
                HrLedgerRecord.record_id == pending_record_id,
            )
        ).scalar_one_or_none()
        if pending_record is None:
            raise OnboardingError(
                "pending_record_not_found",
                "待入职信息记录不存在或尚未同步，请先同步人事台账",
                status_code=404,
            )
        pending_data = pending_record.data if isinstance(pending_record.data, dict) else {}
        profile = extract_pending_profile(pending_data)
        pending_open_ids = _pending_open_ids(pending_data)
        existing_log = _load_log(db, pending_record_id)
        if existing_log is not None and existing_log.status == "applied":
            raise OnboardingError(
                "pending_record_already_onboarded",
                "该待入职记录已办理过入职，请勿重复办理",
                status_code=409,
                details={"employeeId": (existing_log.summary or {}).get("employeeId")},
            )
        if profile.get("pendingStatus") == "放弃入职":
            raise OnboardingError(
                "pending_record_abandoned",
                "该待入职记录状态为「放弃入职」，不能办理入职",
                status_code=409,
            )
    else:
        existing_log = None

    real_name = str(payload.get("realName") or "").strip() or profile.get("realName", "")
    mobile = str(payload.get("mobile") or "").strip() or profile.get("mobile", "")
    position_name = str(payload.get("positionName") or "").strip() or profile.get(
        "positionName", ""
    )
    dept_id = str(payload.get("deptId") or "").strip()
    leader_id = str(payload.get("directLeaderId") or "").strip() or None
    role_id = str(payload.get("roleId") or "").strip()

    hire_date_raw = payload.get("hireDate") if payload.get("hireDate") else None
    if hire_date_raw:
        hire_date = parse_date_text(hire_date_raw)
        if hire_date is None:
            raise OnboardingError("invalid_hire_date", "入职日期格式不正确", status_code=422)
    else:
        hire_date = parse_date_text(profile.get("hireDate") or "") or today

    default_months = int(settings.hr_lifecycle_probation_default_months or 3)
    months_raw = payload.get("probationMonths")
    if months_raw in (None, ""):
        months_raw = profile.get("probationMonths")
    if months_raw in (None, ""):
        probation_months = default_months
    else:
        try:
            probation_months = int(months_raw)
        except (TypeError, ValueError) as exc:
            raise OnboardingError(
                "invalid_probation_months", "试用期月数必须是整数", status_code=422
            ) from exc
    if probation_months < 1 or probation_months > 24:
        raise OnboardingError(
            "invalid_probation_months", "试用期月数需在 1–24 之间", status_code=422
        )
    probation_end = add_months(hire_date, probation_months)

    if not real_name:
        raise OnboardingError("real_name_required", "请填写员工姓名", status_code=422)
    if not mobile or not MOBILE_PATTERN.match(mobile):
        raise OnboardingError("mobile_invalid", "请填写正确的11位手机号", status_code=422)

    department: Department | None = None
    if dept_id:
        department = db.get(Department, dept_id)
        if department is None:
            raise OnboardingError("department_not_found", "归属组织不存在", status_code=404)
    else:
        department = _find_department_by_name(db, profile.get("departmentName", ""))
        if department is None:
            raise OnboardingError("dept_required", "请选择归属组织", status_code=422)
        dept_id = department.id

    if leader_id and db.get(Employee, leader_id) is None:
        raise OnboardingError("leader_not_found", "直属负责人不存在", status_code=404)
    if role_id:
        from .role_vocabulary import ROLE_LABELS

        if role_id not in ROLE_LABELS:
            raise OnboardingError("unknown_role", f"未知角色：{role_id}", status_code=422)

    # ⚠️ 先校验台账配置再动库：没配多维表格时什么都不建
    app_token = settings.hr_ledger_app_token
    if not app_token or reader is None:
        raise OnboardingError(
            "hr_ledger_not_configured",
            "未配置人事台账多维表格（HR_LEDGER_APP_TOKEN）",
            status_code=400,
        )

    # ── 匹配本地已有员工：open_id → 手机号 → 唯一姓名 ──
    existing: Employee | None = db.execute(
        select(Employee).where(Employee.mobile == mobile)
    ).scalar_one_or_none()
    if existing is None and pending_open_ids:
        existing, _ = resolve_local_employee(db, open_ids=pending_open_ids, name="")
    if existing is None:
        existing, _ = resolve_local_employee(db, open_ids=set(), name=real_name)

    if existing is not None and (
        existing.employment_status == "exited" or existing.lifecycle_stage == "resigned"
    ):
        raise OnboardingError(
            "employee_previously_exited",
            f"员工「{existing.name}」已离职，再入职请先由管理员在员工管理中处理",
            status_code=409,
        )
    if (
        existing is not None
        and not pending_record_id
        and existing.lifecycle_stage == STAGE_PROBATION
        and existing.roster_record_id
    ):
        raise OnboardingError(
            "employee_already_onboarded",
            f"员工「{existing.name}」已办理过入职，请勿重复办理",
            status_code=409,
        )

    # ── 花名册：读 → 匹配 → 写 ──
    target_fields: dict[str, Any] = {
        "员工状态": ROSTER_STATUS_ONBOARDING,
        "入职日期": date_to_ms(hire_date),
        "试用期（月）": probation_months,
        "转正日期": date_to_ms(probation_end),
    }
    open_ids = set(pending_open_ids)
    if existing is not None and existing.feishu_open_id:
        open_ids.add(existing.feishu_open_id)

    roster_result: dict[str, Any]
    try:
        roster = reader.read_bitable_records(app_token, ROSTER_TABLE_ID)
        roster_row, roster_match = _match_roster_row(
            roster,
            open_ids=open_ids,
            name=real_name,
            linked_record_id=existing.roster_record_id if existing else None,
        )
        roster_result = _write_roster(
            reader,
            app_token,
            roster_row=roster_row,
            open_ids=open_ids,
            real_name=real_name,
            position_name=position_name,
            department_name=department.name,
            mobile=mobile,
            target_fields=target_fields,
        )
        roster_result["match"] = roster_match
    except OnboardingError:
        raise
    except Exception as exc:  # noqa: BLE001 - 花名册失败保留本地账号，返回 failed 供重试
        log_exception(
            logger,
            f"hr_onboarding roster write failed pending_record_id={pending_record_id}",
            exc=exc,
        )
        roster_result = {
            "status": "failed",
            "action": "create",
            "recordId": None,
            "updatedFields": [],
            "warnings": [],
            "error": safe_exception_text(exc)[:300],
        }

    roster_record_id = roster_result.get("recordId")

    # ── 本地账号 + 生命周期字段（一次提交） ──
    initial_password: str | None = None
    account_created = False
    try:
        if existing is not None:
            employee = existing
            employee.mobile = mobile
            employee.department_id = dept_id
            if leader_id:
                employee.manager_id = leader_id
            if position_name:
                employee.position = position_name
        else:
            employee = Employee(
                id=new_local_employee_id(),
                name=real_name,
                login_account=next_login_account(db),
                mobile=mobile,
                department_id=dept_id,
                manager_id=leader_id,
                position=position_name or None,
                employment_status="active",
                account_status="enabled",
                token_version=1,
            )
            initial_password = generate_initial_password()
            try:
                employee.password_hash = password_hasher.hash_password(initial_password)
            except password_hasher.PasswordStrengthError as exc:
                raise OnboardingError(
                    "password_generation_failed",
                    f"生成初始口令失败：{exc}",
                    status_code=500,
                ) from exc
            employee.password_set_at = now
            employee.force_change_password = True
            db.add(employee)
            account_created = True

        employee.lifecycle_stage = STAGE_PROBATION
        employee.probation_months = probation_months
        employee.probation_end_date = probation_end
        employee.joined_at = hire_date
        employee.onboarding_record_id = pending_record_id
        if roster_record_id:
            employee.roster_record_id = roster_record_id
        if employee.employment_status != "active" or employee.account_status != "enabled":
            employee.employment_status = "active"
            employee.account_status = "enabled"
        db.commit()
    except OnboardingError:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        log_exception(
            logger,
            f"hr_onboarding local account commit failed pending_record_id={pending_record_id}",
            exc=exc,
        )
        raise OnboardingError(
            "local_account_failed", "本地账号写入失败，请稍后重试", status_code=500
        ) from exc

    db.refresh(employee)

    log_record_id = pending_record_id or f"manual:{employee.id}"
    log_existing = existing_log if pending_record_id else _load_log(db, log_record_id)
    applied_ok = roster_result.get("status") in ("created", "updated", "skipped")
    _write_log(
        db,
        log_existing,
        record_id=log_record_id,
        status="applied" if applied_ok else "failed",
        target_record_id=roster_record_id,
        summary={
            "employeeId": employee.id,
            "accountCreated": account_created,
            "hireDate": hire_date.isoformat(),
            "probationMonths": probation_months,
            "probationEndDate": probation_end.isoformat(),
            "roster": roster_result,
        },
        error=None if applied_ok else roster_result.get("error"),
        now=now,
    )

    # 待入职信息表「状态确认-手动」：办理成功后标为「已到岗」（字段不存在或已是则不动）
    pending_data_for_status = (
        pending_record.data if pending_record is not None and isinstance(pending_record.data, dict) else {}
    )
    if (
        applied_ok
        and pending_record_id
        and "状态确认-手动" in pending_data_for_status
        and str(pending_data_for_status.get("状态确认-手动") or "").strip() != "已到岗"
    ):
        try:
            reader.update_bitable_record(
                app_token, PENDING_TABLE_ID, pending_record_id, {"状态确认-手动": "已到岗"}
            )
            roster_result.setdefault("warnings", []).append("待入职信息已标记为已到岗")
        except Exception as exc:  # noqa: BLE001 - 状态回写失败不影响办理结果
            logger.info(
                "hr_onboarding pending status write failed record_id=%s: %s",
                pending_record_id,
                type(exc).__name__,
            )

    duration_ms = int((time.perf_counter() - started) * 1000)
    logger.info(
        "employee_lifecycle onboarding record_id=%s employee_id=%s account_created=%s "
        "roster_action=%s roster_status=%s operator=%s status=%s duration_ms=%s",
        log_record_id,
        employee.id,
        account_created,
        roster_result.get("action"),
        roster_result.get("status"),
        operator_id,
        "ok" if applied_ok else "roster_failed",
        duration_ms,
    )
    leader = db.get(Employee, employee.manager_id) if employee.manager_id else None
    return {
        "employeeId": employee.id,
        "accountCreated": account_created,
        "username": employee.login_account,
        "employeeNo": employee.id,
        "initialPassword": initial_password,
        "realName": employee.name,
        "departmentName": department.name,
        "positionName": employee.position or "",
        "directLeaderName": leader.name if leader is not None else "",
        "hireDate": hire_date.isoformat(),
        "probationMonths": probation_months,
        "probationEndDate": probation_end.isoformat(),
        "lifecycleStage": STAGE_PROBATION,
        "roster": roster_result,
    }


__all__ = ["CORE_ROSTER_FIELDS", "OnboardingError", "complete_onboarding"]
