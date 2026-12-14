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
