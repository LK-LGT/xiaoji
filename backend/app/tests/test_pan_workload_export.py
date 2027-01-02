"""剪辑网盘工作量「剪辑成果」Excel 导出测试（版式对齐参考模板）。"""

from __future__ import annotations

from datetime import date
from io import BytesIO

from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.domain.models import Base, Department, Employee
from backend.app.domain.pan_workload_models import (
    PanAccountBinding,
    PanWorkloadDaily,
    PanWorkloadFile,
)
from backend.app.services.pan_workload_export import (
    build_editing_results_export,
    editing_results_filename,
    personal_editing_results_filename,
)


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _seed(db):
    db.add(Department(id="d1", name="短视频"))
    db.add(Employee(id="e1", name="佟瑶", position="剪辑", department_id="d1", employment_status="active"))
    db.add(Employee(id="e2", name="覃金玲", position="剪辑", department_id="d1", employment_status="active"))
    db.add(Employee(id="e3", name="巫宜珊", position="主播", department_id="d1", employment_status="active"))
    db.add(PanAccountBinding(id="b1", employee_id="e1", folder_path="/成品-小瑶", active=True))
    db.add(
        PanWorkloadDaily(
            employee_id="e1",
            business_date=date(2026, 12, 1),
            total_count=5,
            scanned_count=4,
            excluded_count=1,
            marker_breakdown={"OOTD": 1},
        )
    )
    db.add(
        PanWorkloadDaily(
            employee_id="e1",
            business_date=date(2026, 12, 2),
            total_count=1,
            scanned_count=1,
            excluded_count=0,
            marker_breakdown={},
        )
    )
    db.add_all(
        [
            PanWorkloadFile(
                fs_id=1, pan_path="/成品-小瑶/12月/a.mp4", file_name="a.mp4", employee_id="e1",
                business_date="2026-12-01", counted=True, count_weight=1, markers=[],
            ),
            PanWorkloadFile(
                fs_id=2, pan_path="/成品-小瑶/12月/b.mp4", file_name="b.mp4", employee_id="e1",
                business_date="2026-12-01", counted=True, count_weight=2, markers=["OOTD"],
            ),
            PanWorkloadFile(
                fs_id=3, pan_path="/成品-小瑶/12月/c.mp4", file_name="c.mp4", employee_id="e1",
                business_date="2026-12-01", counted=True, count_weight=2, markers=["智能体"],
            ),
            PanWorkloadFile(
                fs_id=4, pan_path="/成品-小瑶/12月/d.mp4", file_name="d.mp4", employee_id="e1",
                business_date="2026-12-02", counted=True, count_weight=1, markers=[],
            ),
            PanWorkloadFile(
                fs_id=5, pan_path="/成品-小瑶/12月/a.png", file_name="a.png", employee_id="e1",
                business_date="2026-12-01", counted=False, count_weight=0,
                exclude_reason="ext_not_allowed:png",
            ),
        ]
    )
    db.commit()


def test_filenames():
    assert editing_results_filename(2026, 12) == "短视频部-2026年12月剪辑成果.xlsx"
    assert personal_editing_results_filename("佟/瑶", 2026, 12) == "佟_瑶-2026年12月剪辑成果.xlsx"


