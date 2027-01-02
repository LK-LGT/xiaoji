"""人事台账同步 —— 把飞书多维表格（人力资源管理数据源）读入本地并展示。

设计：
- 只读拉取飞书多维表格的 11 张数据表，归一化成可展示的文本后落库；
- 每张表独立事务：某张表失败不影响其他表，失败原因记在 ``last_error``；
- 身份证号、银行卡号在落库前脱敏（只保留前 4 后 4），不把完整敏感值写入业务库；
- 不做写回飞书（写回需单独评审列权限与冲突处理）。
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.observability import log_exception, safe_exception_text, safe_message
from ..domain.models import HrLedgerRecord, HrLedgerTable
from .feishu_client import FeishuClient
from .feishu_table import FeishuTableReader

logger = logging.getLogger(__name__)

#: 飞书「人力资源管理数据源」多维表格的数据表清单（2026-12-21 实测）。
DEFAULT_TABLE_SPECS: tuple[dict[str, Any], ...] = (
    {"tableId": "tbltFhKQCJMTnjQi", "name": "员工在职花名册", "sortOrder": 1},
    {"tableId": "tblnS3ZcbgvysBqi", "name": "员工离职", "sortOrder": 2},
    {"tableId": "tbl8H3Un0b7Ymybl", "name": "入职资料台账", "sortOrder": 3},
    {"tableId": "tblU0LEJtUNzx3Rz", "name": "转正申请-自动数据", "sortOrder": 4},
    {"tableId": "tblVFVdJqkOwXli8", "name": "离职申请-自动数据", "sortOrder": 5},
    {"tableId": "tbl5rTyguQ6HCbGs", "name": "招聘需求-自动数据", "sortOrder": 6},
    {"tableId": "tbl5ppjl5BWZvaMX", "name": "招聘-HC人物画像", "sortOrder": 7},
    {"tableId": "tbl7sar7ELTEcMrx", "name": "招聘-2026邀约表", "sortOrder": 8},
    {"tableId": "tblMyl24BprzaeL7", "name": "待入职信息", "sortOrder": 9},
    {"tableId": "tbltmu5XXLv1d7kk", "name": "绩效改进台账", "sortOrder": 10},
    {"tableId": "tbl48oZcB1eS4VCM", "name": "面谈记录表", "sortOrder": 11},
)

#: 落库前脱敏的列（完整值不写入业务库，也不进日志）。
SENSITIVE_MASK_FIELDS = frozenset({"身份证号码", "银行卡号"})

#: 申请类台账（转正申请/离职申请/招聘需求）支持按审批状态筛选。
STATUS_FILTER_FIELD = "申请状态"
STATUS_FILTER_TABLE_IDS = frozenset(
    {"tblU0LEJtUNzx3Rz", "tblVFVdJqkOwXli8", "tbl5rTyguQ6HCbGs"}
)
STATUS_FILTER_OPTIONS: tuple[str, ...] = (
    "审批中",
    "已通过",
    "已拒绝",
    "已撤销",
    "已删除",
    "已终止",
    "超时关闭",
)

#: 飞书多维表格字段类型：日期 / 查找引用
_FIELD_TYPE_DATE = 5
_FIELD_TYPE_LOOKUP = 19


def _looks_like_ms_timestamp(value: int | float) -> bool:
    """毫秒时间戳的合理区间（约 1973 ~ 5138 年），用于识别查找引用里的日期数组。"""
    return 100_000_000_000 <= abs(float(value)) < 100_000_000_000_000


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def mask_sensitive(value: str) -> str:
    """身份证 / 银行卡只保留前 4 后 4，短值全部打码。"""
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) <= 8:
        return "*" * len(text)
    return f"{text[:4]}{'*' * (len(text) - 8)}{text[-4:]}"


def _format_timestamp(value: Any) -> str:
    """飞书日期字段是毫秒时间戳，按 UTC+8 输出日期文本。"""
    try:
        ms = float(value)
    except (TypeError, ValueError):
        return str(value)
    if ms <= 0:
        return ""
    try:
        dt = datetime.fromtimestamp(ms / 1000, tz=UTC) + timedelta(hours=8)
    except (OverflowError, OSError, ValueError):
        return str(value)
    if dt.hour == 0 and dt.minute == 0 and dt.second == 0:
        return dt.strftime("%Y-%m-%d")
    return dt.strftime("%Y-%m-%d %H:%M")


def normalize_cell(
    value: Any,
    field_type: int | None = None,
    option_map: dict[str, str] | None = None,
) -> str:
    """把飞书多维表格单元格归一化成前端可展示的文本。

    不输出 dict/list 的 repr —— 人员、多选、附件、公式等结构化值统一取
    可读名称并以顿号拼接。查找引用（type=19）可能是人员对象、日期数组或
    选项 ID 数组，分别还原成姓名、日期文本与选项名称。
    """
    if value is None:
        return ""
    if field_type == _FIELD_TYPE_DATE and isinstance(value, (int, float)) and not isinstance(value, bool):
        return _format_timestamp(value)
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (int, float)):
        if _looks_like_ms_timestamp(value):
            return _format_timestamp(value)
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value)
    if isinstance(value, str):
        text = value.strip()
        if option_map and text in option_map:
            return option_map[text]
        return text
    if isinstance(value, list):
        if value and all(
            isinstance(item, dict) and item.get("type") == "text" for item in value
        ):
            return "".join(str(item.get("text") or "") for item in value).strip()
        parts: list[str] = []
        for item in value:
            text = normalize_cell(item, field_type, option_map)
            if text:
                parts.append(text)
        return "、".join(parts)
    if isinstance(value, dict):
        users = value.get("users")
        if isinstance(users, list):
            parts: list[str] = []
            for user in users:
                text = normalize_cell(user)
                if text:
                    parts.append(text)
            return "、".join(parts)
        for key in ("text", "name", "link", "value"):
            if key in value and value[key] not in (None, ""):
                return normalize_cell(value[key], field_type, option_map)
        return ""
    return str(value).strip()


def normalize_record(
    fields: dict[str, Any],
    field_types: dict[str, int] | None = None,
    field_options: dict[str, dict[str, str]] | None = None,
) -> dict[str, str]:
    """归一化一行记录；敏感列做脱敏。"""
    types = field_types or {}
    options = field_options or {}
    result: dict[str, str] = {}
    for key, value in fields.items():
        if key in SENSITIVE_MASK_FIELDS:
            result[key] = mask_sensitive(
                normalize_cell(value, types.get(key), options.get(key))
            )
        else:
            result[key] = normalize_cell(value, types.get(key), options.get(key))
    return result


def _options_from_field_def(field_def: dict[str, Any]) -> dict[str, str]:
    """从字段定义里取单选/多选选项的 id -> 名称映射。"""
    raw_options = (field_def.get("property") or {}).get("options") or []
    mapping: dict[str, str] = {}
    if not isinstance(raw_options, list):
        return mapping
    for option in raw_options:
        if not isinstance(option, dict):
            continue
        option_id = str(option.get("id") or "").strip()
        option_name = str(option.get("name") or "").strip()
        if option_id and option_name:
            mapping[option_id] = option_name
    return mapping


def _field_options_from_defs(
    reader: FeishuTableReader,
    app_token: str,
    field_defs: list[dict[str, Any]],
    target_fields_cache: dict[str, list[dict[str, Any]]],
) -> dict[str, dict[str, str]]:
    """收集字段选项映射；查找引用字段从目标表的被引用字段取选项。"""
    result: dict[str, dict[str, str]] = {}
    for field_def in field_defs:
        if not isinstance(field_def, dict):
            continue
        name = str(field_def.get("field_name") or "").strip()
        if not name:
            continue
        mapping = _options_from_field_def(field_def)
        if not mapping and field_def.get("type") == _FIELD_TYPE_LOOKUP:
            prop = field_def.get("property") or {}
            filter_info = prop.get("filter_info") or {}
            target_table = str(filter_info.get("target_table") or "").strip()
            target_field_id = str(prop.get("target_field") or "").strip()
            if target_table and target_field_id:
                if target_table not in target_fields_cache:
                    try:
                        target_fields_cache[target_table] = reader.list_bitable_fields(
                            app_token, target_table
                        )
                    except Exception:  # noqa: BLE001 - 解析不到选项时保持原值
                        target_fields_cache[target_table] = []
                for target_field in target_fields_cache.get(target_table, []):
                    if (
                        isinstance(target_field, dict)
                        and str(target_field.get("field_id") or "") == target_field_id
                    ):
                        mapping = _options_from_field_def(target_field)
                        break
        if mapping:
            result[name] = mapping
    return result


def _columns_from_fields(
    field_defs: list[dict[str, Any]], records: list[dict[str, Any]]
) -> tuple[list[str], dict[str, int]]:
    columns: list[str] = []
    field_types: dict[str, int] = {}
    for item in field_defs:
        name = str(item.get("field_name") or "").strip()
        if not name:
            continue
        if name not in field_types:
            columns.append(name)
        raw_type = item.get("type")
        if isinstance(raw_type, int):
            field_types[name] = raw_type
    for record in records:
        for key in (record.get("fields") or {}).keys():
            if key not in field_types:
                columns.append(key)
                field_types[key] = 0
    return columns, field_types


def sync_hr_ledger(
    db: Session,
    *,
    app_token: str,
    reader: FeishuTableReader,
    table_specs: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """同步全部数据表。每张表独立提交，单表失败不阻断其他表。"""
    specs = list(table_specs or DEFAULT_TABLE_SPECS)
    synced_at = now or _now()
    results: list[dict[str, Any]] = []
    target_fields_cache: dict[str, list[dict[str, Any]]] = {}

    for spec in specs:
        table_id = str(spec["tableId"])
        name = str(spec["name"])
        sort_order = int(spec.get("sortOrder") or 0)
        try:
            try:
                field_defs = reader.list_bitable_fields(app_token, table_id)
            except AttributeError:  # 兼容仅有读取记录的测试替身 / 旧适配器
                field_defs = []
            records = reader.read_bitable_records(app_token, table_id)
            columns, field_types = _columns_from_fields(field_defs, records)
            field_options = _field_options_from_defs(
                reader, app_token, field_defs, target_fields_cache
            )

            table = db.get(HrLedgerTable, table_id)
            if table is None:
                table = HrLedgerTable(
                    table_id=table_id,
                    name=name,
                    columns=[],
                    record_count=0,
                    sort_order=sort_order,
                )
                db.add(table)
            table.name = name
            table.sort_order = sort_order
            table.columns = columns
            table.last_synced_at = synced_at
            table.last_error = None
            table.updated_at = synced_at
            db.flush()

            db.execute(
                delete(HrLedgerRecord).where(HrLedgerRecord.table_id == table_id)
            )
            row_count = 0
            for index, record in enumerate(records):
                raw_fields = record.get("fields") or {}
                record_id = str(
                    record.get("record_id") or record.get("id") or f"{table_id}-{index}"
                )
                data = normalize_record(raw_fields, field_types, field_options)
                if not any(str(v).strip() for v in data.values()):
                    continue
                db.add(
                    HrLedgerRecord(
                        table_id=table_id,
                        record_id=record_id,
                        sort_index=index,
                        data=data,
                        synced_at=synced_at,
                    )
                )
                row_count += 1
            table.record_count = row_count
            db.commit()
            results.append(
                {
                    "tableId": table_id,
                    "name": name,
                    "status": "ok",
                    "recordCount": row_count,
                    "columnCount": len(columns),
                    "error": "",
                }
            )
            logger.info(
                "hr_ledger_sync table_id=%s status=ok records=%s columns=%s",
                table_id,
                row_count,
                len(columns),
            )
        except Exception as exc:  # noqa: BLE001 - 单表失败不阻断其他表
            db.rollback()
            error_text = safe_exception_text(exc)[:500]
            try:
                table = db.get(HrLedgerTable, table_id)
                if table is None:
                    table = HrLedgerTable(
                        table_id=table_id,
                        name=name,
                        columns=[],
                        record_count=0,
                        sort_order=sort_order,
                    )
                    db.add(table)
                table.last_error = safe_message(error_text)
                table.updated_at = synced_at
                db.commit()
            except Exception as save_exc:  # pragma: no cover - 记录错误本身失败
                db.rollback()
                log_exception(logger, "保存人事台账同步失败原因失败", exc=save_exc)
            results.append(
                {
                    "tableId": table_id,
                    "name": name,
                    "status": "error",
                    "recordCount": 0,
                    "columnCount": 0,
                    "error": error_text,
                }
            )
            logger.warning(
                "hr_ledger_sync table_id=%s status=error error_class=%s",
                table_id,
                type(exc).__name__,
            )

    ok_count = sum(1 for item in results if item["status"] == "ok")
    failed_count = len(results) - ok_count
    if failed_count == 0:
        status = "ok"
    elif ok_count > 0:
        status = "partial"
    else:
        status = "error"
    summary = {
        "status": status,
        "syncedAt": synced_at.isoformat(),
        "tableCount": len(results),
        "okCount": ok_count,
        "failedCount": failed_count,
        "totalRecords": sum(
            int(item["recordCount"]) for item in results if item["status"] == "ok"
        ),
        "tables": results,
    }
    logger.info(
        "hr_ledger_sync finished status=%s tables=%s ok=%s failed=%s records=%s",
        status,
        len(results),
        ok_count,
        failed_count,
        summary["totalRecords"],
    )
    return summary


def build_reader_from_settings() -> tuple[FeishuClient, FeishuTableReader]:
    app_id = (settings.feishu_app_id or "").strip()
    app_secret = (settings.feishu_app_secret or "").strip()
    if not app_id or not app_secret:
        raise RuntimeError("飞书应用凭证未配置（FEISHU_APP_ID / FEISHU_APP_SECRET）")
    client = FeishuClient(
        app_id=app_id,
        app_secret=app_secret,
        tenant_id=(settings.feishu_tenant_id or "").strip() or None,
    )
    return client, FeishuTableReader(client)


def sync_from_settings(db: Session, *, now: datetime | None = None) -> dict[str, Any]:
    """按配置立即同步一次（供 API 手动同步 / 调度器调用）。"""
    app_token = (settings.hr_ledger_app_token or "").strip()
    if not app_token:
        raise ValueError("未配置人事台账多维表格（HR_LEDGER_APP_TOKEN）")
    client, reader = build_reader_from_settings()
    try:
        summary = sync_hr_ledger(
            db, app_token=app_token, reader=reader, now=now
        )
        try:
            from .hr_ledger_approval import sync_approval_ledger

            summary["approval"] = sync_approval_ledger(db, client=client, now=now)
        except Exception as exc:  # noqa: BLE001 - 穿透失败不影响主同步结果
            db.rollback()
            log_exception(logger, "人事台账审批实例穿透失败", exc=exc)
            summary["approval"] = {
                "status": "error",
                "error": safe_exception_text(exc)[:500],
            }
        # 2026-12-30：花名册 → 本地员工档案对账（在职/离职/部门/直属上级/试用期），
        # 让考勤看板、推送名单与各类提醒跟着花名册更新。
        try:
            from .hr_roster_sync import reconcile_local_employees

            summary["rosterSync"] = reconcile_local_employees(
                db, app_token=app_token, reader=reader, now=now
            )
        except Exception as exc:  # noqa: BLE001 - 对账失败不影响台账同步结果
            db.rollback()
            log_exception(logger, "人事花名册本地员工对账失败", exc=exc)
            summary["rosterSync"] = {
                "status": "error",
                "error": safe_exception_text(exc)[:500],
            }
        return summary
    finally:
        try:
            client.close()
        except Exception:  # pragma: no cover
            pass


def list_table_metadata(db: Session) -> list[dict[str, Any]]:
    """配置表清单 + 已同步元数据合并（未同步的表也返回占位元数据）。"""
    rows = {
        row.table_id: row
        for row in db.execute(select(HrLedgerTable)).scalars().all()
    }
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for spec in DEFAULT_TABLE_SPECS:
        table_id = str(spec["tableId"])
        seen.add(table_id)
        row = rows.get(table_id)
        result.append(
            {
                "tableId": table_id,
                "name": spec["name"],
                "sortOrder": int(spec["sortOrder"]),
                "columns": list(row.columns or []) if row else [],
                "recordCount": int(row.record_count or 0) if row else 0,
                "lastSyncedAt": (
                    row.last_synced_at.isoformat()
                    if row and row.last_synced_at
                    else None
                ),
                "lastError": (row.last_error or "") if row else "",
            }
        )
    for table_id, row in rows.items():
        if table_id in seen:
            continue
        result.append(
            {
                "tableId": table_id,
                "name": row.name,
                "sortOrder": int(row.sort_order or 999),
                "columns": list(row.columns or []),
                "recordCount": int(row.record_count or 0),
                "lastSyncedAt": (
                    row.last_synced_at.isoformat() if row.last_synced_at else None
                ),
                "lastError": row.last_error or "",
            }
        )
    result.sort(key=lambda item: (item["sortOrder"], item["name"]))
    return result


__all__ = [
    "DEFAULT_TABLE_SPECS",
    "SENSITIVE_MASK_FIELDS",
    "build_reader_from_settings",
    "list_table_metadata",
    "mask_sensitive",
    "normalize_cell",
    "normalize_record",
    "sync_from_settings",
    "sync_hr_ledger",
]
