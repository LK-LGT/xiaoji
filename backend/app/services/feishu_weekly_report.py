"""飞书端周报 —— **主管 / 员工在飞书上汇报的两种形式**（2026-12-09，员工 2026-12-10）。

⚠️⚠️ **两种形式是「二选一」，不是「合并成一种」**
--------------------------------------------------
用户口径（2026-12-09 多次强调）：

    主管可以用 Excel 表格填，也可以写文字，**看他自己喜欢哪种**。

⇒ 所以这里**两条独立通道**：

======================  ====================================================
文字汇报                 小绩推一张动态表单卡 → 直接在小绩里填 → 提交存档
表格汇报                 系统按模板生成**飞书在线表格** → 在表格里填
                         → 点「我填完了」→ 系统按 spreadsheet_token 读表存档
======================  ====================================================

主管用 ``report_type=department``，员工用 ``report_type=employee``；
员工流程复用同一套卡片与解析，但**模板、归属部门、存储记录都按员工隔离**，
且只有 ``weekly_report_eligibility.is_employee_reporter`` 认可的普通员工能走。

两条通道写进**同一条** ``weekly_report`` 记录（同部门 + 同周 + 同人唯一），
``form_type`` 记最后提交的形态；另一种形态填过的内容**原样保留**，
反悔换一种形式重新交，数据不会互相覆盖。

⚠️ **模板字段全部来自后台配置**
------------------------------
文字汇报的字段 = ``serialize_effective_config()["fields"]``（通用 ⊕ 部门，
只读最新**发布**版本）；表格汇报的列 = 固定骨架 + 部门额外列，
指标行 = 已发布指标。这里**不写死任何部门名/指标名**。

⚠️ **表格是「一行一件事」**
------------------------
不是一人一行：一行 = 一件工作事项；「本周关键数据」单独一块，一行一个指标
（``指标/周目标/单位/本周实际/环比/说明``）。解析按表头文字定位，
主管插行、挪行都不影响。
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..domain.models import Department, Employee
from ..domain.weekly_report_models import (
    REPORT_TYPE_DEPARTMENT,
    REPORT_TYPE_EMPLOYEE,
    WeeklyReport,
)
from . import feishu_card
from . import weekly_report_store as store
from .feishu_sheets import LINK_SHARE_TENANT_EDITABLE, FeishuSheetsClient
from .weekly_report_config import (
    FIELD_METRIC_TABLE,
    FIELD_MULTISELECT,
    default_text_sections,
    serialize_effective_config,
    week_key_for,
)
from .weekly_report_eligibility import is_employee_reporter as _is_eligible_employee

logger = logging.getLogger(__name__)

__all__ = [
    "BLANK_ITEM_ROWS",
    "ITEM_HEADERS",
    "METRIC_BLOCK_TITLE",
    "METRIC_HEADERS",
    "READ_RANGE_ROWS",
    "REPORT_TYPE_DEPARTMENT",
    "REPORT_TYPE_EMPLOYEE",
    "TABLE_FORM_ROWS",
    "WeeklyReportFeishuError",
    "build_sheet_rows",
    "create_employee_sheet_report",
    "create_sheet_report",
    "current_week_key",
    "employee_config",
    "employee_department",
    "is_employee_reporter",
    "leader_department",
    "leader_departments",
    "load_config",
    "parse_sheet_values",
    "parse_text_form",
    "require_leader_department",
    "submit_employee_sheet_report",
    "submit_employee_table_form",
    "submit_employee_text_report",
    "submit_sheet_report",
    "submit_table_form",
    "submit_text_report",
    "table_form_payload",
    "text_fields",
]

#: 表格版事项区的固定骨架（行 = 一件事）
ITEM_HEADERS: tuple[str, ...] = (
    "工作事项",
    "负责人",
    "计划完成日",
    "本周进展/结果",
    "完成度",
    "交付物/证据",
    "下周计划",
    "风险/需协调",
)

#: 表格版「本周关键数据」区
METRIC_BLOCK_TITLE = "本周关键数据"
METRIC_HEADERS: tuple[str, ...] = ("指标", "周目标", "单位", "本周实际", "环比", "说明")

#: 预铺的空事项行数 —— 少了要自己插行，多了留白不碍事
BLANK_ITEM_ROWS = 10

#: 读表范围（行数给足；空行解析时自动跳过）
READ_RANGE_ROWS = 300


class WeeklyReportFeishuError(Exception):
    """飞书端周报的业务错误 —— ``str(exc)`` 直接进错误卡片给填报人看。"""


# ─────────────────────────────────────────────────────────────────────────
# 取部门 / 取模板
# ─────────────────────────────────────────────────────────────────────────


def leader_departments(db: Session, employee: Employee) -> list[Department]:
    """当前员工负责的**全部**部门（``Department.leader_id``），按名称稳定排序。

    ⚠️ 真实数据里一个人常常是好几个部门的负责人（客服部 / 售后小组 /
    客服小组同一个人），所以这里返回列表，**绝不 ``.first()`` 悄悄挑一个**。
    """
    if not employee.id:
        return []
    return list(
        db.scalars(
            select(Department)
            .where(
                Department.leader_id == employee.id,
                Department.active.is_(True),
            )
            .order_by(Department.name)
        )
    )


def leader_department(
    db: Session,
    employee: Employee,
    department_id: str | None = None,
) -> Department | None:
    """员工负责的部门：指定了 ``department_id`` 就按它取，否则只在**唯一**时返回。

    多部门时不猜 —— 返回 ``None``，由调用方引导主管先选部门。
    """
    departments = leader_departments(db, employee)
    if department_id:
        for department in departments:
            if department.id == department_id:
                return department
        return None
    return departments[0] if len(departments) == 1 else None


def require_leader_department(
    db: Session,
    employee: Employee,
    department_id: str | None = None,
) -> Department:
    departments = leader_departments(db, employee)
    if not departments:
        raise WeeklyReportFeishuError(
            "飞书周报只给**部门主管**用：系统里你不是任何部门的负责人。\n\n"
            "如果应该有，请让 HR 在后台把你的部门负责人设成你；"
            "也可以直接在网页端「周报汇报」里填。"
        )
    if len(departments) > 1:
        if not department_id:
            names = " / ".join(item.name for item in departments)
            raise WeeklyReportFeishuError(
                f"你同时负责几个部门（{names}）。\n\n"
                "请在小绩里重新发「周报」，先选这次要交哪个部门的。"
            )
        department = leader_department(db, employee, department_id)
        if department is None:
            raise WeeklyReportFeishuError(
                "这个部门不在你负责的范围里。\n\n"
                "请在小绩里重新发「周报」，按提示选部门。"
            )
        return department
    return departments[0]


def load_config(db: Session, department: Department) -> dict[str, Any]:
    """已发布模板（只读发布快照，只留启用中的指标）。"""
    config = serialize_effective_config(db, department)
    if not config.get("published"):
        raise WeeklyReportFeishuError(
            f"「{department.name}」的周报模板还没发布。\n\n"
            "请先让 HR 或管理员在后台「周报维度设置」里点**发布生效**，之后再填。"
        )
    config["metrics"] = [m for m in config.get("metrics") or [] if m.get("active")]
    return config


def text_fields(config: dict[str, Any]) -> list[dict[str, Any]]:
    """文字汇报能填的字段 —— 「指标表格」类字段属于表格汇报，不在表单里。"""
    return [
        field
        for field in config.get("fields") or []
        if (field.get("type") or "text") != FIELD_METRIC_TABLE
    ]


# ─────────────────────────────────────────────────────────────────────────
# 员工周报（2026-12-10）—— 只有「有资格普通员工」能走
# ─────────────────────────────────────────────────────────────────────────


def is_employee_reporter(db: Session, employee: Employee | None) -> bool:
    """当前员工能否走**员工**周报流程（资格判定委托给唯一口径服务）。"""
    return _is_eligible_employee(db, employee)


def _require_employee_reporter(db: Session, employee: Employee) -> None:
    """提交入口的纵深防御：资格变更后旧卡片回调也不能写员工周报。"""
    if not is_employee_reporter(db, employee):
        raise WeeklyReportFeishuError(
            "飞书员工周报只给**普通员工**填：你是部门负责人 / HR / 管理员，"
            "请在主管端填报部门周报。"
        )


def employee_department(db: Session, employee: Employee) -> Department:
    """员工周报归属部门 —— 就是员工自己的部门，**不接受卡片传入的值**。"""
    if not is_employee_reporter(db, employee):
        raise WeeklyReportFeishuError(
            "飞书员工周报只给**普通员工**填：你是部门负责人 / HR / 管理员，"
            "请在主管端填报部门周报。"
        )
    department = employee.department
    if department is None and employee.department_id:
        department = db.get(Department, employee.department_id)
    if department is None:
        raise WeeklyReportFeishuError(
            "你的账号还没有归属部门，无法填报员工周报。\n\n"
            "请联系 HR 在后台补齐部门后再试。"
        )
    return department


def _employee_context(
    db: Session,
    employee: Employee,
) -> tuple[Department, dict[str, Any]]:
    """（员工部门，已发布的员工模板）—— 提交类入口共用。"""
    department = employee_department(db, employee)
    config = serialize_effective_config(
        db, department, report_type=REPORT_TYPE_EMPLOYEE
    )
    if not config.get("published"):
        raise WeeklyReportFeishuError(
            f"「{department.name}」的员工周报模板还没发布。\n\n"
            "请先让 HR 或部门主管在后台**员工周报设置**里点「发布生效」，之后再填。"
        )
    config["metrics"] = [m for m in config.get("metrics") or [] if m.get("active")]
    return department, config


def employee_config(db: Session, employee: Employee) -> dict[str, Any]:
    """员工端取模板：已发布用发布快照；未发布回退内置四段（不挡填草稿）。

    ⚠️ 回退**只影响表单长相**，提交仍然要求模板已发布 ——
    否则员工辛苦填完才被拒，体验更差。
    """
    department = employee_department(db, employee)
    config = serialize_effective_config(
        db, department, report_type=REPORT_TYPE_EMPLOYEE
    )
    config["metrics"] = [m for m in config.get("metrics") or [] if m.get("active")]
    if not config.get("published"):
        fields = default_text_sections()
        config.update(
            {
                "fields": fields,
                "textSections": fields,
                "metrics": [],
                "extraColumns": [],
                "enabled": True,
            }
        )
    return config


def submit_employee_text_report(
    db: Session,
    *,
    employee: Employee,
    week_key: str,
    form_value: dict[str, Any],
) -> WeeklyReport:
    """员工文字周报提交 → 存档（report_type=employee，与主管周报隔离）。"""
    _require_employee_reporter(db, employee)
    department, config = _employee_context(db, employee)
    fields = text_fields(config)
    content = parse_text_form(fields, form_value)
    existing = store.find_report(
        db,
        department.id,
        week_key,
        employee.id,
        report_type=REPORT_TYPE_EMPLOYEE,
    )
    metrics = store.load_metric_values(db, existing.id) if existing else []
    items = store.load_items(db, existing.id) if existing else []
    try:
        store.validate_text_submission(content, metrics, fields)
    except store.WeeklyReportValidationError as exc:
        raise WeeklyReportFeishuError(str(exc)) from exc
    return store.save_report(
        db,
        department_id=department.id,
        reporter_id=employee.id,
        week_key=week_key,
        form_type=store.FORM_TEXT,
        text_content=content,
        metrics=metrics,
        items=items,
        submit=True,
        config=config,
        report_type=REPORT_TYPE_EMPLOYEE,
    )


def create_employee_sheet_report(
    db: Session,
    *,
    employee: Employee,
    week_key: str,
    sheets: FeishuSheetsClient,
) -> dict[str, Any]:
    """生成（或复用）员工这一期的飞书在线表格。"""
    department, config = _employee_context(db, employee)
    report = store.find_report(
        db,
        department.id,
        week_key,
        employee.id,
        report_type=REPORT_TYPE_EMPLOYEE,
    )
    if report is not None and report.sheet_token:
        return {
            "spreadsheet_token": report.sheet_token,
            "url": report.sheet_url or "",
            "reused": True,
        }

    created = sheets.create_spreadsheet(
        f"{employee.name}-员工周报-{week_key}"
    )
    spreadsheet_token = str(created.get("spreadsheet_token") or "")
    url = str(created.get("url") or "")
    if not spreadsheet_token:
        logger.warning(
            "飞书员工周报生成表格失败 week=%s error=missing_spreadsheet_token",
            week_key,
        )
        raise WeeklyReportFeishuError("生成飞书表格失败，请稍后重试或改用文字汇报。")

    sheet_id = _first_sheet_id(sheets, spreadsheet_token)
    rows = build_sheet_rows(
        config,
        department_name=department.name,
        reporter_name=employee.name,
        week_key=week_key,
    )
    width = max(len(row) for row in rows)
    sheets.write_values(
        spreadsheet_token,
        f"{sheet_id}!A1:{_col_letter(width)}{len(rows)}",
        rows,
    )
    sheets.set_link_share(spreadsheet_token, LINK_SHARE_TENANT_EDITABLE)

    if report is None:
        report = WeeklyReport(
            report_type=REPORT_TYPE_EMPLOYEE,
            department_id=department.id,
            reporter_id=employee.id,
            week_key=week_key,
            form_type=store.FORM_SHEET,
            status=store.STATUS_DRAFT,
        )
        db.add(report)
    report.sheet_token = spreadsheet_token
    report.sheet_url = url
    report.template_snapshot = config.get("fields") or []
    db.commit()
    logger.info(
        "飞书员工周报表格已生成 report_id=%s employee_id=%s week=%s",
        report.id,
        employee.id,
        week_key,
    )
    return {"spreadsheet_token": spreadsheet_token, "url": url, "reused": False}


def submit_employee_sheet_report(
    db: Session,
    *,
    employee: Employee,
    week_key: str,
    form_value: dict[str, Any],
    sheets: FeishuSheetsClient | None = None,
) -> WeeklyReport:
    """员工「我填完了」→ 读表 → 校验 → 存档。

    ⚠️ ``form_value`` 与其它动作保持同一份回调结构（本入口不读它）；
    表格内容一律按 ``report.sheet_token`` 从飞书读回，**不接受卡片传值**。
    """
    if sheets is None:
        raise WeeklyReportFeishuError(
            "缺少飞书表格客户端，无法读取表格。请重新点「表格汇报」再试。"
        )
    _require_employee_reporter(db, employee)
    department, config = _employee_context(db, employee)
    report = store.find_report(
        db,
        department.id,
        week_key,
        employee.id,
        report_type=REPORT_TYPE_EMPLOYEE,
    )
    if report is None or not report.sheet_token:
        raise WeeklyReportFeishuError(
            "还没生成这一期的表格。\n\n请先点「表格汇报」拿到链接，填完再点「我填完了」。"
        )

    sheet_id = _first_sheet_id(sheets, report.sheet_token)
    try:
        values = sheets.read_values(
            report.sheet_token, f"{sheet_id}!A1:AZ{READ_RANGE_ROWS}"
        )
    except Exception as exc:  # noqa: BLE001 - 飞书错误码五花八门，统一转用户话术
        logger.warning(
            "飞书员工周报读表失败 week=%s error=%s",
            week_key,
            type(exc).__name__,
        )
        raise WeeklyReportFeishuError(
            "打不开这张表格（可能已被删除或没有权限）。\n\n"
            "请重新点「表格汇报」生成一张新的，填完再点「我填完了」。"
        ) from exc

    metrics, items = parse_sheet_values(values, config)
    try:
        store.validate_sheet_submission(metrics, items)
    except store.WeeklyReportValidationError as exc:
        raise WeeklyReportFeishuError(f"{exc}。\n\n在表格里补上后再点「我填完了」。") from exc

    return store.save_report(
        db,
        department_id=department.id,
        reporter_id=employee.id,
        week_key=week_key,
        form_type=store.FORM_SHEET,
        text_content=dict(report.text_content or {}),
        metrics=metrics,
        items=items,
        submit=True,
        config=config,
        report_type=REPORT_TYPE_EMPLOYEE,
    )


def submit_employee_table_form(
    db: Session,
    *,
    employee: Employee,
    week_key: str,
    form_value: dict[str, Any],
) -> WeeklyReport:
    """员工「表格汇报」卡片内表单提交 → 校验 → 存档。"""
    _require_employee_reporter(db, employee)
    department, config = _employee_context(db, employee)
    metrics, items = table_form_payload(config, form_value)
    try:
        store.validate_sheet_submission(metrics, items)
        return store.save_report(
            db,
            department_id=department.id,
            reporter_id=employee.id,
            week_key=week_key,
            form_type=store.FORM_SHEET,
            metrics=metrics,
            items=items,
            submit=True,
            config=config,
            report_type=REPORT_TYPE_EMPLOYEE,
        )
    except store.WeeklyReportValidationError as exc:
        raise WeeklyReportFeishuError(f"{exc}。\n\n补上后再点「提交表格周报」。") from exc


# ─────────────────────────────────────────────────────────────────────────
# 文字汇报
# ─────────────────────────────────────────────────────────────────────────


def parse_text_form(
    fields: list[dict[str, Any]],
    form_value: dict[str, Any],
) -> dict[str, Any]:
    """把飞书表单回调的值映射成 ``text_content``。

    ⚠️ 飞书表单**只有文本输入**（没有下拉/多选控件），所以：

    - 单选：按文本比对选项；
    - 多选：按中英文逗号 / 顿号 / 分号拆开成数组。
    """
    content: dict[str, Any] = {}
    for field in fields:
        key = str(field.get("key") or "").strip()
        if not key:
            continue
        raw = form_value.get(key)
        if raw is None:
            continue
        field_type = field.get("type") or "text"
        if isinstance(raw, (list, tuple)):
            values = [str(item).strip() for item in raw if str(item).strip()]
            content[key] = values if field_type == FIELD_MULTISELECT else "、".join(values)
            continue
        text = str(raw).strip()
        if field_type == FIELD_MULTISELECT:
            parts = [
                part.strip()
                for part in text.replace("，", ",").replace("、", ",").replace("；", ",").replace(";", ",").split(",")
                if part.strip()
            ]
            content[key] = parts
            continue
        content[key] = text
    return content


def submit_text_report(
    db: Session,
    *,
    employee: Employee,
    week_key: str,
    form_value: dict[str, Any],
    department_id: str | None = None,
) -> WeeklyReport:
    """文字汇报提交 → 存档（表格版已填的内容原样保留）。"""
    department = require_leader_department(db, employee, department_id)
    config = load_config(db, department)
    fields = text_fields(config)
    content = parse_text_form(fields, form_value)
    existing = store.find_report(db, department.id, week_key, employee.id)
    # 表格版填过的指标值/事项带过去 —— 只换形态，不丢数据
    metrics = store.load_metric_values(db, existing.id) if existing else []
    items = store.load_items(db, existing.id) if existing else []
    try:
        store.validate_text_submission(content, metrics, fields)
    except store.WeeklyReportValidationError as exc:
        raise WeeklyReportFeishuError(str(exc)) from exc
    return store.save_report(
        db,
        department_id=department.id,
        reporter_id=employee.id,
        week_key=week_key,
        form_type=store.FORM_TEXT,
        text_content=content,
        metrics=metrics,
        items=items,
        submit=True,
        config=config,
    )


# ─────────────────────────────────────────────────────────────────────────
# 表格汇报 —— 生成在线表格
# ─────────────────────────────────────────────────────────────────────────


def _col_letter(count: int) -> str:
    """列数 → Excel 列字母（A、B… Z、AA…）。"""
    if count < 1:
        return "A"
    letters = ""
    index = count
    while index > 0:
        index, rem = divmod(index - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def build_sheet_rows(
    config: dict[str, Any],
    *,
    department_name: str,
    reporter_name: str,
    week_key: str,
) -> list[list[str]]:
    """按部门模板铺好一张空表（主管只需在空白格里填）。"""
    extra_columns = list(config.get("extraColumns") or [])
    rows: list[list[str]] = [
        ["部门", department_name, "汇报人", reporter_name, "周期", week_key],
        [],
        list(ITEM_HEADERS) + extra_columns,
    ]
    rows.extend([[] for _ in range(BLANK_ITEM_ROWS)])
    rows.append([METRIC_BLOCK_TITLE])
    rows.append(list(METRIC_HEADERS))
    for metric in config.get("metrics") or []:
        rows.append(
            [
                str(metric.get("name") or ""),
                str(metric.get("target") or ""),
                str(metric.get("unit") or ""),
                "",
                "",
                "",
            ]
        )
    # ⚠️ 飞书写入要求「矩形」—— 空行也要补齐列，否则整批写入报错
    width = max(len(row) for row in rows)
    return [list(row) + [""] * (width - len(row)) for row in rows]


def _first_sheet_id(sheets: FeishuSheetsClient, spreadsheet_token: str) -> str:
    metas = sheets.list_sheets(spreadsheet_token)
    for meta in metas:
        sheet_id = str(meta.get("sheet_id") or "").strip()
        if sheet_id:
            return sheet_id
    raise WeeklyReportFeishuError("表格建好了但读不到工作表，请联系管理员。")


def create_sheet_report(
    db: Session,
    *,
    employee: Employee,
    week_key: str,
    sheets: FeishuSheetsClient,
    department_id: str | None = None,
) -> dict[str, Any]:
    """生成（或复用）这一期的飞书在线表格，返回链接信息。

    ⚠️ **已有表格就复用** —— 主管点两次「表格汇报」不该多出一张空表；
    表格被删了（读不到）时走 ``submit_sheet_report`` 的报错，重新点会重建。
    """
    department = require_leader_department(db, employee, department_id)
    config = load_config(db, department)

    report = store.find_report(db, department.id, week_key, employee.id)
    if report is not None and report.sheet_token:
        return {
            "spreadsheet_token": report.sheet_token,
            "url": report.sheet_url or "",
            "reused": True,
        }

    created = sheets.create_spreadsheet(f"{department.name}-周报-{week_key}")
    spreadsheet_token = str(created.get("spreadsheet_token") or "")
    url = str(created.get("url") or "")
    if not spreadsheet_token:
        raise WeeklyReportFeishuError("生成飞书表格失败，请稍后重试或改用文字汇报。")

    sheet_id = _first_sheet_id(sheets, spreadsheet_token)
    rows = build_sheet_rows(
        config,
        department_name=department.name,
        reporter_name=employee.name,
        week_key=week_key,
    )
    width = max(len(row) for row in rows)
    sheets.write_values(
        spreadsheet_token,
        f"{sheet_id}!A1:{_col_letter(width)}{len(rows)}",
        rows,
    )
    # ⚠️ 应用建的表格默认在应用空间里 —— 不设链接分享，主管打不开
    sheets.set_link_share(spreadsheet_token, LINK_SHARE_TENANT_EDITABLE)

    if report is None:
        report = WeeklyReport(
            department_id=department.id,
            reporter_id=employee.id,
            week_key=week_key,
            report_type=REPORT_TYPE_DEPARTMENT,
            form_type=store.FORM_SHEET,
            status=store.STATUS_DRAFT,
        )
        db.add(report)
    report.sheet_token = spreadsheet_token
    report.sheet_url = url
    report.template_snapshot = config.get("fields") or []
    db.commit()
    logger.info(
        "飞书周报表格已生成 report_id=%s department_id=%s week=%s",
        report.id,
        department.id,
        week_key,
    )
    return {"spreadsheet_token": spreadsheet_token, "url": url, "reused": False}


# ─────────────────────────────────────────────────────────────────────────
# 表格汇报 —— 读表解析
# ─────────────────────────────────────────────────────────────────────────


def _cell(row: list[Any], index: int | None) -> str:
    """按下标取单元格 —— 短行/缺列一律当空字符串。"""
    if index is None or index >= len(row):
        return ""
    value = row[index]
    return "" if value is None else str(value).strip()


def _find_row(values: list[list[Any]], first_cell: str) -> int | None:
    for index, row in enumerate(values):
        if _cell(row, 0) == first_cell:
            return index
    return None


def _column_map(
    header_row: list[Any],
    names: list[str],
) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for index, cell in enumerate(header_row):
        text = "" if cell is None else str(cell).strip()
        if text and text not in mapping:
            mapping[text] = index
    return {name: mapping[name] for name in names if name in mapping}


def parse_sheet_values(
    values: list[list[Any]],
    config: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把表格读回的值解析成「指标值 + 事项行」。

    ⚠️ **按表头文字定位列，不按固定下标** —— 主管插列/挪列不会解析错。
    ⚠️ **认不出的指标名直接跳过**，不猜（猜错就是错误绩效数据）。
    """
    extra_columns = list(config.get("extraColumns") or [])
    item_header_index = _find_row(values, ITEM_HEADERS[0])
    metric_header_index = _find_row(values, METRIC_HEADERS[0])
    metric_block_index = _find_row(values, METRIC_BLOCK_TITLE)

    metrics: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []

    if item_header_index is not None:
        columns = _column_map(
            values[item_header_index], list(ITEM_HEADERS) + extra_columns
        )
        # ⚠️ 事项区到「本周关键数据」标题（或指标表头）为止 ——
        #    否则「本周关键数据」这一行会被当成一条事项
        stops = [
            index
            for index in (metric_block_index, metric_header_index)
            if index is not None and index > item_header_index
        ]
        stop = min(stops) if stops else len(values)
        for row in values[item_header_index + 1 : stop]:
            title = _cell(row, columns.get("工作事项"))
            if not title:
                continue
            items.append(
                {
                    "title": title,
                    "owner": _cell(row, columns.get("负责人")),
                    "planned_date": _cell(row, columns.get("计划完成日")),
                    "progress": _cell(row, columns.get("本周进展/结果")),
                    "completion": _cell(row, columns.get("完成度")),
                    "deliverable": _cell(row, columns.get("交付物/证据")),
                    "next_plan": _cell(row, columns.get("下周计划")),
                    "risk": _cell(row, columns.get("风险/需协调")),
                    "extra": {
                        name: _cell(row, columns.get(name))
                        for name in extra_columns
                        if _cell(row, columns.get(name))
                    },
                }
            )

    if metric_header_index is not None:
        columns = _column_map(values[metric_header_index], list(METRIC_HEADERS))
        by_name = {
            str(metric.get("name") or "").strip(): metric
            for metric in config.get("metrics") or []
            if str(metric.get("name") or "").strip()
        }
        for row in values[metric_header_index + 1 :]:
            name = _cell(row, columns.get("指标"))
            metric = by_name.get(name)
            if metric is None:
                continue
            metrics.append(
                {
                    "metricKey": metric.get("metricKey"),
                    "name": name,
                    "target": _cell(row, columns.get("周目标"))
                    or str(metric.get("target") or ""),
                    "unit": _cell(row, columns.get("单位"))
                    or str(metric.get("unit") or ""),
                    "actual": _cell(row, columns.get("本周实际")),
                    "mom": _cell(row, columns.get("环比")),
                    "note": _cell(row, columns.get("说明")),
                }
            )

    return metrics, items


