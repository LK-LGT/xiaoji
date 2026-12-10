"""周报校验与落库 —— **网页端与飞书端共用**（2026-12-09）。

⚠️ **为什么抽出来**
------------------
周报现在有两个入口：

- 网页端 ``PUT /v1/weekly-reports/my``（``routes/weekly_report.py``）；
- 飞书端（文字汇报表单卡 / 表格汇报在线表格，``services/feishu_weekly_report``）。

两条入口**必须用同一套口径**：同样是「表格版至少一个指标 + 一行事项」、
同样做指标口径快照、同样一个部门一周一人一条。
各写一份迟早分叉（历史上「网页拦住了、飞书放过去了」是最难查的错），
所以校验与落库只留这一处。

⚠️ **两种形态是二选一，不是合并**
-------------------------------
主管用哪种形式汇报，由他自己决定：

- ``text``：文字汇报（字段来自后台配置的文字字段）；
- ``sheet``：表格汇报（一行一件事 + 本周关键数据）。

切换形态时，另一种形态已经填的内容**原样保留**（同一行记录里的
``text_content`` / 指标值 / 事项各自独立），切回去还在。
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..domain.weekly_report_models import (
    REPORT_TYPE_DEPARTMENT,
    WeeklyReport,
    WeeklyReportItem,
    WeeklyReportMetricValue,
)
from .weekly_report_config import (
    FIELD_METRIC_TABLE,
    FIELD_MULTISELECT,
    FIELD_NUMBER,
    FIELD_SELECT,
)

logger = logging.getLogger(__name__)

FORM_TEXT = "text"
FORM_SHEET = "sheet"
STATUS_DRAFT = "DRAFT"
STATUS_SUBMITTED = "SUBMITTED"


class WeeklyReportValidationError(ValueError):
    """校验失败 —— ``str(exc)`` 就是**直接给用户看**的中文文案。

    ⚠️ 网页端把它转成 ``HTTPException(400, detail=str(exc))``，
    飞书端把它转成错误卡片 —— 所以文案必须能独立读懂，
    不能写「参数错误」这类要去看日志才知道发生了什么的话。
    """


# ─────────────────────────────────────────────────────────────────────────
# 查询 / 判空
# ─────────────────────────────────────────────────────────────────────────


def find_report(
    db: Session,
    department_id: str,
    week_key: str,
    reporter_id: str,
    report_type: str = REPORT_TYPE_DEPARTMENT,
) -> WeeklyReport | None:
    """同一 ``report_type`` + 部门 + 周 + 人只有一条周报。

    ⚠️ 主管周报（``department``）与员工周报（``employee``）共用一张表，
    查的时候**必须带类型**，否则同一个人同周的另一类报告会被误取。
    """
    return db.scalars(
        select(WeeklyReport).where(
            WeeklyReport.report_type == report_type,
            WeeklyReport.department_id == department_id,
            WeeklyReport.week_key == week_key,
            WeeklyReport.reporter_id == reporter_id,
        )
    ).first()


def is_empty_value(value: Any) -> bool:
    """多选传数组、其余传字符串 —— 空数组也算空。"""
    if isinstance(value, (list, tuple)):
        return not any(str(item).strip() for item in value)
    return not str(value or "").strip()


def load_metric_values(db: Session, report_id: str) -> list[dict[str, Any]]:
    """读回已存的指标值（保存另一种形态时**原样带过去**，不丢数据）。"""
    rows = db.scalars(
        select(WeeklyReportMetricValue)
        .where(WeeklyReportMetricValue.report_id == report_id)
        .order_by(WeeklyReportMetricValue.sort_order)
    ).all()
    return [
        {
            "metric_key": row.metric_key,
            "actual": row.actual,
            "mom": row.mom,
            "note": row.note,
        }
        for row in rows
    ]


def load_items(db: Session, report_id: str) -> list[dict[str, Any]]:
    """读回已存的事项行（同上）。"""
    rows = db.scalars(
        select(WeeklyReportItem)
        .where(WeeklyReportItem.report_id == report_id)
        .order_by(WeeklyReportItem.sort_order)
    ).all()
    return [
        {
            "title": row.title,
            "owner": row.owner,
            "planned_date": row.planned_date,
            "progress": row.progress,
            "completion": row.completion,
            "deliverable": row.deliverable,
            "next_plan": row.next_plan,
            "risk": row.risk,
            "extra": dict(row.extra or {}),
        }
        for row in rows
    ]


# ─────────────────────────────────────────────────────────────────────────
# 校验
# ─────────────────────────────────────────────────────────────────────────


def validate_fields(
    text_content: dict[str, Any],
    fields: Iterable[dict[str, Any]],
) -> None:
    """文字版字段级校验：必填 + 按类型（数字 / 单选 / 多选）。

    ``fields`` 是**已发布模板**里的字段定义（通用字段 ⊕ 部门字段），
    不是数据库草稿 —— 主管看到的和校验的是同一版。
    """
    for field in fields:
        key = field.get("key") or ""
        field_type = field.get("type") or "text"
        # 指标表格字段的内容落在 metrics 里，这里跳过（按形态单独校验）
        if field_type == FIELD_METRIC_TABLE:
            continue
        value = text_content.get(key)
        if is_empty_value(value):
            if field.get("required"):
                raise WeeklyReportValidationError(
                    f"文字版「{field.get('title')}」不能为空"
                )
            continue
        options = list(field.get("options") or [])
        title = field.get("title")
        if field_type == FIELD_NUMBER:
            text = str(value).replace("%", "").replace(",", "").strip()
            try:
                float(text)
            except ValueError as exc:
                raise WeeklyReportValidationError(
                    f"文字版「{title}」请填数字"
                ) from exc
        elif field_type == FIELD_SELECT:
            if isinstance(value, (list, tuple)) or str(value).strip() not in options:
                raise WeeklyReportValidationError(
                    f"文字版「{title}」请从选项里选一个"
                )
        elif field_type == FIELD_MULTISELECT:
            chosen = value if isinstance(value, (list, tuple)) else [value]
            invalid = [item for item in chosen if str(item) not in options]
            if invalid:
                raise WeeklyReportValidationError(
                    f"文字版「{title}」有不在选项里的值"
                )


def validate_text_submission(
    text_content: dict[str, Any],
    metrics: Iterable[dict[str, Any]],
    fields: Iterable[dict[str, Any]],
) -> None:
    """文字版**提交**：先按字段校验，再要求至少写了点东西。"""
    fields = list(fields)
    validate_fields(text_content, fields)
    wrote_text = any(not is_empty_value(value) for value in text_content.values())
    # 「指标表格」字段的内容落在 metrics 里，填了也算写了内容
    wrote_metric = any(str(item.get("actual") or "").strip() for item in metrics)
    if not wrote_text and not wrote_metric:
        raise WeeklyReportValidationError("文字版至少要写一段内容")


def validate_sheet_submission(
    metrics: Iterable[dict[str, Any]],
    items: Iterable[dict[str, Any]],
) -> None:
    """表格版**提交**：至少一个指标实际值 + 一行完整事项。"""
    filled_metrics = [m for m in metrics if str(m.get("actual") or "").strip()]
    if not filled_metrics:
        raise WeeklyReportValidationError(
            "表格版至少要填一个指标的本周实际值"
        )
    complete_items = [
        i
        for i in items
        if str(i.get("title") or "").strip() and str(i.get("progress") or "").strip()
    ]
    if not complete_items:
        raise WeeklyReportValidationError(
            "表格版至少要有一行事项（工作事项 + 本周进展）"
        )


# ─────────────────────────────────────────────────────────────────────────
# 落库
# ─────────────────────────────────────────────────────────────────────────


def normalize_completion(raw: Any) -> str:
    """完成度统一成「0-100 的纯数字字符串」（``80%`` → ``80``）。

    ⚠️ **两条入口共用**：网页端有 Pydantic 校验器，飞书端没有 ——
    飞书表格里主管很自然会写 ``90%``，不归一化就会存成 ``"90%"``，
    历史趋势按数字聚合时直接算错。
    """
    text = str(raw or "").strip().rstrip("%").strip()
    if not text:
        return ""
    try:
        number = float(text)
    except ValueError as exc:
        raise WeeklyReportValidationError("完成度必须是 0-100 的数字") from exc
    if number < 0 or number > 100:
        raise WeeklyReportValidationError("完成度必须是 0-100 的数字")
    return text


def _metric_key_of(metric: dict[str, Any]) -> str:
    """兼容网页端（``metric_key``）与飞书端（``metricKey``）的键名。"""
    return str(metric.get("metric_key") or metric.get("metricKey") or "").strip()


def _item_field(item: dict[str, Any], *names: str) -> str:
    for name in names:
        value = item.get(name)
        if value is not None:
            return str(value).strip()
    return ""


def save_report(
    db: Session,
    *,
    department_id: str,
    reporter_id: str,
    week_key: str,
    form_type: str,
    text_content: dict[str, Any] | None = None,
    metrics: Iterable[dict[str, Any]] = (),
    items: Iterable[dict[str, Any]] = (),
    submit: bool,
    config: dict[str, Any],
    commit: bool = True,
    report_type: str = REPORT_TYPE_DEPARTMENT,
) -> WeeklyReport:
    """保存草稿或提交（同一 ``report_type`` + 部门 + 周 + 人覆盖写）。

    Args:
        config: ``serialize_effective_config`` 的结果（已发布快照），
            用来**快照指标口径**与模板字段。
        submit: ``False`` 存草稿，``True`` 提交。
        report_type: ``department``（主管周报，默认）或 ``employee``（员工周报）。

    ⚠️ **指标值 / 事项整体 delete + insert** —— 页面上删掉的行必须真删掉；
    ⚠️ **口径快照取已发布配置**，管理员之后再改指标不影响这一期。
    """
    report = find_report(
        db, department_id, week_key, reporter_id, report_type=report_type
    )
    if report is None:
        report = WeeklyReport(
            report_type=report_type,
            department_id=department_id,
            reporter_id=reporter_id,
            week_key=week_key,
        )
        db.add(report)
        db.flush()

    report.form_type = form_type
    report.text_content = dict(text_content or {})
    # 存一份「这次用的模板」——之后管理员改模板/删字段，本期标签不变
    report.template_snapshot = config.get("fields") or []
    if submit:
        report.status = STATUS_SUBMITTED
        report.submitted_at = datetime.now()
    else:
        report.status = STATUS_DRAFT
    db.flush()

    configured = {m["metricKey"]: m for m in (config.get("metrics") or [])}
    db.query(WeeklyReportMetricValue).filter(
        WeeklyReportMetricValue.report_id == report.id
    ).delete(synchronize_session=False)
    order = 0
    for metric in metrics:
        key = _metric_key_of(metric)
        if not key:
            continue
        # 指标可能已被管理员下线 —— 历史值带快照，仍允许保存已填内容
        config_row = configured.get(key)
        db.add(
            WeeklyReportMetricValue(
                report_id=report.id,
                metric_key=key,
                metric_name=config_row["name"] if config_row else key,
                target=config_row["target"] if config_row else "",
                unit=config_row["unit"] if config_row else "",
                actual=str(metric.get("actual") or "").strip(),
                mom=str(metric.get("mom") or "").strip(),
                note=str(metric.get("note") or "").strip(),
                sort_order=order,
            )
        )
        order += 1

    db.query(WeeklyReportItem).filter(WeeklyReportItem.report_id == report.id).delete(
        synchronize_session=False
    )
    index = 0
    for item in items:
        title = _item_field(item, "title")
        progress = _item_field(item, "progress")
        next_plan = _item_field(item, "next_plan", "nextPlan")
        risk = _item_field(item, "risk")
        if not (title or progress or next_plan or risk):
            continue
        index += 1
        extra = item.get("extra") or {}
        db.add(
            WeeklyReportItem(
                report_id=report.id,
                seq=index,
                title=title,
                owner=_item_field(item, "owner"),
                planned_date=_item_field(item, "planned_date", "plannedDate"),
                progress=progress,
                completion=normalize_completion(_item_field(item, "completion")),
                deliverable=_item_field(item, "deliverable"),
                next_plan=next_plan,
                risk=risk,
                extra={k: v for k, v in extra.items() if k and v},
                sort_order=index,
            )
        )

    if commit:
        db.commit()
    else:
        db.flush()
    logger.info(
        "周报已保存 report_id=%s report_type=%s department_id=%s week=%s "
        "form=%s status=%s",
        report.id,
        report_type,
        department_id,
        week_key,
        form_type,
        report.status,
    )
    return report
