"""一次性脚本：把「月度考勤核对」以飞书卡片**横排 42 列表格**推给李凯。

回退版：与 Excel「考勤」sheet 同构（姓名/部门 + 1–30 号 + 9 个汇总 + 备注），
卡片 table 左右滑动、冻结首列。

用法（仓库根目录）：

    python scripts/send_attendance_monthly_card_preview.py
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import settings  # noqa: E402
from app.services.feishu_card import build_card  # noqa: E402
from app.services.feishu_client import FeishuClient  # noqa: E402

EMPLOYEE_ID = "2aaf32ea"
PERIOD = "2026-11"
PERIOD_LABEL = "11 月"
ACTION_CHECK = "attendance_monthly_check"

# 2026-11：1/7/15 无打卡，22/29 排班休息
CODES = {1: "×", 7: "×", 15: "×", 22: "休", 29: "休"}
DEPT = "AI技术部"
SUMS = {
    "应出勤": 25, "实际出勤": 25, "现月休": 5, "实际休息": 5, "节假日": 0,
    "本月余休": 0, "上月余未": 0, "本月调休": 0, "剩余调休": 0,
}
REMARK = "漏打卡 3 次（1、7、15 号）"

DAY_COLOR = {"√": "green", "休": "grey", "×": "red", "缺": "orange"}


def _db_path() -> Path:
    raw = settings.database_url
    if raw.startswith("sqlite"):
        path = Path(raw.split("///", 1)[-1])
        return path if path.is_absolute() else ROOT / "backend" / path
    raise SystemExit("本脚本只支持 SQLite 本地库")


def _employee_open_id() -> tuple[str, str]:
    with sqlite3.connect(_db_path()) as conn:
        row = conn.execute(
            "select name, feishu_open_id from employee where id = ?",
            (EMPLOYEE_ID,),
        ).fetchone()
    if not row:
        raise SystemExit(f"本地库里找不到员工 {EMPLOYEE_ID}")
    name, open_id = row
    if not open_id:
        raise SystemExit(f"{name} 没有 feishu_open_id，无法私聊发送")
    return name, open_id


def _mask(value: str) -> str:
    return f"{value[:6]}***{value[-4:]}" if len(value) > 12 else "***"


def _cell(code: str) -> str:
    color = DAY_COLOR.get(code)
    return f"<font color='{color}'>{code}</font>" if color else code


def _columns() -> list[dict]:
    cols = [
        {"name": "name", "display_name": "姓名", "data_type": "text", "width": "80px", "horizontal_align": "center"},
        {"name": "dept", "display_name": "部门", "data_type": "text", "width": "96px", "horizontal_align": "center"},
    ]
    for day in range(1, 31):
        cols.append({
            "name": f"d{day}",
            "display_name": f"{day}",
            "data_type": "markdown",
            "width": "80px",
            "horizontal_align": "center",
        })
    for key in SUMS:
        cols.append({
            "name": key,
            "display_name": key,
            "data_type": "text",
            "width": "80px",
            "horizontal_align": "center",
        })
    cols.append({"name": "remark", "display_name": "备注", "data_type": "text", "width": "200px"})
    return cols


def _row(name: str) -> dict:
    row: dict[str, object] = {"name": name or "李凯", "dept": DEPT}
    for day in range(1, 31):
        row[f"d{day}"] = _cell(CODES.get(day, "√"))
    row.update(SUMS)
    row["remark"] = REMARK
    return row


def _table(name: str) -> dict:
    return {
        "tag": "table",
        "page_size": 10,
        "row_height": "low",
        "freeze_first_column": True,
        "header_style": {
            "text_align": "center",
            "text_size": "normal",
            "bold": True,
            "lines": 1,
        },
        "columns": _columns(),
        "rows": [_row(name)],
    }


def _card(name: str) -> dict:
    return build_card(
        title=f"{PERIOD_LABEL}考勤核对表",
        header_template="green",
        elements=[
            {
                "tag": "markdown",
                "content": (
                    f"**{name}**，你好。11 月考勤如下（表格可左右滑动，首列固定）：\n"
                    "应出勤 25 天 · 实际出勤 25 天 · 缺勤 <font color='red'>3 天</font> · "
                    "休息 5 天 · 剩余调休 0 天"
                ),
            },
            _table(name),
            {
                "tag": "markdown",
                "content": (
                    "1、7、15 号没有打卡记录；如属休息或请假，请提异议。\n"
                    "<font color='grey'>确认截止 12 月 7 日 24:00 · 绩效管理（测试推送）</font>"
                ),
            },
            # 表格下面直接放输入框 —— 员工不用跳系统，也不用另开卡片。
            # （表格里放不了 input，只能作为 form 的兄弟元素；2026-11-23 真机结论）
            {
                "tag": "form",
                "name": "attendance_dispute_form",
                "elements": [
                    {
                        "tag": "input",
                        "name": "dispute_text",
                        "input_type": "multiline_text",
                        "label": {
                            "tag": "plain_text",
                            "content": "对哪几天有异议？（写日期 + 原因）",
                        },
                        "label_position": "top",
                        "placeholder": {
                            "tag": "plain_text",
                            "content": "例如：1号、7号我是休息；15号漏打卡",
                        },
                        "required": False,
                        "max_length": 500,
                        "rows": 2,
                        "auto_resize": True,
                    },
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "提交核对"},
                        "type": "primary",
                        "name": "submit_dispute",
                        "form_action_type": "submit",
                        "width": "fill",
                        "behaviors": [
                            {
                                "type": "callback",
                                "value": {
                                    "action": "attendance_dispute_form_submit",
                                    "employee_id": EMPLOYEE_ID,
                                    "period": PERIOD,
                                },
                            }
                        ],
                    },
                ],
            },
        ],
    )


def main() -> None:
    name, open_id = _employee_open_id()
    client = FeishuClient(
        app_id=settings.feishu_app_id,
        app_secret=settings.feishu_app_secret,
        tenant_id=settings.feishu_tenant_id,
    )
    resp = client.send_card_message(open_id, _card(name))
    message_id = resp.get("message_id", "") if isinstance(resp, dict) else ""
    print(f"已发送给 {name}（open_id={_mask(open_id)}），message_id={message_id}")
    print(f"表格：1 行 × {len(_columns())} 列（横排，左右滑动）")


if __name__ == "__main__":
    main()
