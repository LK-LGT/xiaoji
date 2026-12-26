"""飞书审批实例 → 人事台账实时穿透（2026-12-26）。

背景：转正申请 / 离职申请原先要等飞书「自动数据」多维表格写入后才进入系统，
审批中（或自动化延迟/失败）时系统看不到。本模块直接拉取飞书审批实例：

- 两个审批定义：转正申请、离职申请（definitionCode 固定配置）；
- 以「申请编号」与多维表格已有行去重：多维表格已有该编号时，用审批实例的
  最新状态刷新该行（如 审批中 → 已通过）；多维表格还没有时，在本地台账
  记录中补一条 ``approval:<instance_code>`` 行（审批中/已拒绝等也能立刻展示）；
- 多维表格随后写入同编号行时，本地补行自动删除并与多维表格行合并；
- 只读飞书审批 API，不写飞书多维表格，不与飞书侧自动化冲突。
"""

from __future__ import annotations

import json
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.observability import log_exception, safe_exception_text
from ..domain.models import Employee, HrLedgerRecord, HrLedgerTable
from .feishu_client import FeishuError
from .hr_ledger_apply import (
    PROBATION_TABLE_ID,
    RESIGNATION_TABLE_ID,
    apply_from_settings,
)
from .hr_ledger_sync import _format_timestamp
from .weekly_report_reminder import local_now

logger = logging.getLogger(__name__)

FLOW_PROBATION = "probation"
FLOW_RESIGNATION = "resignation"

#: 飞书审批定义 → 人事台账数据表（2026-12-26 用户提供的 definitionCode）
APPROVAL_LEDGER_SPECS: tuple[dict[str, Any], ...] = (
    {
        "flow": FLOW_PROBATION,
        "approval_code": "D1667632-83DB-4905-AE63-1A032223D964",
        "table_id": PROBATION_TABLE_ID,
        "lookback_days": 180,
    },
    {
        "flow": FLOW_RESIGNATION,
        "approval_code": "8B8621DE-FC51-41FC-B60C-099A3B495A3A",
        "table_id": RESIGNATION_TABLE_ID,
        "lookback_days": 180,
    },
)

#: 飞书审批实例状态 → 台账「申请状态」选项文本
APPROVAL_STATUS_MAP: dict[str, str] = {
    "PENDING": "审批中",
    "APPROVED": "已通过",
    "REJECTED": "已拒绝",
    "CANCELED": "已撤销",
    "DELETED": "已删除",
    "TERMINATED": "已终止",
    "TIMEOUT_CLOSED": "超时关闭",
}

RECORD_ID_PREFIX = "approval:"

#: 两个流程在台账里的列（与多维表格字段名保持一致，前端直接按列展示）
PROBATION_COLUMNS: tuple[str, ...] = (
    "申请编号",
    "申请状态",
    "审批流程",
    "发起时间",
    "完成时间",
    "发起人",
    "发起人部门",
    "当前处理人",
    "审批节点",
    "所属部门",
    "申请人",
    "职位",
    "入职日期",
    "转正日期",
    "试用期工作总结",
    "备注",
    "部门",
    "SourceID",
    "申请人部门",
)
RESIGNATION_COLUMNS: tuple[str, ...] = (
    "申请编号",
    "申请状态",
    "审批流程",
    "发起时间",
    "完成时间",
    "发起人",
    "发起人部门",
    "当前处理人",
    "审批节点",
    "申请人",
    "申请人部门",
    "申请人岗位",
    "最后工作日",
    "离职原因",
    "工作交接接收人",
    "交接清单文档、账号密码台账、资产等",
    "SourceID",
)

#: 进程内 open_id → 姓名缓存（避免每 60 秒重复查通讯录）
_NAME_CACHE: dict[str, str] = {}
_NAME_CACHE_MAX = 1000


def _now_ms(now: datetime | None = None) -> int:
    """当前时间毫秒时间戳（now 视为本地时间，与调度器一致）。"""
    if now is None:
        return int(time.time() * 1000)
    return int(now.timestamp() * 1000)


def _padding_timestamp_ms(value: Any) -> int:
    """把（可能为空的）毫秒时间戳字符串转成 int，无效返回 0。"""
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _date_text(value: Any) -> str:
    """审批表单日期值 "2026-10-26T00:00:00+08:00" → "2026-10-26"。"""
    text = str(value or "").strip()
    if not text:
        return ""
    return text.split("T", 1)[0][:10]


