"""人事审批结果 → 飞书花名册自动回写（2026-12-26）。

第一批覆盖两个流程（均为「已通过」的申请才回写）：

- **转正申请** ``tblU0LEJtUNzx3Rz``：花名册「员工状态」→ 在职，
  「转正日期」→ 申请的转正日期；
- **离职申请** ``tblVFVdJqkOwXli8``：花名册「员工状态」→ 已离职，
  并在「员工离职」表 ``tblnS3ZcbgvysBqi`` 补一行离职记录（已存在则跳过）。

设计要点：
- 只读「已通过」且「申请人」有值的记录；审批中/已拒绝等一律不动；
- 按申请人 open_id 精确匹配花名册「人员」字段（匹配不到再用唯一姓名兜底）；
- 幂等：``hr_ledger_apply_log`` 记录每条审批记录的处理结果，已 applied 的
  不再回写；失败的下一轮重试；
- 变更前先比对，已经一致就不写飞书（skipped）；
- 支持 ``dry_run``：只算计划不写飞书、不落日志，用于上线前核对；
- 日志带耗时、结果与员工/记录关联 ID，不打印身份证、银行卡等敏感字段。
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.observability import log_exception, safe_exception_text
from ..domain.models import Department, HrLedgerApplyLog, HrLedgerRecord, HrLedgerTable
from .employee_lifecycle import (
    date_to_ms,
    ms_to_date,
    resolve_local_employee,
    sync_local_regularized,
    sync_local_resigned,
)
from .hr_ledger_sync import build_reader_from_settings, normalize_record
from .weekly_report_reminder import local_now

logger = logging.getLogger(__name__)

_STATUS_OK = "ok"

ROSTER_TABLE_ID = "tbltFhKQCJMTnjQi"
OFFBOARD_TABLE_ID = "tblnS3ZcbgvysBqi"
PROBATION_TABLE_ID = "tblU0LEJtUNzx3Rz"
RESIGNATION_TABLE_ID = "tblVFVdJqkOwXli8"

FLOW_PROBATION = "probation"
FLOW_RESIGNATION = "resignation"

#: 审批数据表 → 流程
FLOW_SPECS: tuple[dict[str, str], ...] = (
    {
        "flow": FLOW_PROBATION,
        "label": "转正申请",
        "source_table_id": PROBATION_TABLE_ID,
    },
    {
        "flow": FLOW_RESIGNATION,
        "label": "离职申请",
        "source_table_id": RESIGNATION_TABLE_ID,
    },
)

APPROVED_STATUS = "已通过"

#: 离职时从花名册复制到「员工离职」表的字段（只含可写字段；
#: 序号/年龄/在职工龄/是否到期/转正日期 为自动编号、公式或查找列，不可写）
OFFBOARD_COPY_FIELDS: tuple[str, ...] = (
    "岗位",
    "所属部门",
    "职级",
    "入职日期",
    "试用期（月）",
    "性别",
    "民族",
    "籍贯",
    "联系方式",
    "身份证号码",
    "出生日期",
    "直属上级",
    "学历",
    "学校",
    "开户行",
    "银行卡号",
    "合同公司",
    "签订日期",
    "到期日期",
    "现居住地址",
    "紧急联系人",
    "紧急联系方式",
    "紧急联系人关系",
)

#: 人员字段（type 11）转写时只保留 id

# ─────────────────────────────────────────────────────────────────
# 字段取值归一化
# ─────────────────────────────────────────────────────────────────


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, dict)):
        return len(value) == 0
    return False


def _text(value: Any) -> str:
    """把文本 / 人员 / 选项字段统一读成展示文本。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        for key in ("text", "name", "value"):
            if value.get(key):
                return str(value[key]).strip()
        return ""
    if isinstance(value, (list, tuple)):
        parts = [_text(item) for item in value]
        return ",".join(part for part in parts if part)
    return str(value).strip()


def _person_ids(value: Any) -> set[str]:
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


def _person_name(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("name") or "").strip()
    if isinstance(value, (list, tuple)):
        for item in value:
            name = _person_name(item)
            if name:
                return name
        return ""
    return _text(value)


