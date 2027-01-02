"""把剪辑板块百度网盘工作量月度汇总做成飞书卡片发给指定员工（预览/一次性推送）。

用法：
    python backend/scripts/send_pan_workload_summary_preview.py --month 2026-12 --to 李凯 [--dry-run]

数据来源：本地 SQLite ``backend/data/perf.db`` 的 ``pan_workload_daily``（已排除停用绑定/黑名单目录）。
只读数据，不写库。卡片沿用 ``feishu_card`` 的 JSON 2.0 结构（table ≤ 10 行分页、单卡 ≤ 5 张表）。
"""

from __future__ import annotations

import argparse
import calendar
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
KNOWN_MARKERS = ("OOTD", "智能体")


def _load(db_path: Path, year: int, month: int):
    last_day = calendar.monthrange(year, month)[1]
    start, end = f"{year:04d}-{month:02d}-01", f"{year:04d}-{month:02d}-{last_day:02d}"
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        bindings = {
            row["employee_id"]: row["folder_path"]
            for row in conn.execute(
                "select employee_id, folder_path from pan_account_binding where active = 1"
            )
        }
        rows = conn.execute(
            """
            select d.employee_id, e.name, d.business_date, d.total_count,
                   d.scanned_count, d.excluded_count, d.marker_breakdown,
                   d.last_synced_at
            from pan_workload_daily d
            join employee e on e.id = d.employee_id
            where d.business_date between ? and ?
            order by d.business_date, e.name
            """,
            (start, end),
        ).fetchall()
    finally:
        conn.close()
    return start, end, bindings, rows


def build_summary_card(db_path: Path, year: int, month: int) -> dict:
    from backend.app.services.feishu_card import (
        _daily_table_element,
        _markdown,
        build_card,
    )

    start, end, bindings, rows = _load(db_path, year, month)
    by_emp: dict[str, dict] = {}
    daily: dict[str, dict[str, int]] = defaultdict(dict)
    synced_at = ""
    for row in rows:
        emp_id = row["employee_id"]
        info = by_emp.setdefault(
            emp_id,
            {
                "name": row["name"],
                "folder": bindings.get(emp_id, ""),
                "count": 0,
                "days": 0,
                "scanned": 0,
                "excluded": 0,
                "markers": defaultdict(int),
            },
        )
        markers = json.loads(row["marker_breakdown"] or "{}")
        for key, value in markers.items():
            info["markers"][key] += int(value)
        info["count"] += int(row["total_count"] or 0)
        info["days"] += 1
        info["scanned"] += int(row["scanned_count"] or 0)
        info["excluded"] += int(row["excluded_count"] or 0)
        daily[row["business_date"]][emp_id] = int(row["total_count"] or 0)
        if row["last_synced_at"] and row["last_synced_at"] > synced_at:
            synced_at = row["last_synced_at"]
    people = sorted(by_emp.values(), key=lambda x: (-x["count"], x["name"]))
    total_count = sum(p["count"] for p in people)
    total_scanned = sum(p["scanned"] for p in people)
    total_excluded = sum(p["excluded"] for p in people)
    marker_totals = defaultdict(int)
    for p in people:
        for key, value in p["markers"].items():
            marker_totals[key] += value
    normal_total = total_count - sum(marker_totals.values())
    record_days = len(daily)

    elements: list[dict] = [
        _markdown(f"**统计区间** {start} ~ {end}（共 {record_days} 天有记录）\n"
                  f"**数据来源**：百度网盘（" + "、".join(f"「{b}」" for b in sorted(set(bindings.values()))) + "）\n"
                  f"**同步时间**：{synced_at[:16] if synced_at else '—'}"),
        _markdown("**一、人员汇总**"),
        _markdown(
            f"合计计入 **{total_count}** 条 · 普通视频 {normal_total} 条 · "
            + " · ".join(f"{k} {marker_totals.get(k, 0)} 条" for k in KNOWN_MARKERS)
            + f" · 扫描 {total_scanned} 个文件 · 排除 {total_excluded} 个"
        ),
    ]
    person_headers = ["剪辑", "网盘目录", "计入条数", "日均", "普通视频", *KNOWN_MARKERS, "有记录天数", "排除"]
    person_rows = []
    for p in people:
        marker_text = [str(p["markers"].get(k, 0)) for k in KNOWN_MARKERS]
        normal = p["count"] - sum(p["markers"].values())
        avg = f"{p['count'] / p['days']:.1f}" if p["days"] else "—"
        person_rows.append(
            [p["name"], p["folder"] or "—", str(p["count"]), avg, str(normal), *marker_text,
             f"{p['days']} 天", str(p["excluded"])]
        )
    elements.append(_daily_table_element(person_headers, person_rows))

    elements.append(_markdown("**二、每日计入条数**"))
    day_headers = ["日期", "星期", *[p["name"] for p in people]]
    all_days = [f"{year:04d}-{month:02d}-{d:02d}" for d in range(1, calendar.monthrange(year, month)[1] + 1)]
    # 按 people 顺序稳定取列
    ordered_ids = [eid for p in people for eid, info in by_emp.items() if info is p]
    day_rows = []
    for day in all_days:
        if day not in daily:
            continue
        weekday = WEEKDAYS[date.fromisoformat(day).weekday()]
        day_rows.append([day, weekday, *[str(daily[day].get(eid, 0)) for eid in ordered_ids]])
    for offset in range(0, max(len(day_rows), 1), 10):
        chunk = day_rows[offset : offset + 10]
        if chunk:
            elements.append(_daily_table_element(day_headers, chunk))

    return build_card(
        title=f"剪辑网盘工作量 · {year}年{month}月",
        elements=elements,
        header_template="orange",
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--month", default="2026-12", help="YYYY-MM")
    parser.add_argument("--to", required=True, help="接收人姓名")
    parser.add_argument("--db", default=str(ROOT / "backend" / "data" / "perf.db"))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    year, month = (int(x) for x in args.month.split("-"))
    card = build_summary_card(Path(args.db), year, month)
    if args.dry_run:
        print(json.dumps(card, ensure_ascii=False, indent=2))
        return 0

    conn = sqlite3.connect(args.db)
    row = conn.execute(
        "select id, feishu_open_id from employee where name = ? and feishu_open_id is not null and feishu_open_id != ''",
        (args.to,),
    ).fetchone()
    conn.close()
    if not row or not row[1]:
        print(f"未找到有飞书 open_id 的员工：{args.to}", file=sys.stderr)
        return 2

    from backend.app.core.config import settings
    from backend.app.services.feishu_client import FeishuClient

    client = FeishuClient(
        app_id=settings.feishu_app_id,
        app_secret=settings.feishu_app_secret,
        tenant_id=settings.feishu_tenant_id,
    )
    try:
        resp = client.send_card_message(row[1], card)
    finally:
        client.close()
    print("sent:", json.dumps(resp, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