def _widgets(instance: dict[str, Any]) -> dict[str, dict[str, Any]]:
    raw = instance.get("form")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = []
    result: dict[str, dict[str, Any]] = {}
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and item.get("name"):
                result[str(item["name"])] = item
    return result


def _widget_text(widget: dict[str, Any] | None) -> str:
    if not widget:
        return ""
    value = widget.get("value")
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, dict):
                text = str(item.get("name") or item.get("text") or "").strip()
            else:
                text = str(item or "").strip()
            if text:
                parts.append(text)
        return "、".join(parts)
    if isinstance(value, dict):
        return str(value.get("name") or value.get("text") or "").strip()
    return str(value or "").strip()


def _widget_date(widget: dict[str, Any] | None) -> str:
    if not widget:
        return ""
    return _date_text(widget.get("value"))


def _contact_open_ids(widget: dict[str, Any] | None) -> list[str]:
    if not widget:
        return []
    ids: list[str] = []
    raw_open_ids = widget.get("open_ids")
    if isinstance(raw_open_ids, list):
        ids.extend(str(x) for x in raw_open_ids if str(x).startswith("ou_"))
    value = widget.get("value")
    if isinstance(value, list):
        ids.extend(str(x) for x in value if isinstance(x, str) and x.startswith("ou_"))
    elif isinstance(value, str) and value.startswith("ou_"):
        ids.append(value)
    seen: set[str] = set()
    ordered: list[str] = []
    for item in ids:
        if item not in seen:
            seen.add(item)
            ordered.append(item)
    return ordered


def _resolve_names(
    db: Session | None,
    client: Any,
    open_ids: list[str],
) -> str:
    """open_id → 姓名：先查进程缓存 / 本地员工表，再调飞书通讯录。"""
    names: list[str] = []
    for open_id in open_ids:
        name = _NAME_CACHE.get(open_id, "")
        if not name and db is not None:
            try:
                employee = db.execute(
                    select(Employee).where(Employee.feishu_open_id == open_id)
                ).scalars().first()
                if employee is not None:
                    name = str(employee.name or "").strip()
            except Exception:  # noqa: BLE001 - 查询失败走通讯录
                db.rollback()
                name = ""
        if not name and client is not None:
            try:
                user = client.fetch_employee(open_id)
                if isinstance(user, dict):
                    name = str(user.get("name") or "").strip()
            except Exception:  # noqa: BLE001 - 无通讯录权限时退化为空
                name = ""
        if name:
            if len(_NAME_CACHE) >= _NAME_CACHE_MAX:
                _NAME_CACHE.clear()
            _NAME_CACHE[open_id] = name
        if name and name not in names:
            names.append(name)
    return "、".join(names)


def _pending_nodes(instance: dict[str, Any]) -> tuple[str, str]:
    """取审批中节点的 (处理人 open_id 列表, 节点名列表)。"""
    node_names: list[str] = []
    open_ids: list[str] = []
    tasks = instance.get("task_list") or instance.get("tasks") or []
    if isinstance(tasks, list):
        for task in tasks:
            if not isinstance(task, dict):
                continue
            if str(task.get("status") or "").upper() != "PENDING":
                continue
            node_name = str(task.get("node_name") or "").strip()
            if node_name and node_name not in node_names:
                node_names.append(node_name)
            open_id = str(task.get("open_id") or "").strip()
            if open_id and open_id not in open_ids:
                open_ids.append(open_id)
    return ",".join(open_ids), "、".join(node_names)


