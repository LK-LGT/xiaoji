"""剪辑板块百度网盘工作量 —— 「剪辑成果」月度 Excel 导出（模板：短视频部-YYYY年M月剪辑成果.xlsx，2027-01-02）。

按李凯提供的参考文件版式输出 4 个 sheet：
1. ``{M}月汇总``：短视频部 · 剪辑 YYYY 年 M 月成果数量（姓名/岗位/成果条数/OOTD/智能体/普通视频/有产出天数/日均条数 + 合计 + 说明）；
2. ``每日产出``：逐日每人条数、当天合计、备注（零产出行灰底：周末=休息日，无产出；工作日=无人产出）；
3. ``每条明细``：只列计入的文件（日期/姓名/视频文件名/算几条/类型/备注）；
4. ``未计入的文件``：不计入的文件与原因（如 封面图片，不计入）。

口径：普通视频 1 条算 1 条；OOTD、智能体各算 2 条（与 ``pan_workload_daily`` 一致）。
只读数据库，不写库。员工名单 = 短视频部在职「剪辑」；未绑定网盘目录的显示「未统计 / 未绑定网盘目录」。
可传 ``employee_ids`` 只导出指定人员（个人版，发本人核对用）。
"""

from __future__ import annotations

import calendar
import json
import re
from dataclasses import dataclass
from datetime import date
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.domain.models import Department, Employee
from backend.app.domain.pan_workload_models import (
    PanAccountBinding,
    PanWorkloadDaily,
    PanWorkloadFile,
)

__all__ = [
    "PanWorkloadExport",
    "build_editing_results_export",
    "editing_results_filename",
    "personal_editing_results_filename",
]

_WEEKDAYS_SHORT = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
_KNOWN_MARKERS = ("OOTD", "智能体")
_UNSAFE_FILENAME_RE = re.compile(r'[\\/:*?"<>|]')

_FONT_TITLE = Font(size=15, bold=True)
_FONT_SUBTITLE = Font(size=11, color="595959")
_FONT_HEADER = Font(size=11, bold=True, color="FFFFFF")
_FONT_BODY = Font(size=11)
_FILL_HEADER = PatternFill("solid", fgColor="2F5597")
_FILL_ZERO_DAY = PatternFill("solid", fgColor="F2F2F2")
_THIN = Side(style="thin", color="000000")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_ALIGN_CENTER = Alignment(horizontal="center", vertical="center")
_ALIGN_LEFT = Alignment(horizontal="left", vertical="center")


@dataclass(frozen=True)
class PanWorkloadExport:
    filename: str
    content: bytes
    file_type: str = "xlsx"

    def as_dict(self) -> dict:
        return {"filename": self.filename, "content": self.content, "file_type": self.file_type}


def editing_results_filename(year: int, month: int, department_name: str = "短视频部") -> str:
    return f"{department_name}-{year}年{month}月剪辑成果.xlsx"


def personal_editing_results_filename(employee_name: str, year: int, month: int) -> str:
    safe = _UNSAFE_FILENAME_RE.sub("_", employee_name or "").strip() or "员工"
    return f"{safe}-{year}年{month}月剪辑成果.xlsx"


def _gbk_key(text: str) -> bytes:
    return (text or "").encode("gbk", errors="ignore")


def _num(value: float | int):
    rounded = round(float(value), 1)
    return int(rounded) if rounded == int(rounded) else rounded


def _parse_markers(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(x) for x in value]
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return []
        return [str(x) for x in parsed] if isinstance(parsed, list) else []
    return []


def _exclude_reason_text(reason: str) -> str:
    reason = (reason or "").strip()
    if reason.startswith("ext_not_allowed:"):
        ext = reason.split(":", 1)[1].lower()
        if ext in ("png", "jpg", "jpeg", "webp", "gif", "bmp"):
            return "封面图片，不计入" if ext == "png" else "图片文件，不计入"
        return f"文件格式（{ext or '未知'}）不计入"
    if reason.startswith("keyword:"):
        return f"命中排除关键词（{reason.split(':', 1)[1]}），不计入"
    if reason.startswith("draft_dir:"):
        return f"草稿/废片目录（{reason.split(':', 1)[1]}），不计入"
    if reason.startswith("duplicate"):
        return "重复文件，不计入"
    return "不符合计入规则，不计入"