def _person_write_value(value: Any) -> Any:
    """人员字段回写：只保留 id，避免把 name/avatar_url 等只读键写回。"""
    if isinstance(value, dict):
        return [{"id": str(value["id"])}] if value.get("id") else None
    if isinstance(value, (list, tuple)):
        entries = [
            {"id": str(item["id"])}
            for item in value
            if isinstance(item, dict) and item.get("id")
        ]
        return entries or None
    return None


def _as_timestamp_ms(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.isdigit():
            return int(text)
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            return int(dt.timestamp() * 1000)
        except ValueError:
            return None
    return None


def _same_value(left: Any, right: Any) -> bool:
    if _is_empty(left) and _is_empty(right):
        return True
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return int(left) == int(right)
    return _text(left) == _text(right)


def _applicant_of(fields: dict[str, Any]) -> tuple[set[str], str]:
    raw = fields.get("申请人")
    return _person_ids(raw), _person_name(raw)


def _find_roster_record(
    roster: list[dict[str, Any]], open_ids: set[str], name: str
) -> tuple[dict[str, Any] | None, str]:
    """按 open_id 精确匹配；匹配不到再用唯一姓名兜底。"""
    if open_ids:
        matched = [
            record
            for record in roster
            if _person_ids((record.get("fields") or {}).get("人员")) & open_ids
        ]
        if len(matched) == 1:
            return matched[0], "open_id"
        if len(matched) > 1:
            return None, "ambiguous_open_id"
    if name:
        matched = [
            record
            for record in roster
            if _person_name((record.get("fields") or {}).get("人员")) == name
        ]
        if len(matched) == 1:
            return matched[0], "name"
        if len(matched) > 1:
            return None, "ambiguous_name"
    return None, "not_found"


def _roster_name(record: dict[str, Any]) -> str:
    return _person_name((record.get("fields") or {}).get("人员"))


# ─────────────────────────────────────────────────────────────────
# 流程计划
# ─────────────────────────────────────────────────────────────────


def _plan_probation(
    fields: dict[str, Any], roster_record: dict[str, Any]
) -> dict[str, Any]:
    roster_fields = roster_record.get("fields") or {}
    current_status = _text(roster_fields.get("员工状态"))
    if current_status == "已离职":
        return {"outcome": "skipped", "reason": "employee_already_resigned", "updates": {}}

    updates: dict[str, Any] = {}
    if current_status != "在职":
        updates["员工状态"] = "在职"

    target_date = _as_timestamp_ms(fields.get("转正日期")) or _as_timestamp_ms(
        fields.get("完成时间")
    )
    current_date = _as_timestamp_ms(roster_fields.get("转正日期"))
    if target_date is not None and current_date != target_date:
        updates["转正日期"] = target_date

    if not updates:
        return {"outcome": "skipped", "reason": "already_in_sync", "updates": {}}
    return {"outcome": "update", "reason": "", "updates": updates}


def _plan_resignation(
    fields: dict[str, Any], roster_record: dict[str, Any]
) -> dict[str, Any]:
    roster_fields = roster_record.get("fields") or {}
    updates: dict[str, Any] = {}
    if _text(roster_fields.get("员工状态")) != "已离职":
        updates["员工状态"] = "已离职"
    leave_date = _as_timestamp_ms(fields.get("最后工作日"))
    return {
        "outcome": "update" if updates else "noop",
        "reason": "",
        "updates": updates,
        "leave_date": leave_date,
    }


def _build_offboard_fields(
    roster_fields: dict[str, Any], roster_name: str, leave_date: int | None
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "人员": roster_name,
        "员工状态": "已离职",
    }
    if leave_date is not None:
        payload["离职日期"] = leave_date
    for key in OFFBOARD_COPY_FIELDS:
        value = roster_fields.get(key)
        if _is_empty(value):
            continue
        if key == "直属上级":
            converted = _person_write_value(value)
            if converted:
                payload[key] = converted
            continue
        payload[key] = value
    return payload


def _offboard_record_exists(
    offboard: list[dict[str, Any]], roster_name: str, leave_date: int | None
) -> bool:
    for record in offboard:
        fields = record.get("fields") or {}
        if _text(fields.get("人员")) != roster_name:
            continue
        existing_date = _as_timestamp_ms(fields.get("离职日期"))
        if leave_date is None or existing_date == leave_date:
            return True
    return False


def _handover_receiver(fields: dict[str, Any]) -> tuple[list[str], str]:
    """离职申请「工作交接接收人」→ (open_id 列表, 姓名文本)。"""
    raw = fields.get("工作交接接收人")
    ids: list[str] = []
    names: list[str] = []
    items = raw if isinstance(raw, (list, tuple)) else [raw]
    for item in items:
        if isinstance(item, dict):
            if item.get("id"):
                ids.append(str(item["id"]))
            if item.get("name"):
                names.append(str(item["name"]).strip())
        elif isinstance(item, str) and item.strip():
            text = item.strip()
            if text.startswith("ou_"):
                ids.append(text)
            else:
                names.append(text)
    return ids, ",".join(name for name in names if name)


def _sync_local_side(
    db: Session,
    *,
    flow: str,
    open_ids: set[str],
    name: str,
    fields: dict[str, Any],
    plan: dict[str, Any],
    dry_run: bool,
    run_now: datetime,
) -> dict[str, Any]:
    """本地 employee 表联动（转正/离职）。dry_run 不写库；失败不阻塞审批回写。"""
    if dry_run:
        return {"outcome": "skipped", "reason": "dry_run"}
    try:
        if flow == FLOW_PROBATION:
            target_ms = (plan.get("updates") or {}).get("转正日期")
            if target_ms is None:
                target_ms = _as_timestamp_ms(fields.get("转正日期")) or _as_timestamp_ms(
                    fields.get("完成时间")
                )
            target_date = ms_to_date(target_ms) or run_now.date()
            result = sync_local_regularized(
                db, open_ids=open_ids, name=name, target_date=target_date
            )
        else:
            handover_ids, handover_name = _handover_receiver(fields)
            result = sync_local_resigned(
                db,
                open_ids=open_ids,
                name=name,
                leave_date=ms_to_date(plan.get("leave_date")) or run_now.date(),
                handover_ids=handover_ids,
                handover_name=handover_name,
            )
        db.commit()
        return result
    except Exception as exc:  # noqa: BLE001 - 本地联动失败不影响飞书回写的判定
        db.rollback()
        log_exception(
            logger,
            f"hr_ledger_apply 本地联动失败 flow={flow} name={name}",
            exc=exc,
        )
        return {
            "outcome": "failed",
            "reason": "local_sync_failed",
            "error": safe_exception_text(exc)[:300],
        }


# ─────────────────────────────────────────────────────────────────
# 主流程
# ─────────────────────────────────────────────────────────────────


def _load_log(
    db: Session, source_table_id: str, record_id: str
) -> HrLedgerApplyLog | None:
    return db.execute(
        select(HrLedgerApplyLog).where(
            HrLedgerApplyLog.source_table_id == source_table_id,
            HrLedgerApplyLog.record_id == record_id,
        )
    ).scalar_one_or_none()


def _persist_log(
    db: Session,
    existing: HrLedgerApplyLog | None,
    *,
    source_table_id: str,
    record_id: str,
    flow: str,
    status: str,
    target_record_id: str | None,
    summary: dict[str, Any],
    last_error: str | None,
    applied_at: datetime | None,
    now: datetime,
) -> None:
    log = existing
    if log is None:
        log = HrLedgerApplyLog(
            source_table_id=source_table_id,
            record_id=record_id,
            flow=flow,
            status=status,
            attempts=0,
            summary={},
            created_at=now,
            updated_at=now,
        )
        db.add(log)
    log.flow = flow
    log.status = status
    log.target_record_id = target_record_id
    log.summary = summary
    log.last_error = last_error
    log.attempts = int(log.attempts or 0) + 1
    if status == "applied":
        log.applied_at = applied_at or now
    log.updated_at = now
    db.commit()


def _refresh_ledger_cache(
    db: Session,
    table_id: str,
    record_id: str,
    raw_fields: dict[str, Any],
    *,
    create: bool = False,
) -> None:
    """回写飞书后同步刷新本地人事台账缓存，工作台「离职管理/花名册」无需等下次整表同步。"""
    if not record_id or record_id == "(dry-run)":
        return
    normalized = normalize_record(raw_fields)
    row = db.execute(
        select(HrLedgerRecord).where(
            HrLedgerRecord.table_id == table_id,
            HrLedgerRecord.record_id == record_id,
        )
    ).scalar_one_or_none()
    if row is not None:
        data = dict(row.data or {})
        data.update(normalized)
        row.data = data
        return
    if not create:
        return
    max_index = db.execute(
        select(func.max(HrLedgerRecord.sort_index)).where(
            HrLedgerRecord.table_id == table_id
        )
    ).scalar()
    db.add(
        HrLedgerRecord(
            table_id=table_id,
            record_id=record_id,
            sort_index=int(max_index or 0) + 1,
            data=normalized,
        )
    )
    table = db.get(HrLedgerTable, table_id)
    if table is not None:
        table.record_count = int(table.record_count or 0) + 1


def apply_hr_ledger_changes(
    db: Session,
    *,
    app_token: str,
    reader: Any,
    now: datetime | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """扫描已通过的转正/离职申请并回写飞书花名册与员工离职表。"""
    started = time.perf_counter()
    run_now = now or local_now()
    summary: dict[str, Any] = {
        "status": _STATUS_OK,
        "dryRun": bool(dry_run),
        "processed": 0,
        "applied": 0,
        "skipped": 0,
        "failed": 0,
        "changes": [],
        "errors": [],
    }
    if not app_token:
        return {**summary, "status": "error", "error": "hr_ledger_app_token_not_configured"}

    try:
        roster = reader.read_bitable_records(app_token, ROSTER_TABLE_ID)
        offboard = reader.read_bitable_records(app_token, OFFBOARD_TABLE_ID)
    except Exception as exc:  # noqa: BLE001 - 读不到源表直接返回错误摘要
        log_exception(logger, "hr_ledger_apply 读取花名册/员工离职表失败", exc=exc)
        return {**summary, "status": "error", "error": safe_exception_text(exc)[:500]}

    for spec in FLOW_SPECS:
        flow = spec["flow"]
        source_table_id = spec["source_table_id"]
        try:
            source_records = reader.read_bitable_records(app_token, source_table_id)
        except Exception as exc:  # noqa: BLE001 - 单表异常不影响另一流程
            log_exception(
                logger,
                f"hr_ledger_apply 读取审批表失败 flow={flow} table={source_table_id}",
                exc=exc,
            )
            summary["failed"] += 1
            summary["status"] = "partial"
            summary["errors"].append(
                {
                    "flow": flow,
                    "tableId": source_table_id,
                    "error": safe_exception_text(exc)[:300],
                }
            )
            continue

        for record in source_records:
            record_id = str(
                record.get("record_id") or record.get("id") or ""
            ).strip()
            fields = record.get("fields") or {}
            if not record_id:
                continue
            if _text(fields.get("申请状态")) != APPROVED_STATUS:
                continue

            existing_log = _load_log(db, source_table_id, record_id)
            if existing_log is not None and existing_log.status == "applied":
                continue

            summary["processed"] += 1
            open_ids, applicant_name = _applicant_of(fields)
            roster_record, match_mode = _find_roster_record(
                roster, open_ids, applicant_name
            )
            # 离职申请兜底：HR 可能已在飞书里把人从在职花名册移走/移到离职表，
            # 此时不能因为「花名册找不到」就整单失败（2027-01-02 胡龙华案例）。
            offboard_only = False  # 目标行已存在于员工离职表（花名册已无）
            offboard_new = False  # 花名册与离职表都没有，但本地有该员工 → 直接补建离职表行
            offboard_match_record: dict[str, Any] | None = None
            local_emp = None
            if roster_record is None and flow == FLOW_RESIGNATION:
                offboard_match_record, offboard_match_mode = _find_roster_record(
                    offboard, open_ids, applicant_name
                )
                if offboard_match_record is not None:
                    roster_record = offboard_match_record
                    match_mode = f"offboard_{offboard_match_mode}"
                    offboard_only = True
                else:
                    local_emp, _local_mode = resolve_local_employee(
                        db, open_ids=open_ids, name=applicant_name
                    )
                    if local_emp is not None:
                        offboard_new = True
                        roster_record = {
                            "record_id": "",
                            "fields": {
                                "人员": local_emp.name,
                                "员工状态": "在职",
                                "岗位": local_emp.position or "",
                            },
                        }
                        match_mode = "local_employee"
            if roster_record is None:
                reason = (
                    "未在花名册找到申请人"
                    if match_mode == "not_found"
                    else f"花名册申请人匹配不唯一（{match_mode}）"
                )
                error_text = f"{reason}：{applicant_name or sorted(open_ids)}"
                summary["failed"] += 1
                summary["errors"].append(
                    {
                        "flow": flow,
                        "recordId": record_id,
                        "name": applicant_name,
                        "error": reason,
                    }
                )
                log_exception(
                    logger,
                    f"hr_ledger_apply 匹配失败 flow={flow} record={record_id} name={applicant_name}",
                    exc=RuntimeError(reason),
                )
                if not dry_run:
                    _persist_log(
                        db,
                        existing_log,
                        source_table_id=source_table_id,
                        record_id=record_id,
                        flow=flow,
                        status="failed",
                        target_record_id=None,
                        summary={"name": applicant_name, "reason": reason},
                        last_error=error_text[:500],
                        applied_at=None,
                        now=run_now,
                    )
                else:
                    summary["changes"].append(
                        {
                            "flow": flow,
                            "recordId": record_id,
                            "name": applicant_name,
                            "outcome": "failed",
                            "reason": reason,
                        }
                    )
                continue

            roster_record_id = str(roster_record.get("record_id") or "")
            roster_name = _roster_name(roster_record) or applicant_name
            roster_fields = roster_record.get("fields") or {}
            plan = (
                _plan_probation(fields, roster_record)
                if flow == FLOW_PROBATION
                else _plan_resignation(fields, roster_record)
            )
            if flow == FLOW_RESIGNATION and offboard_only:
                # 离职表里已有该人：把员工状态/离职日期补齐，不再重复创建
                leave_date = plan.get("leave_date")
                if leave_date is not None and _as_timestamp_ms(
                    roster_fields.get("离职日期")
                ) != leave_date:
                    plan["updates"]["离职日期"] = leave_date
                if not plan["updates"]:
                    plan["outcome"] = "noop"
            if flow == FLOW_RESIGNATION and offboard_new and local_emp is not None:
                dept_name = ""
                if local_emp.department_id:
                    dept_name = str(
                        db.execute(
                            select(Department.name).where(
                                Department.id == local_emp.department_id
                            )
                        ).scalar_one_or_none()
                        or ""
                    )
                local_fields: dict[str, Any] = {
                    "岗位": local_emp.position or "",
                    "所属部门": dept_name,
                }
                if local_emp.joined_at is not None:
                    local_fields["入职日期"] = date_to_ms(local_emp.joined_at)
                plan["updates"] = {}
                plan["outcome"] = "update"

            phase_failed = False
            offboard_entry: dict[str, Any] | None = None
            if flow == FLOW_RESIGNATION:
                leave_date = plan.get("leave_date")
                if offboard_only:
                    offboard_entry = None
                elif offboard_new and local_emp is not None:
                    offboard_entry = {
                        "fields": _build_offboard_fields(
                            local_fields, local_emp.name, leave_date
                        )
                    }
                elif not _offboard_record_exists(offboard, roster_name, leave_date):
                    offboard_entry = {
                        "fields": _build_offboard_fields(
                            roster_fields, roster_name, leave_date
                        )
                    }

            outcome = plan["outcome"]
            if outcome == "skipped":
                local_result = _sync_local_side(
                    db,
                    flow=flow,
                    open_ids=open_ids,
                    name=roster_name or applicant_name,
                    fields=fields,
                    plan=plan,
                    dry_run=dry_run,
                    run_now=run_now,
                )
                if local_result.get("outcome") == "updated":
                    summary["applied"] += 1
                    change = {
                        "flow": flow,
                        "recordId": record_id,
                        "name": roster_name,
                        "outcome": "applied",
                        "reason": plan["reason"],
                        "updatedFields": [],
                        "local": local_result,
                    }
                else:
                    summary["skipped"] += 1
                    change = {
                        "flow": flow,
                        "recordId": record_id,
                        "name": roster_name,
                        "outcome": "skipped",
                        "reason": plan["reason"],
                        "local": local_result,
                    }
                summary["changes"].append(change)
                if not dry_run:
                    _persist_log(
                        db,
                        existing_log,
                        source_table_id=source_table_id,
                        record_id=record_id,
                        flow=flow,
                        status="applied",
                        target_record_id=roster_record_id,
                        summary={
                            "name": roster_name,
                            "match": match_mode,
                            "reason": plan["reason"],
                            "updates": {},
                            "local": local_result,
                        },
                        last_error=None,
                        applied_at=run_now,
                        now=run_now,
                    )
                continue

            updates = dict(plan.get("updates") or {})
            if updates:
                target_fields = {
                    key: _person_write_value(value)
                    if key == "直属上级"
                    else value
                    for key, value in updates.items()
                }
                target_table_id = OFFBOARD_TABLE_ID if offboard_only else ROSTER_TABLE_ID
                if dry_run:
                    roster_fields.update(target_fields)
                else:
                    try:
                        reader.update_bitable_record(
                            app_token, target_table_id, roster_record_id, target_fields
                        )
                        roster_fields.update(target_fields)
                        _refresh_ledger_cache(
                            db, target_table_id, roster_record_id, target_fields
                        )
                    except Exception as exc:  # noqa: BLE001 - 记录失败供下轮重试
                        phase_failed = True
                        error_text = safe_exception_text(exc)[:500]
                        summary["failed"] += 1
                        summary["errors"].append(
                            {
                                "flow": flow,
                                "recordId": record_id,
                                "name": roster_name,
                                "error": error_text,
                            }
                        )
                        log_exception(
                            logger,
                            f"hr_ledger_apply 回写花名册失败 flow={flow} record={record_id} roster={roster_record_id}",
                            exc=exc,
                        )
                        _persist_log(
                            db,
                            existing_log,
                            source_table_id=source_table_id,
                            record_id=record_id,
                            flow=flow,
                            status="failed",
                            target_record_id=roster_record_id,
                            summary={
                                "name": roster_name,
                                "match": match_mode,
                                "updates": updates,
                            },
                            last_error=error_text,
                            applied_at=None,
                            now=run_now,
                        )

            offboard_record_id: str | None = None
            if not phase_failed and offboard_entry is not None:
                if dry_run:
                    offboard.append(
                        {
                            "record_id": "(dry-run)",
                            "fields": offboard_entry["fields"],
                        }
                    )
                    offboard_record_id = "(dry-run)"
                else:
                    try:
                        created = reader.create_bitable_record(
                            app_token, OFFBOARD_TABLE_ID, offboard_entry["fields"]
                        )
                        offboard_record_id = str(
                            created.get("record_id") or created.get("id") or ""
                        )
                        offboard.append(
                            {
                                "record_id": offboard_record_id or "(unknown)",
                                "fields": offboard_entry["fields"],
                            }
                        )
                        _refresh_ledger_cache(
                            db,
                            OFFBOARD_TABLE_ID,
                            offboard_record_id or "",
                            offboard_entry["fields"],
                            create=True,
                        )
                    except Exception as exc:  # noqa: BLE001 - 花名册已改，下轮只补离职表
                        phase_failed = True
                        error_text = safe_exception_text(exc)[:500]
                        summary["failed"] += 1
                        summary["errors"].append(
                            {
                                "flow": flow,
                                "recordId": record_id,
                                "name": roster_name,
                                "error": f"写入员工离职表失败：{error_text}",
                            }
                        )
                        log_exception(
                            logger,
                            f"hr_ledger_apply 写入员工离职表失败 flow={flow} record={record_id} name={roster_name}",
                            exc=exc,
                        )
                        _persist_log(
                            db,
                            existing_log,
                            source_table_id=source_table_id,
                            record_id=record_id,
                            flow=flow,
                            status="failed",
                            target_record_id=roster_record_id,
                            summary={
                                "name": roster_name,
                                "match": match_mode,
                                "updates": updates,
                                "offboardCreated": False,
                            },
                            last_error=error_text,
                            applied_at=None,
                            now=run_now,
                        )

            if phase_failed:
                continue

            local_result = _sync_local_side(
                db,
                flow=flow,
                open_ids=open_ids,
                name=roster_name or applicant_name,
                fields=fields,
                plan=plan,
                dry_run=dry_run,
                run_now=run_now,
            )

            if not updates and not offboard_record_id:
                summary["skipped"] += 1
                change = {
                    "flow": flow,
                    "recordId": record_id,
                    "name": roster_name,
                    "outcome": "skipped",
                    "reason": "already_in_sync",
                    "local": local_result,
                }
            else:
                summary["applied"] += 1
                change = {
                    "flow": flow,
                    "recordId": record_id,
                    "name": roster_name,
                    "outcome": "applied",
                    "match": match_mode,
                    "updatedFields": sorted(updates.keys()),
                    "offboardCreated": offboard_record_id is not None,
                    "local": local_result,
                }
                if offboard_only:
                    change["offboardUpdated"] = roster_record_id
            if offboard_record_id:
                change["offboardRecordId"] = offboard_record_id
            summary["changes"].append(change)

            log_payload = {
                "name": roster_name,
                "match": match_mode,
                "updates": updates,
                "offboardCreated": offboard_record_id is not None,
                "offboardRecordId": offboard_record_id,
                "reason": "",
                "local": local_result,
            }
            if not dry_run:
                _persist_log(
                    db,
                    existing_log,
                    source_table_id=source_table_id,
                    record_id=record_id,
                    flow=flow,
                    status="applied",
                    target_record_id=roster_record_id,
                    summary=log_payload,
                    last_error=None,
                    applied_at=run_now,
                    now=run_now,
                )
                if offboard_only or offboard_new:
                    logger.info(
                        "hr_ledger_apply 离职兜底 flow=%s record=%s match=%s offboardOnly=%s offboardNew=%s",
                        flow,
                        record_id,
                        match_mode,
                        offboard_only,
                        offboard_new,
                    )
                logger.info(
                    "hr_ledger_apply applied flow=%s record=%s name=%s roster=%s "
                    "fields=%s offboard=%s match=%s dry_run=%s duration_ms=%s",
                    flow,
                    record_id,
                    roster_name,
                    roster_record_id,
                    ",".join(sorted(updates.keys())) or "-",
                    offboard_record_id or "-",
                    match_mode,
                    dry_run,
                    int((time.perf_counter() - started) * 1000),
                )

    if summary["failed"] and summary["processed"]:
        summary["status"] = "partial" if (summary["applied"] or summary["skipped"]) else "error"
    summary["durationMs"] = int((time.perf_counter() - started) * 1000)
    logger.info(
        "hr_ledger_apply finished status=%s dry_run=%s processed=%s applied=%s skipped=%s failed=%s duration_ms=%s",
        summary["status"],
        dry_run,
        summary["processed"],
        summary["applied"],
        summary["skipped"],
        summary["failed"],
        summary["durationMs"],
    )
    return summary


def apply_from_settings(
    db: Session,
    *,
    dry_run: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """按配置立即执行一次自动回写（供手动接口调用）。"""
    app_token = (settings.hr_ledger_app_token or "").strip()
    if not app_token:
        raise ValueError("未配置人事台账多维表格（HR_LEDGER_APP_TOKEN）")
    client, reader = build_reader_from_settings()
    try:
        return apply_hr_ledger_changes(
            db, app_token=app_token, reader=reader, dry_run=dry_run, now=now
        )
    finally:
        try:
            client.close()
        except Exception:  # pragma: no cover
            pass


__all__ = [
    "FLOW_PROBATION",
    "FLOW_RESIGNATION",
    "FLOW_SPECS",
    "OFFBOARD_TABLE_ID",
    "PROBATION_TABLE_ID",
    "RESIGNATION_TABLE_ID",
    "ROSTER_TABLE_ID",
    "apply_from_settings",
    "apply_hr_ledger_changes",
]