def build_approval_row(
    db: Session | None,
    client: Any,
    spec: dict[str, Any],
    instance: dict[str, Any],
) -> dict[str, str] | None:
    """审批实例详情 → 台账行数据（全部为展示文本）。无申请编号返回 None。"""
    serial = str(instance.get("serial_number") or "").strip()
    if not serial:
        return None
    widgets = _widgets(instance)
    applicant_open_ids = _contact_open_ids(widgets.get("申请人")) or _contact_open_ids(
        widgets.get("发起人")
    )
    applicant_name = _resolve_names(db, client, applicant_open_ids)
    if not applicant_name:
        applicant_name = str(instance.get("employee_name") or "").strip()
    dept_name = _widget_text(widgets.get("申请人部门"))
    handler_ids_text, node_text = _pending_nodes(instance)
    handler_name = _resolve_names(
        db, client, [x for x in handler_ids_text.split(",") if x]
    )
    status_raw = str(instance.get("status") or "").upper()
    status_cn = APPROVAL_STATUS_MAP.get(status_raw, status_raw)
    start_text = _format_timestamp(_padding_timestamp_ms(instance.get("start_time")))
    end_text = _format_timestamp(_padding_timestamp_ms(instance.get("end_time")))
    flow_name = str(instance.get("approval_name") or "").strip()
    if not flow_name:
        flow_name = "转正申请" if spec["flow"] == FLOW_PROBATION else "离职申请"

    common: dict[str, str] = {
        "申请编号": serial,
        "申请状态": status_cn,
        "审批流程": flow_name,
        "发起时间": start_text,
        "完成时间": end_text,
        "发起人": applicant_name,
        "发起人部门": dept_name,
        "当前处理人": handler_name,
        "审批节点": node_text,
        "申请人": applicant_name,
        "申请人部门": dept_name,
        "SourceID": "",
    }
    if spec["flow"] == FLOW_PROBATION:
        row = dict(common)
        row.update(
            {
                "所属部门": "",
                "职位": _widget_text(widgets.get("职位")),
                "入职日期": _widget_date(widgets.get("入职日期")),
                "转正日期": _widget_date(widgets.get("转正日期")),
                "试用期工作总结": _widget_text(widgets.get("试用期工作总结")),
                "备注": _widget_text(widgets.get("备注")),
                "部门": "",
            }
        )
        return {key: row.get(key, "") for key in PROBATION_COLUMNS}

    row = dict(common)
    handover = _contact_open_ids(widgets.get("工作交接接收人"))
    row.update(
        {
            "申请人岗位": _widget_text(widgets.get("申请人岗位")),
            "最后工作日": _widget_date(widgets.get("最后工作日")),
            "离职原因": _widget_text(widgets.get("离职原因")),
            "工作交接接收人": _resolve_names(db, client, handover)
            or _widget_text(widgets.get("工作交接接收人")),
            "交接清单文档、账号密码台账、资产等": _widget_text(
                widgets.get("交接清单文档、账号密码台账、资产等")
            ),
        }
    )
    return {key: row.get(key, "") for key in RESIGNATION_COLUMNS}


def fetch_approval_instances(
    client: Any,
    approval_code: str,
    *,
    start_ms: int,
    end_ms: int,
) -> list[dict[str, Any]]:
    """拉取时间窗口内某审批定义的实例详情列表。"""
    instance_ids: list[str] = []
    page_token: str | None = None
    while True:
        params: dict[str, str] = {
            "approval_code": approval_code,
            "start_time": str(start_ms),
            "end_time": str(end_ms),
            "page_size": "100",
        }
        if page_token:
            params["page_token"] = page_token
        data = client._request("GET", "/approval/v4/instances", params=params)
        for instance_id in data.get("instance_code_list") or []:
            text = str(instance_id or "").strip()
            if text and text not in instance_ids:
                instance_ids.append(text)
        if not data.get("has_more"):
            break
        page_token = str(data.get("page_token") or "").strip()
        if not page_token:
            break
    details: list[dict[str, Any]] = []
    for instance_id in instance_ids:
        data = client._request("GET", f"/approval/v4/instances/{instance_id}")
        detail = data.get("instance") if isinstance(data.get("instance"), dict) else data
        if isinstance(detail, dict) and detail.get("status"):
            details.append({**detail, "instance_code": instance_id})
    return details


def _merge_row(existing: dict[str, Any], incoming: dict[str, str]) -> dict[str, Any]:
    """多维表格行 + 审批实例行合并：审批侧非空值优先，空值保留多维表格原值。"""
    merged = dict(existing or {})
    for key, value in incoming.items():
        if value:
            merged[key] = value
    return merged


