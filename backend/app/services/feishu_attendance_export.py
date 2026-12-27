"""飞书端考勤查询的 Excel 表格导出（2026-12-27）。

李凯在飞书查完「李凯这个月的考勤」后说：「我要表格的」。
⇒ 把同一份月度考勤判定（``attendance_period_notice.EmployeePeriod``）
   渲染成 ``.xlsx`` 附件，通过飞书 file 消息发回本人。

⚠️ **只读**：只读 ``period.days`` / ``period.counts``，不写任何业务表。
⚠️ **口径与卡片完全一致**：直接复用 ``build_employee_period`` 的结果，
   不在这里重新判迟到早退（规则引擎是唯一真值）。
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from typing import Any

#: 文件名里不允许出现的字符（Windows / 飞书客户端都可能拒绝）
_UNSAFE_FILENAME_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')

#: 汇总项显示顺序（与飞书卡片一致）
_SUMMARY_ORDER: tuple[tuple[str, str, str], ...] = (
    ("normal", "正常", "天"),
    ("late", "迟到", "次"),
    ("early_leave", "早退", "次"),
    ("missing", "缺卡", "天"),
    ("absent", "旷工", "天"),
    ("leave", "请假/休假", "天"),
    ("exempt", "免打卡", "天"),
    ("rest", "休息", "天"),
)


@dataclass(frozen=True)
class AttendanceExport:
    """一份考勤表格导出结果。"""

    filename: str
    content: bytes
    file_type: str = "xlsx"

    def as_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "size": len(self.content),
            "fileType": self.file_type,
        }


def export_filename(employee_name: str, period_label: str) -> str:
    """``李凯_2026年12月_考勤明细.xlsx``（去掉文件名非法字符）。"""
    name = _UNSAFE_FILENAME_RE.sub("", employee_name or "").strip() or "员工"
    label = _UNSAFE_FILENAME_RE.sub("", period_label or "").replace(" ", "")
    return f"{name}_{label}_考勤明细.xlsx"


def summary_line(counts: dict[str, Any], *, no_shift: bool) -> str:
    """一行汇总文字：「正常 25 天 · 休息 2 天 · 共 27 天」。"""
    parts: list[str] = []
    for key, label, unit in _SUMMARY_ORDER:
        if key in ("late", "early_leave") and no_shift:
            continue
        value = int(counts.get(key) or 0)
        if value:
            parts.append(f"{label} {value} {unit}")
    total = counts.get("total_days")
    if total is not None:
        parts.append(f"共 {int(total)} 天")
    return " · ".join(parts) if parts else "无异常"


def build_attendance_export(
    period: Any,
    *,
    employee_name: str,
    department_name: str = "",
    position: str = "",
) -> AttendanceExport:
    """把 ``EmployeePeriod`` 渲染成月度考勤明细表。

    工作表「考勤明细」：
    - 顶部：员工、部门/岗位、统计区间、月度汇总；
    - 明细表头：日期 | 星期 | 状态 | 打卡时间 | 是否异常；
    - 每行一天；异常日红字、请假/免打卡黄底；无数据时给一行说明。
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    start = period.start
    end = period.end
    period_label = f"{start.year} 年 {start.month} 月"
    days = list(period.days or ())
    counts = dict(period.counts or {})
    no_shift = bool(period.no_shift)

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "考勤明细"

    title_font = Font(bold=True, size=14)
    bold = Font(bold=True)
    header_fill = PatternFill("solid", fgColor="DDEBF7")
    abnormal_font = Font(color="C00000")
    abnormal_fill = PatternFill("solid", fgColor="FDE2E2")
    leave_fill = PatternFill("solid", fgColor="FFF2CC")
    center = Alignment(horizontal="center", vertical="center")
    wrap = Alignment(wrap_text=True, vertical="top")

    org = department_name + (f" · {position}" if position else "")
    sheet["A1"] = f"{employee_name} 考勤明细（{period_label}）"
    sheet["A1"].font = title_font
    sheet.merge_cells("A1:E1")
    sheet["A2"] = f"员工：{employee_name}" + (f"（{org}）" if org else "")
    sheet["A3"] = f"统计区间：{start.isoformat()} ~ {end.isoformat()}"
    sheet["A4"] = "月度汇总：" + summary_line(counts, no_shift=no_shift)
    sheet["A4"].font = bold
    if no_shift:
        sheet["A5"] = "说明：该部门无排班口径，仅统计打卡记录；迟到/早退不参与判定。"
        header_row = 7
    else:
        header_row = 6
    sheet["A2"].alignment = wrap
    sheet["A3"].alignment = wrap
    sheet["A4"].alignment = wrap

    headers = ("日期", "星期", "状态", "打卡时间", "是否异常")
    for index, text in enumerate(headers, start=1):
        cell = sheet.cell(row=header_row, column=index, value=text)
        cell.font = bold
        cell.fill = header_fill
        cell.alignment = center

    row = header_row + 1
    if not days:
        sheet.cell(row=row, column=1, value="本月暂无考勤排班或打卡数据。")
        sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
    for day in days:
        work_date = getattr(day, "work_date", None)
        values = (
            work_date.isoformat() if hasattr(work_date, "isoformat") else str(work_date or ""),
            str(getattr(day, "weekday_label", "") or ""),
            str(getattr(day, "label", "") or ""),
            str(getattr(day, "times", "") or ""),
            "异常" if getattr(day, "abnormal", False) else "",
        )
        for col, value in enumerate(values, start=1):
            cell = sheet.cell(row=row, column=col, value=value)
            cell.alignment = center if col in (1, 2, 3, 5) else wrap
            if getattr(day, "abnormal", False):
                cell.font = abnormal_font
                cell.fill = abnormal_fill
            elif getattr(day, "kind", "") in ("leave", "exempt"):
                cell.fill = leave_fill
        row += 1

    for column, width in zip("ABCDE", (22, 10, 26, 26, 10), strict=False):
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes = f"A{header_row + 1}"

    buffer = io.BytesIO()
    workbook.save(buffer)
    return AttendanceExport(
        filename=export_filename(employee_name, period_label),
        content=buffer.getvalue(),
    )


__all__ = [
    "AttendanceExport",
    "build_attendance_export",
    "export_filename",
    "summary_line",
]