def _style_header_row(ws, row: int, columns: int) -> None:
    for col in range(1, columns + 1):
        cell = ws.cell(row=row, column=col)
        cell.font = _FONT_HEADER
        cell.fill = _FILL_HEADER
        cell.alignment = _ALIGN_CENTER
        cell.border = _BORDER


def _style_body_row(ws, row: int, columns: int, *, align: list[str] | None = None, bold: bool = False,
                    fill: PatternFill | None = None) -> None:
    for col in range(1, columns + 1):
        cell = ws.cell(row=row, column=col)
        cell.font = Font(size=11, bold=bold)
        cell.alignment = Alignment(horizontal=(align[col - 1] if align else "center"), vertical="center")
        cell.border = _BORDER
        if fill is not None:
            cell.fill = fill


def _set_widths(ws, widths: list[float]) -> None:
    for index, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(index)].width = width


def _load_people(
    db: Session, *, year: int, month: int, employee_ids: list[str] | None, department_name: str
) -> list[dict]:
    start, end = date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
    if employee_ids is not None:
        employees = [db.get(Employee, eid) for eid in employee_ids]
        employees = [e for e in employees if e is not None]
    else:
        # 展示名「短视频部」对应组织架构里的部门名「短视频」，两种写法都匹配
        needle = department_name[:-1] if department_name.endswith("部") else department_name
        dept_ids = [
            d.id
            for d in db.scalars(select(Department).where(Department.name.like(f"%{needle}%"))).all()
        ]
        employees = list(
            db.scalars(
                select(Employee).where(
                    Employee.department_id.in_(dept_ids),
                    Employee.position == "剪辑",
                    Employee.employment_status == "active",
                )
            ).all()
        )
    bindings = {
        b.employee_id: b
        for b in db.scalars(select(PanAccountBinding).where(PanAccountBinding.active.is_(True))).all()
    }
    people: list[dict] = []
    for emp in employees:
        binding = bindings.get(emp.id)
        daily_rows = db.scalars(
            select(PanWorkloadDaily)
            .where(
                PanWorkloadDaily.employee_id == emp.id,
                PanWorkloadDaily.business_date >= start,
                PanWorkloadDaily.business_date <= end,
            )
            .order_by(PanWorkloadDaily.business_date)
        ).all()
        files = db.scalars(
            select(PanWorkloadFile)
            .where(
                PanWorkloadFile.employee_id == emp.id,
                PanWorkloadFile.business_date >= start.isoformat(),
                PanWorkloadFile.business_date <= end.isoformat(),
            )
            .order_by(PanWorkloadFile.business_date, PanWorkloadFile.pan_path)
        ).all()
        counted = [f for f in files if f.counted]
        excluded = [f for f in files if not f.counted]
        marker_counts = {key: 0 for key in _KNOWN_MARKERS}
        for item in counted:
            for marker in _parse_markers(item.markers):
                if marker in marker_counts:
                    marker_counts[marker] += 1
        total_files = len(counted)
        total_count = sum(int(item.count_weight or 1) for item in counted)
        normal = total_files - sum(marker_counts.values())
        days_with_output = len({f.business_date for f in counted}) if counted else 0
        daily_counts = {
            row.business_date: int(row.total_count or 0) for row in daily_rows
        }
        people.append(
            {
                "id": emp.id,
                "name": emp.name,
                "position": emp.position or "",
                "folder": binding.folder_path if binding else "",
                "bound": binding is not None,
                "total_count": total_count,
                "ootd": marker_counts["OOTD"],
                "agent": marker_counts["智能体"],
                "normal": normal,
                "days": days_with_output,
                "daily_counts": daily_counts,
                "counted_files": counted,
                "excluded_files": excluded,
            }
        )
    bound = sorted([p for p in people if p["bound"]], key=lambda p: (-p["total_count"], _gbk_key(p["name"])))
    unbound = sorted([p for p in people if not p["bound"]], key=lambda p: _gbk_key(p["name"]))
    return bound + unbound


