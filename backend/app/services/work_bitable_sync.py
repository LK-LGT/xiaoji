"""业务数据 → 新飞书多维表格同步（周报汇报 / 月度考勤核对 / 考勤异议）。

2026-12-26：HR 新建多维表格（``work_bitable_app_token``）并把应用加为可编辑协作者。
本模块把系统里的周报与月度考勤核对数据**单向**写入该多维表格，供 HR 在飞书里
直接查看、筛选、统计；以「唯一键」列做幂等 upsert（新增或整行更新，不删除）。
"""

from __future__ import annotations

import logging
import time
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..domain.attendance_period_models import (
    AttendanceMonthDispute,
    AttendanceMonthReconcile,
)
from ..domain.models import Department, Employee
from ..domain.weekly_report_models import (
    WeeklyReport,
    WeeklyReportItem,
    WeeklyReportMetricValue,
)
from ..core.observability import log_exception, safe_exception_text
from .feishu_table import FeishuTableReader

logger = logging.getLogger(__name__)

WEEKLY_TABLE = "周报汇报"
RECONCILE_TABLE = "月度考勤核对"
DISPUTE_TABLE = "考勤异议"

# 飞书多维表格字段类型
_F_TEXT = 1
_F_NUMBER = 2
_F_SINGLE_SELECT = 3

_REPORT_TYPE_LABELS = {"department": "主管周报", "employee": "员工周报"}
_FORM_TYPE_LABELS = {"text": "文字汇报", "sheet": "表格汇报"}
_REPORT_STATUS_LABELS = {"DRAFT": "草稿", "SUBMITTED": "已提交"}
_RECONCILE_STATUS_LABELS = {
    "pending": "待确认",
    "confirmed": "已确认",
    "disputed": "有异议",
    "reminded": "已催办",
    "locked": "已锁定",
}
_DISPUTE_REASON_LABELS = {
    "rest": "休息",
    "business_trip": "出差",
    "field_work": "外勤",
    "forgot_punch": "忘记打卡",
    "system_error": "系统异常",
    "other": "其他",
}
_DISPUTE_SOURCE_LABELS = {"card": "核对卡片", "chat": "小绩对话"}
_DISPUTE_STATUS_LABELS = {"pending": "待处理", "accepted": "已采纳", "rejected": "已驳回"}


def _text_field(name: str) -> dict[str, Any]:
    return {"field_name": name, "type": _F_TEXT}


def _number_field(name: str) -> dict[str, Any]:
    return {"field_name": name, "type": _F_NUMBER}


def _select_field(name: str, options: list[str]) -> dict[str, Any]:
    return {
        "field_name": name,
        "type": _F_SINGLE_SELECT,
        "property": {"options": [{"name": option} for option in options]},
    }


def _table_specs() -> list[dict[str, Any]]:
    return [
        {
            "name": WEEKLY_TABLE,
            "key": "唯一键",
            "fields": [
                _text_field("唯一键"),
                _text_field("周次"),
                _select_field("报告类型", ["主管周报", "员工周报"]),
                _text_field("部门"),
                _text_field("汇报人"),
                _select_field("汇报形式", ["文字汇报", "表格汇报"]),
                _select_field("状态", ["草稿", "已提交"]),
                _text_field("提交时间"),
                _text_field("周报内容"),
                _text_field("表格链接"),
                _text_field("更新时间"),
            ],
        },
        {
            "name": RECONCILE_TABLE,
            "key": "唯一键",
            "fields": [
                _text_field("唯一键"),
                _text_field("周期"),
                _text_field("员工"),
                _text_field("部门"),
                _select_field("核对状态", ["待确认", "已确认", "有异议", "已催办", "已锁定"]),
                _text_field("确认时间"),
                _number_field("异议数"),
                _text_field("催办时间"),
                _text_field("锁定时间"),
                _text_field("更新时间"),
            ],
        },
        {
            "name": DISPUTE_TABLE,
            "key": "唯一键",
            "fields": [
                _text_field("唯一键"),
                _text_field("周期"),
                _text_field("员工"),
                _text_field("部门"),
                _text_field("日期"),
                _select_field("异议类型", ["休息", "出差", "外勤", "忘记打卡", "系统异常", "其他"]),
                _text_field("说明"),
                _select_field("来源", ["核对卡片", "小绩对话"]),
                _select_field("状态", ["待处理", "已采纳", "已驳回"]),
                _text_field("处理人"),
                _text_field("处理时间"),
                _text_field("提交时间"),
            ],
        },
    ]