def submit_sheet_report(
    db: Session,
    *,
    employee: Employee,
    week_key: str,
    sheets: FeishuSheetsClient,
    department_id: str | None = None,
) -> WeeklyReport:
    """「我填完了」→ 读表 → 校验 → 存档。"""
    department = require_leader_department(db, employee, department_id)
    config = load_config(db, department)
    report = store.find_report(db, department.id, week_key, employee.id)
    if report is None or not report.sheet_token:
        raise WeeklyReportFeishuError(
            "还没生成这一期的表格。\n\n请先点「表格汇报」拿到链接，填完再点「我填完了」。"
        )

    sheet_id = _first_sheet_id(sheets, report.sheet_token)
    try:
        values = sheets.read_values(
            report.sheet_token, f"{sheet_id}!A1:AZ{READ_RANGE_ROWS}"
        )
    except Exception as exc:  # noqa: BLE001 - 飞书错误码五花八门，统一转用户话术
        logger.warning(
            "飞书周报读表失败 week=%s error=%s",
            week_key,
            type(exc).__name__,
        )
        raise WeeklyReportFeishuError(
            "打不开这张表格（可能已被删除或没有权限）。\n\n"
            "请重新点「表格汇报」生成一张新的，填完再点「我填完了」。"
        ) from exc

    metrics, items = parse_sheet_values(values, config)
    try:
        store.validate_sheet_submission(metrics, items)
    except store.WeeklyReportValidationError as exc:
        raise WeeklyReportFeishuError(f"{exc}。\n\n在表格里补上后再点「我填完了」。") from exc

    return store.save_report(
        db,
        department_id=department.id,
        reporter_id=employee.id,
        week_key=week_key,
        form_type=store.FORM_SHEET,
        text_content=dict(report.text_content or {}),
        metrics=metrics,
        items=items,
        submit=True,
        config=config,
    )