def sync_approval_ledger(
    db: Session,
    *,
    client: Any,
    now: datetime | None = None,
    specs: tuple[dict[str, Any], ...] | list[dict[str, Any]] = APPROVAL_LEDGER_SPECS,
) -> dict[str, Any]:
    """拉取转正/离职审批实例并合并进本地人事台账记录。"""
    started = time.perf_counter()
    sync_now = now or local_now()
    end_ms = _now_ms(sync_now)
    summary: dict[str, Any] = {
        "status": "ok",
        "syncedAt": sync_now.isoformat(),
        "pending": 0,
        "approved": 0,
        "created": 0,
        "updated": 0,
        "removed": 0,
        "tables": [],
        "errors": [],
    }
    for spec in specs:
        table_id = str(spec["table_id"])
        flow = str(spec.get("flow") or "")
        lookback_days = int(spec.get("lookback_days") or 180)
        started_table = time.perf_counter()
        try:
            instances = fetch_approval_instances(
                client,
                str(spec["approval_code"]),
                start_ms=end_ms - lookback_days * 86_400_000,
                end_ms=end_ms,
            )
            rows: list[tuple[str, dict[str, str]]] = []
            for instance in instances:
                row = build_approval_row(db, client, spec, instance)
                if row is None:
                    continue
                serial = row["申请编号"]
                if any(existing_serial == serial for existing_serial, _ in rows):
                    continue
                rows.append((str(instance.get("instance_code") or ""), row))
                if row["申请状态"] == "审批中":
                    summary["pending"] += 1
                elif row["申请状态"] == "已通过":
                    summary["approved"] += 1

            table = db.get(HrLedgerTable, table_id)
            if table is None:
                table = HrLedgerTable(
                    table_id=table_id,
                    name="转正申请-自动数据" if flow == FLOW_PROBATION else "离职申请-自动数据",
                    columns=[],
                    record_count=0,
                    sort_order=4 if flow == FLOW_PROBATION else 5,
                )
                db.add(table)
                db.flush()

            existing_rows = (
                db.execute(
                    select(HrLedgerRecord).where(HrLedgerRecord.table_id == table_id)
                )
                .scalars()
                .all()
            )
            bitable_rows = [
                r for r in existing_rows if not str(r.record_id).startswith(RECORD_ID_PREFIX)
            ]
            api_rows = {
                str(r.record_id): r
                for r in existing_rows
                if str(r.record_id).startswith(RECORD_ID_PREFIX)
            }
            bitable_by_serial = {
                str((r.data or {}).get("申请编号") or "").strip(): r
                for r in bitable_rows
                if str((r.data or {}).get("申请编号") or "").strip()
            }
            current_api_ids: set[str] = set()
            created = updated = removed = 0
            columns: list[str] = list(table.columns or [])
            extra_index = 0
            for _instance_code, row in rows:
                serial = row["申请编号"]
                for key in row:
                    if key not in columns:
                        columns.append(key)
                bitable_row = bitable_by_serial.get(serial)
                if bitable_row is not None:
                    old_data = dict(bitable_row.data or {})
                    merged = _merge_row(old_data, row)
                    if merged != old_data:
                        bitable_row.data = merged
                        updated += 1
                    continue
                record_id = None
                for rid, api_row in api_rows.items():
                    if str((api_row.data or {}).get("申请编号") or "").strip() == serial:
                        record_id = rid
                        break
                if record_id is None:
                    record_id = f"{RECORD_ID_PREFIX}{_instance_code or serial}"
                current_api_ids.add(record_id)
                api_row = api_rows.get(record_id)
                if api_row is not None:
                    old_data = dict(api_row.data or {})
                    if old_data != row:
                        api_row.data = row
                        updated += 1
                else:
                    extra_index += 1
                    db.add(
                        HrLedgerRecord(
                            table_id=table_id,
                            record_id=record_id,
                            sort_index=-1000 + extra_index,
                            data=row,
                            synced_at=sync_now,
                        )
                    )
                    created += 1
            for rid, api_row in api_rows.items():
                serial = str((api_row.data or {}).get("申请编号") or "").strip()
                if rid not in current_api_ids or serial in bitable_by_serial:
                    db.delete(api_row)
                    removed += 1
            table.columns = columns
            table.record_count = len(bitable_rows) + created + len(
                [rid for rid in current_api_ids if rid in api_rows]
            )
            table.last_synced_at = sync_now
            table.last_error = None
            table.updated_at = sync_now
            db.commit()
            summary["created"] += created
            summary["updated"] += updated
            summary["removed"] += removed
            summary["tables"].append(
                {
                    "tableId": table_id,
                    "flow": flow,
                    "status": "ok",
                    "instances": len(rows),
                    "created": created,
                    "updated": updated,
                    "removed": removed,
                }
            )
            logger.info(
                "hr_ledger_approval table_id=%s flow=%s status=ok instances=%s created=%s updated=%s removed=%s duration_ms=%s",
                table_id,
                flow,
                len(rows),
                created,
                updated,
                removed,
                round((time.perf_counter() - started_table) * 1000),
            )
        except Exception as exc:  # noqa: BLE001 - 单表单流程失败不影响其他流程
            db.rollback()
            error_text = safe_exception_text(exc)[:500]
            summary["status"] = "partial" if summary["tables"] else "error"
            summary["errors"].append({"tableId": table_id, "flow": flow, "error": error_text})
            log_exception(logger, f"hr_ledger_approval 失败 flow={flow}", exc=exc)
    summary["durationMs"] = round((time.perf_counter() - started) * 1000)
    logger.info(
        "hr_ledger_approval finished status=%s pending=%s approved=%s created=%s updated=%s removed=%s duration_ms=%s",
        summary["status"],
        summary["pending"],
        summary["approved"],
        summary["created"],
        summary["updated"],
        summary["removed"],
        summary["durationMs"],
    )
    return summary