def test_department_export_matches_template_layout():
    db = _session()
    _seed(db)
    export = build_editing_results_export(db, year=2026, month=12)
    assert export.filename == "短视频部-2026年12月剪辑成果.xlsx"
    wb = load_workbook(BytesIO(export.content))
    assert wb.sheetnames == ["12月汇总", "每日产出", "每条明细", "未计入的文件"]

    ws = wb["12月汇总"]
    assert ws["A1"].value == "短视频部 · 剪辑 2026 年 12 月成果数量"
    assert ws["A2"].value == "统计时间：2026-12-01 至 2026-12-31　　数据来源：公司网盘成品目录"
    assert [ws.cell(row=4, column=c).value for c in range(1, 9)] == [
        "姓名", "岗位", "成果条数", "OOTD", "智能体", "普通视频", "有产出天数", "日均条数",
    ]
    assert [ws.cell(row=5, column=c).value for c in range(1, 9)] == ["佟瑶", "剪辑", 6, 1, 1, 2, 2, 3]
    assert [ws.cell(row=6, column=c).value for c in range(1, 9)] == [
        "覃金玲", "剪辑", "未统计", "—", "—", "—", "—", "未绑定网盘目录",
    ]
    assert [ws.cell(row=7, column=c).value for c in range(1, 9)] == ["合计", None, 6, 1, 1, 2, 2, None]
    note_row = next(r for r in range(1, ws.max_row + 1) if ws.cell(row=r, column=1).value == "说明")
    assert ws.cell(row=note_row + 1, column=1).value.startswith("1. 怎么算的")
    assert "覃金玲" in ws.cell(row=note_row + 3, column=1).value
    assert "未绑定" not in ws.cell(row=note_row + 3, column=1).value

    ws_day = wb["每日产出"]
    assert ws_day["A1"].value == "每天产出了多少条（12 月）"
    assert [ws_day.cell(row=3, column=c).value for c in range(1, 6)] == ["日期", "星期", "佟瑶", "当天合计", "备注"]
    assert [ws_day.cell(row=4, column=c).value for c in range(1, 6)] == ["12月1日", "周二", 5, 5, None]
    assert [ws_day.cell(row=5, column=c).value for c in range(1, 6)] == ["12月2日", "周三", 1, 1, None]
    zero_day = next(r for r in range(4, ws_day.max_row) if ws_day.cell(row=r, column=1).value == "12月5日")
    assert ws_day.cell(row=zero_day, column=4).value == 0
    assert ws_day.cell(row=zero_day, column=5).value == "休息日，无产出"
    assert ws_day.cell(row=ws_day.max_row, column=1).value == "合计"
    assert [ws_day.cell(row=ws_day.max_row, column=c).value for c in (3, 4)] == [6, 6]

    ws_detail = wb["每条明细"]
    assert ws_detail["A1"].value == "每条成品的明细（只列计入的）"
    assert ws_detail.freeze_panes == "A4"
    rows = [[c.value for c in row] for row in ws_detail.iter_rows(min_row=4)]
    assert len(rows) == 4
    assert rows[0] == ["12月01日", "佟瑶", "a.mp4", 1, "普通视频（算 1 条）", None]
    assert rows[2][2:5] == ["c.mp4", 2, "智能体（算 2 条）"]
    assert rows[3] == ["12月02日", "佟瑶", "d.mp4", 1, "普通视频（算 1 条）", None]

    ws_excl = wb["未计入的文件"]
    assert ws_excl["A1"].value == "这些文件没有算条数，附上原因供核对"
    excl_rows = [[c.value for c in row] for row in ws_excl.iter_rows(min_row=4)]
    assert excl_rows == [["12月01日", "佟瑶", "a.png", "封面图片，不计入"]]


def test_personal_export_filters_to_one_person():
    db = _session()
    _seed(db)
    export = build_editing_results_export(db, year=2026, month=12, employee_ids=["e1"])
    assert export.filename == "佟瑶-2026年12月剪辑成果.xlsx"
    wb = load_workbook(BytesIO(export.content))
    ws = wb["12月汇总"]
    assert ws["A5"].value == "佟瑶" and ws["A6"].value == "合计"
    assert "未绑定" not in (ws.cell(row=ws.max_row, column=1).value or "")
    ws_day = wb["每日产出"]
    assert [ws_day.cell(row=3, column=c).value for c in range(1, 6)] == ["日期", "星期", "佟瑶", "当天合计", "备注"]


