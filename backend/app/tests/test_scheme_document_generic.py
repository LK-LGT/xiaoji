"""任意业务考核表的通用解析（2026-12-11）。"""
from __future__ import annotations

import io

from openpyxl import Workbook

from backend.app.services.scheme_document import (
    ensure_default_grades,
    parse_document,
    parse_documents,
)


def _workbook(sheets: dict[str, list[list[str]]]) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_business_style_table_with_dimensions():
    content = _workbook(
        {
            "考核表": [
                ["一、交付数量（60分）"],
                ["考核项", "满分", "评分规则"],
                ["成片数", "30分", "按完成率折算"],
                ["素材数", "30分", "按完成率折算"],
                ["二、内容质量（40分）"],
                ["考核项", "满分", "评分规则"],
                ["完播率", "40分", "按目标达成率"],
            ]
        }
    )
    payload = parse_document(content, "业务考核表.xlsx", {})
    assert payload is not None
    assert [m["max_score"] for m in payload["metrics"]] == [30, 30, 40]
    assert payload["metrics"][0]["dimension"] == "一、交付数量（60分）"


def test_paired_score_matrix():
    content = _workbook(
        {
            "考核表": [
                ["指标", "得分", "说明", "指标", "得分", "说明"],
                ["月有效成片数", "30", "按完成率", "周交付素材", "10", "按周统计"],
                ["合计", "40", "", "", "", ""],
            ]
        }
    )
    payload = parse_document(content, "双列评分表.xlsx", {})
    assert payload is not None
    assert {m["name"] for m in payload["metrics"]} == {"月有效成片数", "周交付素材"}
    assert sum(m["max_score"] for m in payload["metrics"]) == 40
    assert any("不是100分" in issue for issue in payload["document"]["issues"])


def test_role_sheets_split_but_shared_grade_sheets_do_not():
    role_workbook = _workbook(
        {
            "财务主管": [["具体指标", "指标分值", "指标定义"], ["报表", "100", "按时出具"]],
            "会计": [["具体指标", "指标分值", "指标定义"], ["对账", "100", "账实相符"]],
        }
    )
    assert len(parse_documents(role_workbook, "财务.xlsx", {})) == 2

    shared_workbook = _workbook(
        {
            "交付": [["考核项", "满分", "评分规则"], ["成片", "60分", "按量"]],
            "协作": [["考核项", "满分", "评分规则"], ["配合", "40分", "按评价"]],
            "等级": [["等级", "总分区间", "结果应用"], ["A", "80-100", "合格"]],
        }
    )
    payloads = parse_documents(shared_workbook, "业务.xlsx", {})
    assert len(payloads) == 1
    assert len(payloads[0]["metrics"]) == 2
    assert len(payloads[0]["document"]["grade_rules"]) == 1


def test_missing_grades_only_defaulted_for_manual_preview():
    content = _workbook(
        {"考核表": [["考核项", "满分", "评分规则"], ["成片", "100分", "按量"]]}
    )
    payload = parse_document(content, "无等级.xlsx", {})
    assert payload is not None
    assert payload["document"]["grade_rules"] == []
    assert any("未识别到等级" in issue for issue in payload["document"]["issues"])
    ensure_default_grades(payload)
    assert len(payload["document"]["grade_rules"]) == 4
    assert any("公司默认" in issue for issue in payload["document"]["issues"])


def _hr_workbook() -> bytes:
    """HR 业务考核表（2026-12-19 行政专员.xlsx 结构）：合并分组列 + 分数值（分）+ 横排等级。"""
    wb = Workbook()
    ws = wb.active
    ws.title = "行政专员"
    ws.append(["行政岗位绩效考核表"])
    ws.append([])
    ws.append([
        "序号", "KPI指标", "", "考核内容", "考核标准", "评分规则", "数据来源",
        "分数值（分）", "完成情况说明（必填）", "自评得分", "上级评分",
    ])
    ws.append(["1", "关键业绩指标\n", "招聘", "月负责岗位的招聘邀约率", "每日邀约量", "按邀约比例折算", "每月邀约表", "10"])
    ws.append(["2", None, None, "每日邀约候选人的到场跟踪", "到面率不低于70%", "按到面比例折算", "每月邀约表", "10"])
    ws.append(["4", None, "行政", "劳动关系", "每月考勤整理", "按完成度评分", "上级/业务部门", "40"])
    ws.append(["5", "日常作业规范行为", None, "日常工作", "前台卫生维护", "按检查结果评分", "上级/业务部门", "40"])
    ws.append([])
    ws.append(["-", "问责项", "", "-", "严重工作失误", "扣5-10分／次", "上级、被考核人"])
    ws.append(["-", "加分项", "", "-", "建言献策被采纳", "加5-10分/次", "上级、被考核人"])
    ws.append(["合计", None, None, None, None, None, None, "100", "0", "0"])
    ws.append([])
    ws.append([None, "等级", None, "S级别", "A级", "B级", "C级"])
    ws.append([None, "每月总分", None, "100以上", "80-100", "80以下", "59分以下"])
    ws.append([None, "绩效", None, "全额+奖金包", "全额", "按得分比例", "按得分比例"])
    ws.merge_cells("B4:B6")
    ws.merge_cells("C4:C5")
    ws.merge_cells("C6:C7")
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_hr_kpi_sheet_with_merged_groups_score_unit_and_horizontal_grades():
    payload = parse_document(_hr_workbook(), "行政专员.xlsx", {})
    assert payload is not None
    assert [m["name"] for m in payload["metrics"]] == [
        "月负责岗位的招聘邀约率",
        "每日邀约候选人的到场跟踪",
        "劳动关系",
        "日常工作",
    ]
    assert [m["max_score"] for m in payload["metrics"]] == [10, 10, 40, 40]
    assert payload["metrics"][0]["dimension"] == "关键业绩指标 / 招聘"
    assert payload["metrics"][1]["dimension"] == "关键业绩指标 / 招聘"
    assert payload["metrics"][2]["dimension"] == "关键业绩指标 / 行政"
    assert payload["metrics"][3]["dimension"] == "日常作业规范行为 / 行政"
    assert "按邀约比例折算" in payload["metrics"][0]["scoring_description"]
    assert "每日邀约量" in payload["metrics"][0]["scoring_description"]
    assert not any("不是100分" in issue for issue in payload["document"]["issues"])
    assert [(g["level"], g["condition"]) for g in payload["document"]["grade_rules"]] == [
        ("S级别", "100以上"),
        ("A级", "80-100"),
        ("B级", "80以下"),
        ("C级", "59分以下"),
    ]
    assert "按得分比例" in payload["document"]["grade_rules"][2]["description"]
    assert len(payload["document"]["adjustment_rules"]) == 2