#: 审批任务节点状态 → 中文
TASK_STATUS_MAP: dict[str, str] = {
    "PENDING": "审批中",
    "APPROVED": "已通过",
    "REJECTED": "已拒绝",
    "DONE": "已完成",
    "TRANSFERRED": "已转交",
    "DELETED": "已删除",
    "CANCELED": "已撤销",
    "TERMINATED": "已终止",
}


def _approval_spec_by_table(table_id: str) -> dict[str, Any] | None:
    for spec in APPROVAL_LEDGER_SPECS:
        if str(spec["table_id"]) == str(table_id):
            return spec
    return None


def _format_form_items(
    db: Session | None,
    client: Any,
    instance: dict[str, Any],
) -> list[dict[str, str]]:
    """审批表单 → [{name, value}]（联系人/日期做可读转换）。"""
    items: list[dict[str, str]] = []
    for name, widget in _widgets(instance).items():
        widget_type = str(widget.get("type") or "")
        if widget_type == "contact":
            open_ids = _contact_open_ids(widget)
            value = _resolve_names(db, client, open_ids) if open_ids else _widget_text(widget)
        elif widget_type == "date":
            value = _widget_date(widget)
        else:
            value = _widget_text(widget)
        items.append({"name": name, "value": value})
    return items


def build_approval_detail(
    db: Session | None,
    client: Any,
    spec: dict[str, Any],
    instance: dict[str, Any],
    *,
    viewer_open_id: str = "",
) -> dict[str, Any]:
    """审批实例 → 前端「查看审批」抽屉所需的结构化详情。"""
    row = build_approval_row(db, client, spec, instance) or {}
    status_raw = str(instance.get("status") or "").upper()
    viewer = (viewer_open_id or "").strip()
    tasks_out: list[dict[str, Any]] = []
    tasks = instance.get("task_list") or instance.get("tasks") or []
    if isinstance(tasks, list):
        for task in tasks:
            if not isinstance(task, dict):
                continue
            open_ids = []
            open_id = str(task.get("open_id") or "").strip()
            if open_id:
                open_ids.append(open_id)
            approver = _resolve_names(db, client, open_ids) or str(
                task.get("user_id") or ""
            ).strip()
            task_status = str(task.get("status") or "").upper()
            task_id = str(task.get("id") or task.get("task_id") or "").strip()
            tasks_out.append(
                {
                    "nodeName": str(task.get("node_name") or "").strip(),
                    "approver": approver,
                    "approverOpenId": open_id,
                    "taskId": task_id,
                    "status": task_status,
                    "statusLabel": TASK_STATUS_MAP.get(task_status, task_status),
                    "startTime": _format_timestamp(
                        _padding_timestamp_ms(task.get("start_time"))
                    ),
                    "endTime": _format_timestamp(
                        _padding_timestamp_ms(task.get("end_time"))
                    ),
                    "canDecide": bool(
                        viewer
                        and open_id
                        and open_id == viewer
                        and task_status == "PENDING"
                        and task_id
                        and status_raw == "PENDING"
                    ),
                }
            )
    return {
        "instanceCode": str(instance.get("instance_code") or "").strip(),
        "approvalCode": str(instance.get("approval_code") or spec["approval_code"]),
        "approvalName": str(
            instance.get("approval_name") or row.get("审批流程") or ""
        ).strip(),
        "serialNumber": row.get("申请编号")
        or str(instance.get("serial_number") or "").strip(),
        "status": status_raw,
        "statusLabel": APPROVAL_STATUS_MAP.get(status_raw, status_raw),
        "applicant": row.get("申请人") or "",
        "department": row.get("申请人部门") or "",
        "startTime": row.get("发起时间") or "",
        "endTime": row.get("完成时间") or "",
        "form": _format_form_items(db, client, instance),
        "tasks": tasks_out,
    }