def build_editing_results_export(
    db: Session,
    *,
    year: int,
    month: int,
    employee_ids: list[str] | None = None,
    department_name: str = "短视频部",
) -> PanWorkloadExport:
    last_day = calendar.monthrange(year, month)[1]
    start, end = date(year, month, 1), date(year, month, last_day)
    people = _load_people(
        db, year=year, month=month, employee_ids=employee_ids, department_name=department_name
    )
    if not people:
        raise ValueError(f"{year}年{month}月没有可导出的剪辑人员")

    wb = Workbook()

    # ── sheet 1：{M}月汇总 ────────────────────────────────────────────
    ws = wb.active
    ws.title = f"{month}月汇总"
    ws["A1"] = f"{department_name} · 剪辑 {year} 年 {month} 月成果数量"
    ws["A1"].font = _FONT_TITLE
    ws["A2"] = f"统计时间：{start.isoformat()} 至 {end.isoformat()}　　数据来源：公司网盘成品目录"
    ws["A2"].font = _FONT_SUBTITLE
    headers = ["姓名", "岗位", "成果条数", "OOTD", "智能体", "普通视频", "有产出天数", "日均条数"]
    for col, text in enumerate(headers, start=1):
        ws.cell(row=4, column=col, value=text)
    _style_header_row(ws, 4, len(headers))
    ws.row_dimensions[4].height = 26
    row = 5
    for p in people:
        if p["bound"]:
            avg = _num(p["total_count"] / p["days"]) if p["days"] else "—"
            values = [
                p["name"], p["position"] or "剪辑", p["total_count"], p["ootd"], p["agent"],
                p["normal"], p["days"], avg,
            ]
        else:
            values = [p["name"], p["position"] or "剪辑", "未统计", "—", "—", "—", "—", "未绑定网盘目录"]
        for col, value in enumerate(values, start=1):
            ws.cell(row=row, column=col, value=value)
        _style_body_row(ws, row, len(headers), align=["left"] + ["center"] * (len(headers) - 1))
        row += 1
    bound_people = [p for p in people if p["bound"]]
    total_values = [
        "合计", "", sum(p["total_count"] for p in bound_people), sum(p["ootd"] for p in bound_people),
        sum(p["agent"] for p in bound_people), sum(p["normal"] for p in bound_people),
        sum(p["days"] for p in bound_people), "",
    ]
    for col, value in enumerate(total_values, start=1):
        ws.cell(row=row, column=col, value=value)
    _style_body_row(ws, row, len(headers), align=["left"] + ["center"] * (len(headers) - 1), bold=True)
    row += 2
    ws.cell(row=row, column=1, value="说明").font = Font(size=11, bold=True)
    row += 1
    notes = [
        "1. 怎么算的：普通视频 1 个算 1 条；OOTD 和智能体每个算 2 条。",
        "2. 什么不算：封面图片（png）、返工片、废片、副本不算。",
    ]
    unbound_names = [p["name"] for p in people if not p["bound"]]
    if unbound_names:
        notes.append(
            f"{len(notes) + 1}. {'、'.join(unbound_names)}：还没有指定她的网盘成品目录，本月暂未统计，不等于没有产出。"
        )
    notes.append(f"{len(notes) + 1}. 有产出天数：当天至少有 1 条成品的天数。")
    for note in notes:
        ws.cell(row=row, column=1, value=note).font = Font(size=11)
        row += 1
    _set_widths(ws, [12, 10, 12, 10, 10, 12, 13, 12])

    # ── sheet 2：每日产出 ────────────────────────────────────────────
    ws_day = wb.create_sheet("每日产出")
    ws_day["A1"] = f"每天产出了多少条（{month} 月）"
    ws_day["A1"].font = _FONT_TITLE
    day_people = [p for p in people if p["bound"]]
    day_headers = ["日期", "星期", *[p["name"] for p in day_people], "当天合计", "备注"]
    for col, text in enumerate(day_headers, start=1):
        ws_day.cell(row=3, column=col, value=text)
    _style_header_row(ws_day, 3, len(day_headers))
    row = 4
    for day_index in range(1, last_day + 1):
        current = date(year, month, day_index)
        counts = [p["daily_counts"].get(current, 0) for p in day_people]
        day_total = sum(counts)
        remark = ""
        if day_total == 0:
            remark = "休息日，无产出" if current.weekday() >= 5 else "无人产出"
        values = [f"{month}月{day_index}日", _WEEKDAYS_SHORT[current.weekday()], *counts, day_total, remark or None]
        for col, value in enumerate(values, start=1):
            ws_day.cell(row=row, column=col, value=value)
        _style_body_row(
            ws_day, row, len(day_headers),
            align=["center"] * len(day_headers),
            fill=_FILL_ZERO_DAY if day_total == 0 else None,
        )
        row += 1
    totals = ["合计", "", *[sum(p["daily_counts"].values()) for p in day_people]]
    totals.append(sum(totals[2:]))
    totals.append("")
    for col, value in enumerate(totals, start=1):
        ws_day.cell(row=row, column=col, value=value)
    _style_body_row(ws_day, row, len(day_headers), align=["center"] * len(day_headers), bold=True)
    _set_widths(ws_day, [12, 8, *([10] * len(day_people)), 11, 26])

    # ── sheet 3：每条明细 ────────────────────────────────────────────
    ws_detail = wb.create_sheet("每条明细")
    ws_detail["A1"] = "每条成品的明细（只列计入的）"
    ws_detail["A1"].font = _FONT_TITLE
    detail_headers = ["日期", "姓名", "视频文件名", "算几条", "类型", "备注"]
    for col, text in enumerate(detail_headers, start=1):
        ws_detail.cell(row=3, column=col, value=text)
    _style_header_row(ws_detail, 3, len(detail_headers))
    detail_rows: list[tuple] = []
    for p in people:
        for item in p["counted_files"]:
            detail_rows.append((str(item.business_date or ""), p["name"], item))
    detail_rows.sort(key=lambda x: (x[0], _gbk_key(x[1]), _gbk_key(x[2].file_name or "")))
    row = 4
    for day_text, name, item in detail_rows:
        try:
            parsed = date.fromisoformat(day_text)
            date_label = f"{parsed.month}月{parsed.day:02d}日"
        except ValueError:
            date_label = day_text
        markers = [m for m in _parse_markers(item.markers) if m in _KNOWN_MARKERS]
        weight = int(item.count_weight or 1)
        type_label = f"{'/'.join(markers)}（算 {weight} 条）" if markers else f"普通视频（算 {weight} 条）"
        values = [date_label, name, item.file_name or "", weight, type_label, None]
        for col, value in enumerate(values, start=1):
            ws_detail.cell(row=row, column=col, value=value)
        _style_body_row(ws_detail, row, len(detail_headers), align=["center", "center", "left", "center", "left", "left"])
        row += 1
    ws_detail.freeze_panes = "A4"
    ws_detail.auto_filter.ref = f"A3:F{max(row - 1, 3)}"
    _set_widths(ws_detail, [12, 10, 60, 9, 22, 34])

    # ── sheet 4：未计入的文件 ────────────────────────────────────────
    ws_excl = wb.create_sheet("未计入的文件")
    ws_excl["A1"] = "这些文件没有算条数，附上原因供核对"
    ws_excl["A1"].font = _FONT_TITLE
    excl_headers = ["日期", "姓名", "文件名", "不计入原因"]
    for col, text in enumerate(excl_headers, start=1):
        ws_excl.cell(row=3, column=col, value=text)
    _style_header_row(ws_excl, 3, len(excl_headers))
    excl_rows: list[tuple] = []
    for p in people:
        for item in p["excluded_files"]:
            excl_rows.append((str(item.business_date or ""), p["name"], item))
    excl_rows.sort(key=lambda x: (x[0], _gbk_key(x[1]), _gbk_key(x[2].file_name or "")))
    row = 4
    for day_text, name, item in excl_rows:
        try:
            parsed = date.fromisoformat(day_text)
            date_label = f"{parsed.month}月{parsed.day:02d}日"
        except ValueError:
            date_label = day_text
        values = [date_label, name, item.file_name or "", _exclude_reason_text(item.exclude_reason or "")]
        for col, value in enumerate(values, start=1):
            ws_excl.cell(row=row, column=col, value=value)
        _style_body_row(ws_excl, row, len(excl_headers), align=["center", "center", "left", "left"])
        row += 1
    ws_excl.freeze_panes = "A4"
    ws_excl.auto_filter.ref = f"A3:D{max(row - 1, 3)}"
    _set_widths(ws_excl, [12, 10, 60, 30])

    buffer = BytesIO()
    wb.save(buffer)
    if employee_ids and len(people) == 1:
        filename = personal_editing_results_filename(people[0]["name"], year, month)
    else:
        filename = editing_results_filename(year, month, department_name)
    return PanWorkloadExport(filename=filename, content=buffer.getvalue())