def test_editing_results_template_is_locked_snapshot():
    """版式锁定（docs/36-剪辑成果Excel模板-锁定版-20270102.md）。

    修改任何一项都意味着模板变更：需业务确认后同步更新锁定版文档与本快照。
    """
    db = _session()
    _seed(db)
    wb = load_workbook(BytesIO(build_editing_results_export(db, year=2026, month=12).content))

    # Sheet 名称与顺序
    assert wb.sheetnames == ["12月汇总", "每日产出", "每条明细", "未计入的文件"]

    # Sheet1 12月汇总
    ws = wb["12月汇总"]
    assert ws["A1"].value == "短视频部 · 剪辑 2026 年 12 月成果数量"
    assert ws["A1"].font.sz == 15 and ws["A1"].font.b is True
    assert ws["A2"].value == "统计时间：2026-12-01 至 2026-12-31　　数据来源：公司网盘成品目录"
    assert ws["A2"].font.color.rgb.endswith("595959")
    assert [ws.cell(row=4, column=c).value for c in range(1, 9)] == [
        "姓名", "岗位", "成果条数", "OOTD", "智能体", "普通视频", "有产出天数", "日均条数",
    ]
    head = ws.cell(row=4, column=1)
    assert head.font.b is True and head.font.color.rgb.endswith("FFFFFF")
    assert head.fill.fill_type == "solid" and head.fill.fgColor.rgb.endswith("2F5597")
    assert head.alignment.horizontal == "center" and ws.row_dimensions[4].height == 26
    assert {k: round(v.width, 1) for k, v in ws.column_dimensions.items() if v.width} == {
        "A": 12.0, "B": 10.0, "C": 12.0, "D": 10.0, "E": 10.0, "F": 12.0, "G": 13.0, "H": 12.0,
    }
    assert ws["A5"].alignment.horizontal == "left"
    assert ws.cell(row=5, column=2).alignment.horizontal == "center"
    notes = [ws.cell(row=r, column=1).value for r in range(8, 13)]
    assert notes == [
        None,
        "说明",
        "1. 怎么算的：普通视频 1 个算 1 条；OOTD 和智能体每个算 2 条。",
        "2. 什么不算：封面图片（png）、返工片、废片、副本不算。",
        "3. 覃金玲：还没有指定她的网盘成品目录，本月暂未统计，不等于没有产出。",
    ]
    assert (ws.cell(row=13, column=1).value or "").startswith("4. 有产出天数")

    # Sheet2 每日产出
    ws_day = wb["每日产出"]
    assert ws_day["A1"].value == "每天产出了多少条（12 月）"
    assert [ws_day.cell(row=3, column=c).value for c in range(1, 6)] == ["日期", "星期", "佟瑶", "当天合计", "备注"]
    assert {k: round(v.width, 1) for k, v in ws_day.column_dimensions.items() if v.width} == {
        "A": 12.0, "B": 8.0, "C": 10.0, "D": 11.0, "E": 26.0,
    }
    # 31 天逐日 + 合计行
    assert ws_day.cell(row=4, column=1).value == "12月1日" and ws_day.cell(row=4, column=2).value == "周二"
    assert ws_day.cell(row=34, column=1).value == "12月31日" and ws_day.cell(row=34, column=2).value == "周四"
    assert ws_day.cell(row=35, column=1).value == "合计"
    zero = ws_day.cell(row=8, column=1)  # 12月5日 周六
    assert zero.value == "12月5日"
    assert ws_day.cell(row=8, column=5).value == "休息日，无产出"
    assert zero.fill.fill_type == "solid" and zero.fill.fgColor.rgb.endswith("F2F2F2")
    assert ws_day.cell(row=9, column=5).value == "休息日，无产出"  # 12月6日 周日
    assert ws_day.cell(row=10, column=5).value == "无人产出"  # 12月7日 周一

    # Sheet3 每条明细
    ws_detail = wb["每条明细"]
    assert ws_detail["A1"].value == "每条成品的明细（只列计入的）"
    assert [ws_detail.cell(row=3, column=c).value for c in range(1, 7)] == [
        "日期", "姓名", "视频文件名", "算几条", "类型", "备注",
    ]
    assert ws_detail.freeze_panes == "A4"
    assert ws_detail.auto_filter.ref == "A3:F7"
    assert {k: round(v.width, 1) for k, v in ws_detail.column_dimensions.items() if v.width} == {
        "A": 12.0, "B": 10.0, "C": 60.0, "D": 9.0, "E": 22.0, "F": 34.0,
    }
    assert ws_detail["C4"].alignment.horizontal == "left"
    assert ws_detail["A4"].alignment.horizontal == "center"
    assert [ws_detail.cell(row=4, column=c).value for c in range(1, 7)] == [
        "12月01日", "佟瑶", "a.mp4", 1, "普通视频（算 1 条）", None,
    ]
    assert [ws_detail.cell(row=5, column=c).value for c in (3, 4, 5)] == ["b.mp4", 2, "OOTD（算 2 条）"]

    # Sheet4 未计入的文件
    ws_excl = wb["未计入的文件"]
    assert ws_excl["A1"].value == "这些文件没有算条数，附上原因供核对"
    assert [ws_excl.cell(row=3, column=c).value for c in range(1, 5)] == [
        "日期", "姓名", "文件名", "不计入原因",
    ]
    assert ws_excl.freeze_panes == "A4"
    assert ws_excl.auto_filter.ref == "A3:D4"
    assert {k: round(v.width, 1) for k, v in ws_excl.column_dimensions.items() if v.width} == {
        "A": 12.0, "B": 10.0, "C": 60.0, "D": 30.0,
    }
    assert [ws_excl.cell(row=4, column=c).value for c in range(1, 5)] == [
        "12月01日", "佟瑶", "a.png", "封面图片，不计入",
    ]
