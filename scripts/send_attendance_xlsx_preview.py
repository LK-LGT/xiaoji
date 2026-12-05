"""一次性脚本：生成 Excel 考勤表并用**飞书文件消息**发给李凯。

为什么不用卡片表格：卡片 table 在手机端 42 列会被压得很窄；飞书对
xlsx 有原生表格预览（可双指缩放、看公式结果），点开即是「飞书表格」。
在线电子表格（sheets）需要 `sheets:spreadsheet:create` 权限，应用当前未开通。

用法（仓库根目录）：

    python scripts/send_attendance_xlsx_preview.py
"""

from __future__ import annotations

import io
import sqlite3
import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from openpyxl import Workbook  # noqa: E402
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.services.feishu_client import FeishuClient  # noqa: E402

EMPLOYEE_ID = "2aaf32ea"
NAME = "李凯"
DEPT = "AI技术部"
PERIOD_YEAR, PERIOD_MONTH = 2026, 11
DAYS = 30

CODES = {1: "×", 7: "×", 15: "×", 22: "休", 29: "休"}
REMARK = "漏打卡 3 次（1、7、15 号）"
LEDGER = {"现月休": 5, "节假日": 0, "上月余未": 0, "本月调休": 0}

FILL_HEADER = PatternFill("solid", fgColor="1F4E45")
FONT_HEADER = Font(color="FFFFFF", bold=True, size=10)
FONT_DAY = Font(size=10)
COLOR_FONT = {
    "√": Font(color="1B7A55", bold=True, size=11),
    "休": Font(color="8A8F8A", size=11),
    "×": Font(color="C0392B", bold=True, size=11),
    "缺": Font(color="C27A2C", bold=True, size=11),
}
THIN = Side(style="thin", color="D9DFD9")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _fill_header(ws) -> None:
    for row in ws.iter_rows(min_row=1, max_row=2, max_col=42):
        for cell in row:
            cell.fill = FILL_HEADER
            cell.font = FONT_HEADER
            cell.alignment = CENTER
            cell.border = BORDER


def build_workbook() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "考勤"
    ws.sheet_view.showGridLines = False

    # 表头（与原表一致的两行结构）
    ws.merge_cells("A1:A2")
    ws["A1"] = "部门"
    ws.merge_cells("B1:B2")
    ws["B1"] = "姓名"
    for day in range(1, DAYS + 1):
        col = 3 + day - 1
        letter = get_column_letter(col)
        ws[f"{letter}1"] = f"{day}号"
        ws[f"{letter}2"] = "日一二三四五六"[(date(PERIOD_YEAR, PERIOD_MONTH, day).weekday() + 1) % 7]
    sums_top = ["应出勤", "实际出勤", "现月休", "实际休息", "节假日", "本月余休"]
    for offset, label in enumerate(sums_top):
        col = 33 + offset
        letter = get_column_letter(col)
        ws[f"{letter}1"] = label
    ws.merge_cells("AM1:AO1")
    ws["AM1"] = "整数代表天数，小数点代表小时"
    for offset, label in enumerate(["上月余未", "本月调休", "本月剩余调休"]):
        ws[f"{get_column_letter(39 + offset)}2"] = label
    ws.merge_cells("AP1:AP2")
    ws["AP1"] = "备注"
    for offset, label in enumerate(["天数", "核对", "现月休", "实际休息", "节假日", "本月余休"]):
        ws[f"{get_column_letter(33 + offset)}2"] = label

    ws["A3"] = DEPT
    ws["B3"] = NAME
    for day in range(1, DAYS + 1):
        cell = ws.cell(row=3, column=2 + day, value=CODES.get(day, "√"))
        cell.font = COLOR_FONT.get(cell.value, FONT_DAY)
        cell.alignment = CENTER
    # 汇总公式，保持与考勤表同一口径
    ws["AG3"] = f"={DAYS}-AI3-AK3"
    ws["AH3"] = '=COUNTIF(C3:AF3,"√")'
    ws["AI3"] = LEDGER["现月休"]
    ws["AJ3"] = f"={DAYS}-AH3"
    ws["AK3"] = LEDGER["节假日"]
    ws["AL3"] = "=AI3+AK3-AJ3"
    ws["AM3"] = LEDGER["上月余未"]
    ws["AN3"] = LEDGER["本月调休"]
    ws["AO3"] = "=AL3+AM3-AN3"
    ws["AP3"] = REMARK

    for row in ws.iter_rows(min_row=3, max_row=3, max_col=42):
        for cell in row:
            cell.border = BORDER
            if cell.column >= 33:
                cell.alignment = CENTER
                cell.font = FONT_DAY

    widths = {"A": 11, "B": 8, "AG": 9, "AH": 9, "AI": 9, "AJ": 9, "AK": 9,
              "AL": 10, "AM": 10, "AN": 10, "AO": 14, "AP": 28}
    for letter, width in widths.items():
        ws.column_dimensions[letter].width = width
    for day in range(1, DAYS + 1):
        ws.column_dimensions[get_column_letter(2 + day)].width = 4.6

    ws.row_dimensions[1].height = 22
    ws.row_dimensions[2].height = 20
    ws.row_dimensions[3].height = 30
    ws.freeze_panes = "C3"

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _db_path() -> Path:
    raw = settings.database_url
    if raw.startswith("sqlite"):
        path = Path(raw.split("///", 1)[-1])
        return path if path.is_absolute() else ROOT / "backend" / path
    raise SystemExit("本脚本只支持 SQLite 本地库")


def _employee_open_id() -> str:
    with sqlite3.connect(_db_path()) as conn:
        row = conn.execute(
            "select feishu_open_id from employee where id = ?", (EMPLOYEE_ID,)
        ).fetchone()
    if not row or not row[0]:
        raise SystemExit("找不到李凯的 feishu_open_id")
    return row[0]


def _mask(value: str) -> str:
    return f"{value[:6]}***{value[-4:]}" if len(value) > 12 else "***"


def _upload_xlsx(client: FeishuClient, filename: str, content: bytes) -> str:
    """飞书要求 file_type/file_name 走 multipart 表单字段，不能放 query。"""
    token = client._get_access_token()
    resp = client._http_client.post(
        "/im/v1/files",
        data={"file_type": "xlsx", "file_name": filename},
        files={
            "file": (
                filename,
                content,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    payload = resp.json()
    if payload.get("code") != 0:
        raise SystemExit(f"上传失败：{payload}")
    return str(payload["data"]["file_key"])


def main() -> None:
    filename = f"考勤核对-{NAME}-{PERIOD_YEAR}-{PERIOD_MONTH:02d}.xlsx"
    content = build_workbook()
    local_copy = Path(tempfile.gettempdir()) / filename
    local_copy.write_bytes(content)

    open_id = _employee_open_id()
    client = FeishuClient(
        app_id=settings.feishu_app_id,
        app_secret=settings.feishu_app_secret,
        tenant_id=settings.feishu_tenant_id,
    )
    file_key = _upload_xlsx(client, filename, content)
    resp = client.send_file_message(open_id, file_key, title=filename)
    message_id = resp.get("message_id", "") if isinstance(resp, dict) else ""
    print(f"已发送 {filename} 给 {NAME}（open_id={_mask(open_id)}），message_id={message_id}")
    print(f"本地副本：{local_copy}")


if __name__ == "__main__":
    main()