def _cell_text(value: Any) -> str:
    """把多维表格单元格（可能是富文本片段数组/对象）转成纯文本。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        return str(value.get("text") or value.get("name") or value.get("link") or "")
    if isinstance(value, list):
        return "".join(_cell_text(item) for item in value)
    return str(value)


def _fmt_dt(value: datetime | date | None) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    return value.strftime("%Y-%m-%d")


def ensure_work_bitable_tables(
    reader: FeishuTableReader, app_token: str
) -> dict[str, str]:
    """确保三张数据表及字段都存在，返回 {表名: table_id}。

    - 若表不存在：优先把空白默认表「数据表」（仅一个「文本」字段且无有效记录）
      改名复用为「周报汇报」；否则新建。
    - 若表已存在：补齐缺失字段（不删字段、不改已有字段）。
    """
    existing = {str(t.get("name") or ""): str(t.get("table_id") or "") for t in reader.list_bitable_tables(app_token)}
    ids: dict[str, str] = {}

    for spec in _table_specs():
        name = spec["name"]
        table_id = existing.get(name) or ""
        if not table_id and name == WEEKLY_TABLE and "数据表" in existing:
            table_id = _adopt_blank_default_table(reader, app_token, existing["数据表"])
            if table_id:
                existing[name] = table_id
        if not table_id:
            created = reader.create_bitable_table(app_token, name, spec["fields"])
            table_id = str(created.get("table_id") or "")
            if not table_id:
                raise RuntimeError(f"创建多维表格数据表失败：{name}")
            existing[name] = table_id
            logger.info("work_bitable table created name=%s table_id=%s", name, table_id)
            ids[name] = table_id
            continue

        existing_fields = {
            str(f.get("field_name") or "")
            for f in reader.list_bitable_fields(app_token, table_id)
        }
        for field in spec["fields"]:
            if field["field_name"] not in existing_fields:
                reader.create_bitable_field(app_token, table_id, field)
                logger.info(
                    "work_bitable field created table=%s field=%s",
                    name,
                    field["field_name"],
                )
        ids[name] = table_id
    return ids


def _adopt_blank_default_table(
    reader: FeishuTableReader, app_token: str, table_id: str
) -> str:
    """把新建多维表格自带的空白默认表改名为「周报汇报」并复用。"""
    try:
        fields = reader.list_bitable_fields(app_token, table_id)
        records = reader.read_bitable_records(app_token, table_id)
    except Exception:  # noqa: BLE001
        return ""
    # 只有在「只有一个默认文本字段」时才复用，避免误改用户已有数据的表
    if len(fields) != 1 or int(fields[0].get("type") or 0) != _F_TEXT:
        return ""
    non_empty_ids: list[str] = []
    for rec in records:
        vals = (rec.get("fields") or {}).values()
        if any(_cell_text(v).strip() for v in vals):
            return ""
        rid = str(rec.get("record_id") or "")
        if rid:
            non_empty_ids.append(rid)
    reader.rename_bitable_table(app_token, table_id, WEEKLY_TABLE)
    field = fields[0]
    field_id = str(field.get("field_id") or "")
    if field_id and field.get("field_name") != "唯一键":
        try:
            reader.update_bitable_field(
                app_token, table_id, field_id, {"field_name": "唯一键", "type": _F_TEXT}
            )
        except Exception as exc:  # noqa: BLE001 - 重命名失败不影响后续补字段
            log_exception(logger, "重命名多维表格默认字段失败", exc=exc)
    if non_empty_ids:
        try:
            reader.batch_delete_bitable_records(app_token, table_id, non_empty_ids)
        except Exception as exc:  # noqa: BLE001 - 空行删不掉不影响使用
            log_exception(logger, "清理多维表格默认空行失败", exc=exc)
    logger.info("work_bitable adopted default table as %s table_id=%s", WEEKLY_TABLE, table_id)
    return table_id


def _build_report_content(
    report: WeeklyReport,
    items: list[WeeklyReportItem],
    metrics: list[WeeklyReportMetricValue],
) -> str:
    lines: list[str] = []
    content = report.text_content or {}
    seen: set[str] = set()
    for field in report.template_snapshot or []:
        key = str(field.get("key") or "")
        if not key:
            continue
        seen.add(key)
        value = content.get(key)
        if isinstance(value, list):
            value = "、".join(str(v) for v in value if v not in (None, ""))
        text = "" if value is None else str(value).strip()
        if not text:
            continue
        title = str(field.get("title") or key)
        lines.append(f"【{title}】\n{text}")
    for key, value in content.items():
        if key in seen or value in (None, "", []):
            continue
        text = "、".join(str(v) for v in value) if isinstance(value, list) else str(value).strip()
        if text:
            lines.append(f"【{key}】\n{text}")
    if items:
        lines.append("【本周事项】")
        for index, item in enumerate(items, 1):
            parts = [f"事项：{item.title}" if item.title else ""]
            if item.owner:
                parts.append(f"负责人：{item.owner}")
            if item.planned_date:
                parts.append(f"计划时间：{item.planned_date}")
            if item.progress:
                parts.append(f"进度：{item.progress}")
            if item.completion:
                parts.append(f"完成度：{item.completion}")
            if item.deliverable:
                parts.append(f"交付物：{item.deliverable}")
            if item.next_plan:
                parts.append(f"下一步：{item.next_plan}")
            if item.risk:
                parts.append(f"风险：{item.risk}")
            if item.extra:
                for k, v in item.extra.items():
                    if v not in (None, ""):
                        parts.append(f"{k}：{v}")
            lines.append(f"{index}. " + "｜".join(p for p in parts if p))
    if metrics:
        lines.append("【关键指标】")
        for metric in metrics:
            unit = metric.unit or ""
            seg = [f"{metric.metric_name}：实际 {metric.actual or '-'}{unit}"]
            if metric.target:
                seg.append(f"目标 {metric.target}{unit}")
            if metric.mom:
                seg.append(f"环比 {metric.mom}")
            if metric.note:
                seg.append(f"备注 {metric.note}")
            lines.append("｜".join(seg))
    return "\n".join(lines)


def build_weekly_rows(db: Session) -> list[dict[str, Any]]:
    reports = (
        db.execute(
            select(WeeklyReport).order_by(
                WeeklyReport.week_key.desc(), WeeklyReport.created_at.desc()
            )
        )
        .scalars()
        .all()
    )
    if not reports:
        return []
    report_ids = [r.id for r in reports]
    items_by_report: dict[str, list[WeeklyReportItem]] = {}
    for item in (
        db.execute(
            select(WeeklyReportItem)
            .where(WeeklyReportItem.report_id.in_(report_ids))
            .order_by(WeeklyReportItem.report_id.asc(), WeeklyReportItem.sort_order.asc(), WeeklyReportItem.seq.asc())
        )
        .scalars()
        .all()
    ):
        items_by_report.setdefault(item.report_id, []).append(item)
    metrics_by_report: dict[str, list[WeeklyReportMetricValue]] = {}
    for metric in (
        db.execute(
            select(WeeklyReportMetricValue)
            .where(WeeklyReportMetricValue.report_id.in_(report_ids))
            .order_by(WeeklyReportMetricValue.report_id.asc(), WeeklyReportMetricValue.sort_order.asc())
        )
        .scalars()
        .all()
    ):
        metrics_by_report.setdefault(metric.report_id, []).append(metric)

    dept_names = {
        d.id: d.name for d in db.execute(select(Department)).scalars().all()
    }
    emp_names = {
        e.id: e.name for e in db.execute(select(Employee)).scalars().all()
    }
    rows: list[dict[str, Any]] = []
    for report in reports:
        row = {
            "唯一键": f"{report.report_type}:{report.week_key}:{report.department_id}:{report.reporter_id}",
            "周次": report.week_key or "",
            "报告类型": _REPORT_TYPE_LABELS.get(report.report_type, report.report_type or ""),
            "部门": dept_names.get(report.department_id, ""),
            "汇报人": emp_names.get(report.reporter_id, ""),
            "汇报形式": _FORM_TYPE_LABELS.get(report.form_type, report.form_type or ""),
            "状态": _REPORT_STATUS_LABELS.get(report.status, report.status or ""),
            "提交时间": _fmt_dt(report.submitted_at),
            "周报内容": _build_report_content(
                report,
                items_by_report.get(report.id, []),
                metrics_by_report.get(report.id, []),
            ),
            "表格链接": report.sheet_url or "",
            "更新时间": _fmt_dt(report.updated_at),
        }
        rows.append(row)
    return rows


def build_reconcile_rows(db: Session) -> list[dict[str, Any]]:
    reconciles = (
        db.execute(
            select(AttendanceMonthReconcile).order_by(
                AttendanceMonthReconcile.period_key.desc(),
                AttendanceMonthReconcile.employee_id.asc(),
            )
        )
        .scalars()
        .all()
    )
    if not reconciles:
        return []
    emp_map = {e.id: e for e in db.execute(select(Employee)).scalars().all()}
    dept_names = {d.id: d.name for d in db.execute(select(Department)).scalars().all()}
    rows: list[dict[str, Any]] = []
    for rec in reconciles:
        emp = emp_map.get(rec.employee_id)
        rows.append(
            {
                "唯一键": f"{rec.period_key}:{rec.employee_id}",
                "周期": rec.period_key or "",
                "员工": emp.name if emp else rec.employee_id,
                "部门": dept_names.get(emp.department_id, "") if emp and emp.department_id else "",
                "核对状态": _RECONCILE_STATUS_LABELS.get(rec.status, rec.status or ""),
                "确认时间": _fmt_dt(rec.confirmed_at),
                "异议数": int(rec.dispute_count or 0),
                "催办时间": _fmt_dt(rec.remind_sent_at),
                "锁定时间": _fmt_dt(rec.locked_at),
                "更新时间": _fmt_dt(rec.updated_at),
            }
        )
    return rows


def build_dispute_rows(db: Session) -> list[dict[str, Any]]:
    disputes = (
        db.execute(
            select(AttendanceMonthDispute).order_by(
                AttendanceMonthDispute.period_key.desc(),
                AttendanceMonthDispute.work_date.desc(),
                AttendanceMonthDispute.id.desc(),
            )
        )
        .scalars()
        .all()
    )
    if not disputes:
        return []
    emp_map = {e.id: e for e in db.execute(select(Employee)).scalars().all()}
    dept_names = {d.id: d.name for d in db.execute(select(Department)).scalars().all()}
    rows: list[dict[str, Any]] = []
    for d in disputes:
        emp = emp_map.get(d.employee_id)
        handler = emp_map.get(d.handled_by) if d.handled_by else None
        rows.append(
            {
                "唯一键": f"{d.period_key}:{d.employee_id}:{_fmt_dt(d.work_date)}:{d.id}",
                "周期": d.period_key or "",
                "员工": emp.name if emp else d.employee_id,
                "部门": dept_names.get(emp.department_id, "") if emp and emp.department_id else "",
                "日期": _fmt_dt(d.work_date),
                "异议类型": _DISPUTE_REASON_LABELS.get(d.reason, d.reason or ""),
                "说明": d.note or "",
                "来源": _DISPUTE_SOURCE_LABELS.get(d.source, d.source or ""),
                "状态": _DISPUTE_STATUS_LABELS.get(d.status, d.status or ""),
                "处理人": (handler.name if handler else (d.handled_by or "")),
                "处理时间": _fmt_dt(d.handled_at),
                "提交时间": _fmt_dt(d.created_at),
            }
        )
    return rows


def _upsert_rows(
    reader: FeishuTableReader,
    app_token: str,
    table_id: str,
    rows: list[dict[str, Any]],
) -> dict[str, int]:
    existing = reader.read_bitable_records(app_token, table_id)
    existing_map: dict[str, str] = {}
    for rec in existing:
        key = _cell_text((rec.get("fields") or {}).get("唯一键")).strip()
        record_id = str(rec.get("record_id") or "")
        if key and record_id and key not in existing_map:
            existing_map[key] = record_id
    creates: list[dict[str, Any]] = []
    updates: list[dict[str, Any]] = []
    for row in rows:
        key = str(row.get("唯一键") or "").strip()
        record_id = existing_map.get(key)
        if record_id:
            updates.append({"record_id": record_id, "fields": row})
        else:
            creates.append(row)
    if creates:
        reader.batch_create_bitable_records(app_token, table_id, creates)
    if updates:
        reader.batch_update_bitable_records(app_token, table_id, updates)
    return {"created": len(creates), "updated": len(updates), "total": len(rows)}


def sync_work_bitable(
    db: Session,
    *,
    reader: FeishuTableReader,
    app_token: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """把周报 / 月度考勤核对 / 考勤异议同步到新多维表格（幂等 upsert）。"""
    started = time.perf_counter()
    token = (app_token or "").strip()
    if not token:
        return {"status": "error", "error": "work_bitable_app_token_not_configured"}
    table_ids = ensure_work_bitable_tables(reader, token)
    datasets = {
        WEEKLY_TABLE: build_weekly_rows(db),
        RECONCILE_TABLE: build_reconcile_rows(db),
        DISPUTE_TABLE: build_dispute_rows(db),
    }
    tables_result: dict[str, dict[str, int]] = {}
    for name, rows in datasets.items():
        tables_result[name] = _upsert_rows(reader, token, table_ids[name], rows)
    duration_ms = int((time.perf_counter() - started) * 1000)
    created = sum(v["created"] for v in tables_result.values())
    updated = sum(v["updated"] for v in tables_result.values())
    total = sum(v["total"] for v in tables_result.values())
    logger.info(
        "work_bitable_sync finished app=%s tables=%s total=%s created=%s updated=%s duration_ms=%s",
        token,
        ",".join(f"{k}:{v['total']}" for k, v in tables_result.items()),
        total,
        created,
        updated,
        duration_ms,
    )
    return {
        "status": "ok",
        "appToken": token,
        "tableIds": table_ids,
        "tables": tables_result,
        "total": total,
        "created": created,
        "updated": updated,
        "durationMs": duration_ms,
    }


def sync_work_bitable_safe(
    db: Session, *, reader: FeishuTableReader, app_token: str, now: datetime | None = None
) -> dict[str, Any]:
    """不抛异常的包装：失败只记日志并返回错误摘要。"""
    try:
        return sync_work_bitable(db, reader=reader, app_token=app_token, now=now)
    except Exception as exc:  # noqa: BLE001
        log_exception(logger, "业务数据同步多维表格失败", exc=exc)
        return {"status": "error", "error": safe_exception_text(exc)[:500]}