def _find_approval_instance(
    client: Any,
    spec: dict[str, Any],
    *,
    serial: str | None = None,
    instance_code: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """按 instance_code（本地补行）或申请编号（多维表格行）定位审批实例。"""
    instance: dict[str, Any] | None = None
    code_text = (instance_code or "").strip()
    if code_text.startswith(RECORD_ID_PREFIX):
        code_text = code_text[len(RECORD_ID_PREFIX) :]
    if code_text:
        data = client._request("GET", f"/approval/v4/instances/{code_text}")
        detail = data.get("instance") if isinstance(data.get("instance"), dict) else data
        if isinstance(detail, dict) and detail.get("status"):
            instance = {**detail, "instance_code": code_text}
    if instance is None:
        serial_text = (serial or "").strip()
        if not serial_text:
            return None
        end_ms = _now_ms(now)
        lookback_days = int(spec.get("lookback_days") or 180)
        instances = fetch_approval_instances(
            client,
            str(spec["approval_code"]),
            start_ms=end_ms - lookback_days * 86_400_000,
            end_ms=end_ms,
        )
        for item in instances:
            if str(item.get("serial_number") or "").strip() == serial_text:
                instance = item
                break
    return instance


def get_approval_detail(
    db: Session | None,
    *,
    client: Any,
    table_id: str,
    serial: str | None = None,
    instance_code: str | None = None,
    now: datetime | None = None,
    viewer_open_id: str = "",
) -> dict[str, Any] | None:
    """按 instance_code（本地补行）或申请编号（多维表格行）查看审批详情。"""
    spec = _approval_spec_by_table(table_id)
    if spec is None:
        raise ValueError("该数据表不支持查看审批")
    instance = _find_approval_instance(
        client, spec, serial=serial, instance_code=instance_code, now=now
    )
    if instance is None:
        return None
    return build_approval_detail(
        db, client, spec, instance, viewer_open_id=viewer_open_id
    )


DECISION_ENDPOINTS: dict[str, str] = {
    "approve": "/approval/v4/tasks/approve",
    "reject": "/approval/v4/tasks/reject",
}

_DECISION_ERROR_TEXT: dict[int, str] = {
    1390002: "审批定义不存在，请检查审批配置",
    1390003: "审批实例不存在",
    1390010: "审批任务不存在（可能已被处理或转交），请刷新后重试",
    1390018: "该审批包含手写签名，无法在系统内处理，请在飞书中操作",
}


def decide_approval_task(
    db: Session,
    *,
    client: Any,
    table_id: str,
    action: str,
    approver_open_id: str,
    instance_code: str | None = None,
    serial: str | None = None,
    comment: str = "",
    operator_id: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    """在系统内直接同意/拒绝飞书审批任务，并回传台账与花名册。

    使用应用 tenant_access_token 代审批人操作（``user_id_type=open_id``），
    操作人必须是该实例当前 PENDING 审批节点的审批人。
    """
    started = time.perf_counter()
    action_text = (action or "").strip().lower()
    endpoint = DECISION_ENDPOINTS.get(action_text)
    if endpoint is None:
        raise ValueError("不支持的审批动作")
    spec = _approval_spec_by_table(table_id)
    if spec is None:
        raise ValueError("该数据表不支持审批操作")
    viewer = (approver_open_id or "").strip()
    if not viewer:
        raise PermissionError("当前账号未绑定飞书身份，无法代为审批")
    instance = _find_approval_instance(
        client, spec, serial=serial, instance_code=instance_code, now=now
    )
    if instance is None:
        raise ValueError("未找到对应的飞书审批实例")
    instance_status = str(instance.get("status") or "").upper()
    if instance_status != "PENDING":
        raise ValueError(
            f"该审批当前状态为「{APPROVAL_STATUS_MAP.get(instance_status, instance_status)}」，无需处理"
        )
    instance_id = str(instance.get("instance_code") or "").strip()
    approval_code = str(instance.get("approval_code") or spec["approval_code"])
    task_id = ""
    for task in instance.get("task_list") or instance.get("tasks") or []:
        if not isinstance(task, dict):
            continue
        if (
            str(task.get("status") or "").upper() == "PENDING"
            and str(task.get("open_id") or "").strip() == viewer
        ):
            task_id = str(task.get("id") or task.get("task_id") or "").strip()
            break
    if not task_id:
        raise PermissionError("你不是当前审批节点的审批人，无法审批")

    payload: dict[str, Any] = {
        "approval_code": approval_code,
        "instance_code": instance_id,
        "user_id": viewer,
        "task_id": task_id,
        "comment": (comment or "").strip(),
    }
    form_text = instance.get("form")
    if isinstance(form_text, str) and form_text.strip():
        payload["form"] = form_text
    try:
        client._request(
            "POST",
            endpoint,
            params={"user_id_type": "open_id"},
            json=payload,
        )
    except FeishuError as exc:
        code = exc.code if isinstance(exc.code, int) else None
        friendly = _DECISION_ERROR_TEXT.get(code or 0)
        if friendly:
            raise ValueError(friendly) from exc
        raise

    serial_text = str(instance.get("serial_number") or "").strip()
    logger.info(
        "hr_ledger_approval decision by=%s action=%s table=%s instance=%s serial=%s task=%s duration_ms=%.0f",
        operator_id or "-",
        action_text,
        table_id,
        instance_id,
        serial_text or "-",
        task_id,
        (time.perf_counter() - started) * 1000,
    )

    # 回传：刷新台账状态 → 已通过时自动回写飞书花名册
    sync_summary: dict[str, Any] = {}
    try:
        sync_summary = sync_approval_ledger(db, client=client, now=now)
    except Exception as exc:  # noqa: BLE001 - 审批已成功，刷新失败不回滚审批结果
        db.rollback()
        log_exception(logger, "审批成功后台账刷新失败", exc=exc)
        sync_summary = {"status": "error", "error": safe_exception_text(exc)[:300]}
    apply_summary: dict[str, Any] | None = None
    if settings.hr_ledger_apply_enabled:
        try:
            apply_summary = apply_from_settings(db, now=now)
        except Exception as exc:  # noqa: BLE001 - 回写失败不影响审批结果
            db.rollback()
            log_exception(logger, "审批成功后自动回写异常", exc=exc)
            apply_summary = {"status": "error", "error": safe_exception_text(exc)[:300]}

    detail = get_approval_detail(
        db,
        client=client,
        table_id=table_id,
        serial=serial_text or serial,
        instance_code=instance_id,
        now=now,
        viewer_open_id=viewer,
    )
    if detail is None:
        detail = build_approval_detail(
            db, client, spec, {**instance, "status": "APPROVED" if action_text == "approve" else "REJECTED"},
            viewer_open_id=viewer,
        )
    detail = {**detail, "sync": sync_summary, "apply": apply_summary}
    logger.info(
        "hr_ledger_approval decision finished action=%s instance=%s status=%s apply_status=%s duration_ms=%.0f",
        action_text,
        instance_id,
        detail.get("statusLabel"),
        (apply_summary or {}).get("status", "-"),
        (time.perf_counter() - started) * 1000,
    )
    return detail


__all__ = [
    "APPROVAL_LEDGER_SPECS",
    "APPROVAL_STATUS_MAP",
    "PROBATION_COLUMNS",
    "RECORD_ID_PREFIX",
    "RESIGNATION_COLUMNS",
    "build_approval_detail",
    "build_approval_row",
    "decide_approval_task",
    "fetch_approval_instances",
    "get_approval_detail",
    "sync_approval_ledger",
]