# ─────────────────────────────────────────────────────────────────────────
# 表格汇报（**卡片内表单版**）—— 主管不用点链接，聊天里直接填
# ─────────────────────────────────────────────────────────────────────────

#: 表单里给几行事项（与 ``feishu_card.WEEKLY_TABLE_FORM_ROWS`` 同一个数）
TABLE_FORM_ROWS = feishu_card.WEEKLY_TABLE_FORM_ROWS


def _cell_text(raw: Any) -> str:
    """表单值转文本 —— 飞书多选组件回传数组，统一按「、」拼。"""
    if raw is None:
        return ""
    if isinstance(raw, (list, tuple)):
        return "、".join(str(item).strip() for item in raw if str(item).strip())
    return str(raw).strip()


def table_form_payload(
    config: dict[str, Any],
    form_value: dict[str, Any],
    *,
    row_count: int = TABLE_FORM_ROWS,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把表格表单的回调值映射成 ``(metrics, items)``。

    表单字段名约定（见 ``feishu_card.build_weekly_report_table_form_card``）：

    - 指标：``m__{metricKey}``
    - 事项：``r{行号}_title / _progress / _completion / _risk / _ex{列序号}``

    ⚠️ **指标按已发布配置的 key 取**，不按表单里出现的顺序 ——
    管理员中途下线/改名都不影响这一期的口径快照。
    """
    metrics: list[dict[str, Any]] = []
    for metric in config.get("metrics") or []:
        key = str(metric.get("metricKey") or "").strip()
        if not key:
            continue
        actual = _cell_text(form_value.get(f"m__{key}"))
        if not actual:
            continue
        metrics.append({"metric_key": key, "actual": actual})

    extra_columns = [
        str(column).strip()
        for column in (config.get("extraColumns") or [])
        if str(column).strip()
    ]

    items: list[dict[str, Any]] = []
    for row in range(1, row_count + 1):
        title = _cell_text(form_value.get(f"r{row}_title"))
        progress = _cell_text(form_value.get(f"r{row}_progress"))
        completion = _cell_text(form_value.get(f"r{row}_completion"))
        risk = _cell_text(form_value.get(f"r{row}_risk"))
        extra = {}
        for index, column in enumerate(extra_columns):
            value = _cell_text(form_value.get(f"r{row}_ex{index}"))
            if value:
                extra[column] = value
        # 整行都没填就别往库里塞空白事项
        if not (title or progress or completion or risk or extra):
            continue
        items.append(
            {
                "title": title,
                "progress": progress,
                "completion": completion,
                "risk": risk,
                "extra": extra,
            }
        )
    return metrics, items


def submit_table_form(
    db: Session,
    *,
    employee: Employee,
    week_key: str,
    form_value: dict[str, Any],
    department_id: str | None = None,
) -> WeeklyReport:
    """「表格汇报」表单提交 → 校验 → 存档（与网页端表格版同一套校验）。"""
    department = require_leader_department(db, employee, department_id)
    config = load_config(db, department)
    metrics, items = table_form_payload(config, form_value)
    try:
        store.validate_sheet_submission(metrics, items)
        return store.save_report(
            db,
            department_id=department.id,
            reporter_id=employee.id,
            week_key=week_key,
            form_type=store.FORM_SHEET,
            metrics=metrics,
            items=items,
            submit=True,
            config=config,
        )
    except store.WeeklyReportValidationError as exc:
        raise WeeklyReportFeishuError(f"{exc}。\n\n补上后再点「提交表格周报」。") from exc


# ─────────────────────────────────────────────────────────────────────────
# 入口：给主管发「选哪种形式」的卡片
# ─────────────────────────────────────────────────────────────────────────


def current_week_key() -> str:
    return week_key_for(date.today())
