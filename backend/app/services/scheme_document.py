"""Lossless business-document import; no inferred arithmetic or invented standards."""

from __future__ import annotations

import hashlib
import io
import re
import xml.etree.ElementTree as ET
import zipfile

from openpyxl import load_workbook


def _normalize_header(text: object) -> str:
    """表头归一：去空白/换行、统一括号、去掉单位后缀（如“分数值（分）”）。"""
    value = re.sub(r"\s+", "", str(text)).translate(str.maketrans("（）", "()"))
    return re.sub(r"\((?:分|分数|分值)\)$", "", value)


_METRIC_HEADERS = (
    "考核指标",
    "指标名称",
    "考核项目",
    "考核项",
    "具体指标",
    "项目名称",
    "指标项",
    "KPI指标",
    "指标",
    "考核内容",
)
_GROUP_HEADERS = (
    "KPI指标",
    "考核维度",
    "指标维度",
    "指标类别",
    "考核类别",
    "维度",
    "类别",
    "模块",
)
_POINTS_HEADERS = (
    "满分",
    "分值",
    "标准分",
    "指标分值",
    "标准分值",
    "分数值",
    "权重",
    "得分",
    "分数",
)
_DESCRIPTION_HEADERS = (
    "评分标准",
    "评分说明",
    "考核标准",
    "评价标准",
    "评分细则",
    "评分规则",
    "评分依据",
    "指标定义",
    "指标说明",
)
_TARGET_HEADERS = ("达标线 / 目标", "达标线/目标", "考核目标", "目标值", "目标", "达标线")
_STANDARD_MARKERS = ("指标编码", "方案编码", "字段编码")
_ADJUSTMENT_MARKERS = ("加分项", "扣分项", "减分项", "问责项")
_METRIC_ALIASES = tuple(_normalize_header(name) for name in _METRIC_HEADERS)
_GROUP_ALIASES = {_normalize_header(name) for name in _GROUP_HEADERS}
_POINTS_ALIASES = {_normalize_header(name) for name in _POINTS_HEADERS}
_DESCRIPTION_ALIASES = tuple(_normalize_header(name) for name in _DESCRIPTION_HEADERS)
_SKIP_NAMES = {
    "合计",
    "总计",
    "小计",
    "明细合计",
    "总分",
    "加减分项",
    "加减分",
    "绩效得分",
    "绩效金额",
    "本人签名",
    "被考核人签字",
    "直属上司签字",
}


def _default_grade_rules() -> list[dict]:
    return [
        {
            "level": "A（优秀）",
            "condition": "90-100",
            "description": "公司默认等级：90-100 为 A（优秀）",
            "source": "系统默认",
        },
        {
            "level": "B（良好）",
            "condition": "80-89",
            "description": "公司默认等级：80-89 为 B（良好）",
            "source": "系统默认",
        },
        {
            "level": "C（合格）",
            "condition": "70-79",
            "description": "公司默认等级：70-79 为 C（合格）",
            "source": "系统默认",
        },
        {
            "level": "D（待改进）",
            "condition": "60-69",
            "description": "公司默认等级：60-69 为 D（待改进）",
            "source": "系统默认",
        },
    ]


def _cell(row: list[str], index: int | None) -> str:
    if index is None or index >= len(row):
        return ""
    return str(row[index]).strip()


def _pick_column(header: list[str], names: tuple[str, ...], *, contains: bool = False) -> int | None:
    """按别名优先级找列，避免“指标说明”抢在“评分标准”前面。"""
    for name in names:
        target = _normalize_header(name)
        for index, cell in enumerate(header):
            text = _normalize_header(cell)
            if not text:
                continue
            if (contains and target in text) or (not contains and text == target):
                return index
    return None


def _pick_metric_column(
    header: list[str], rows: list[list[str]], index: int, points_col: int | None
) -> int | None:
    """多个指标含义列并存时，选真正逐行填写且带分值的列。

    HR 业务表常见：“KPI指标”是合并分组（关键业绩指标/日常作业规范行为），
    真正的逐行指标名在“考核内容”列。
    """
    candidates: list[tuple[int, int]] = []
    for priority, alias in enumerate(_METRIC_ALIASES):
        for col, cell in enumerate(header):
            if _normalize_header(cell) == alias and col not in {c for _, c in candidates}:
                candidates.append((priority, col))
    if not candidates:
        return None
    if len(candidates) == 1 or points_col is None:
        return candidates[0][1]

    def scored_rows(col: int) -> int:
        count = 0
        for row in rows[index + 1 :]:
            raw_points = _cell(row, points_col)
            if _cell(row, col) and re.fullmatch(r"(\d+(?:\.\d+)?)\s*分?", raw_points):
                count += 1
        return count

    return max(candidates, key=lambda item: (scored_rows(item[1]), -item[0]))[1]


def _group_columns(
    header: list[str], rows: list[list[str]], index: int, metric_col: int
) -> list[int]:
    """分组/维度列：非指标列的分组表头，以及夹在分组列和指标列之间的空白表头列。"""
    columns = [
        col
        for col, cell in enumerate(header)
        if col != metric_col and _normalize_header(cell) in _GROUP_ALIASES
    ]
    if columns:
        last = max(columns)
        upper = metric_col if metric_col > last else len(header)
        for col in range(last + 1, upper):
            if not _normalize_header(header[col]) and any(
                _cell(row, col) for row in rows[index + 1 :]
            ):
                columns.append(col)
    return sorted(set(columns))


def _description_columns(header: list[str]) -> list[int]:
    columns: list[int] = []
    for alias in _DESCRIPTION_ALIASES:
        for col, cell in enumerate(header):
            if alias and alias in _normalize_header(cell) and col not in columns:
                columns.append(col)
    return sorted(columns)


def _row_description(row: list[str], columns: list[int], header: list[str]) -> str:
    parts = [(col, _cell(row, col)) for col in columns if _cell(row, col)]
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0][1]
    return "；".join(f"{str(header[col]).strip()}：{value}" for col, value in parts)


def _valid_person_name(candidate: str) -> bool:
    candidate = candidate.strip()
    if candidate in {"岗位", "部门", "姓名", "被考核人", "部门/岗位"}:
        return False
    return bool(re.fullmatch(r"[一-龥]{2,4}", candidate))


def _find_person_name(blocks: list[dict]) -> str:
    for block in blocks:
        text = str(block.get("text", "")).strip()
        if text:
            match = re.search(r"姓名\s*[:：]\s*([^\s，,；;：:]{1,20})", text)
            if match and _valid_person_name(match.group(1)):
                return match.group(1)
            match = re.search(r"[（(]([^）)]{1,20})[）)]", text)
            if match and "考核" in text and _valid_person_name(match.group(1)):
                return match.group(1)
        for row in block.get("rows", []):
            for cell in row:
                value = str(cell).strip()
                match = re.search(r"姓名\s*[:：]\s*([^\s，,；;：:]{1,20})", value)
                if match and _valid_person_name(match.group(1)):
                    return match.group(1)
            first = str(row[0]).strip() if row else ""
            match = re.search(r"[（(]([^）)]{1,20})[）)]", first)
            if match and "考核" in first and _valid_person_name(match.group(1)):
                return match.group(1)
    return ""


def _looks_like_heading(text: str) -> bool:
    if re.match(r"^[一二三四五六七八九十]+、", text):
        return True
    if re.match(r"^[（(][一二三四五六七八九十]+[）)]", text):
        return True
    if re.search(r"[（(]\d+\s*分[）)]$", text) and len(text) <= 30:
        return True
    return bool(re.match(r"^\d+(\.\d+)?\s*[、.．]?\s*\S", text))


def _append_paired_metrics(
    header: list[str],
    rows: list[list[str]],
    index: int,
    block_source: str,
    dimension: str,
    metrics: list[dict],
) -> None:
    """提取“指标|得分|说明|指标|得分|说明”并排的评分矩阵。"""
    pairs = [
        (i, i + 1)
        for i in range(len(header) - 1)
        if _normalize_header(header[i + 1]) in _POINTS_ALIASES
        and _normalize_header(header[i]) not in _POINTS_ALIASES
    ]
    if len(pairs) < 2:
        return
    generic_names = {"指标", "考核项", "项目", "项目名称", "考核内容", "指标名称"}
    for metric_idx, points_idx in pairs:
        name = str(header[metric_idx]).strip()
        if name in generic_names:
            name = next(
                (
                    _cell(row, metric_idx)
                    for row in rows[index + 1 :]
                    if _cell(row, metric_idx)
                    and not any(
                        token in _cell(row, metric_idx)
                        for token in ("合计", "总计", "小计")
                    )
                ),
                "",
            )
        if not name or any(m["name"] == name for m in metrics):
            continue
        point_values = []
        description_parts = []
        for row in rows[index + 1 :]:
            if any(
                token in _cell(row, 0) for token in ("合计", "总计", "小计")
            ):
                continue
            raw_points = _cell(row, points_idx)
            numbers = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", raw_points)]
            if numbers:
                point_values.append(max(numbers))
            cells = [_cell(row, i) for i in range(len(header)) if _cell(row, i)]
            if cells:
                description_parts.append(" / ".join(cells))
        if not point_values:
            continue
        points = max(point_values)
        metrics.append(
            {
                "code": f"KPI_{len(metrics) + 1}",
                "name": name,
                "type": "narrative",
                "weight": points,
                "max_score": points,
                "scoring_method": "manager_review",
                "scoring_description": "；".join(description_parts) or "按原文标准评定",
                "dimension": dimension,
                "source": f"{block_source}第{index + 1}行（双列评分表）",
                "rules": [],
            }
        )


def extract_blocks(content: bytes, filename: str) -> list[dict]:
    from .scheme_service import fail

    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(f.file_size for f in archive.infolist()) > 50 * 1024 * 1024:
                fail("文档解压后超过50MB限制")
            if filename.lower().endswith(".docx"):
                root = ET.fromstring(archive.read("word/document.xml"))
                ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}

                def text(node):
                    return "".join(t.text or "" for t in node.findall(".//w:t", ns))

                body = root.find("w:body", ns)
                blocks = []
                for index, element in enumerate(body if body is not None else [], 1):
                    if element.tag.endswith("}p"):
                        blocks.append({"source": f"正文段落{index}", "text": text(element)})
                    elif element.tag.endswith("}tbl"):
                        blocks.append(
                            {
                                "source": f"正文表格{index}",
                                "rows": [
                                    [text(cell) for cell in row.findall("w:tc", ns)]
                                    for row in element.findall("w:tr", ns)
                                ],
                            }
                        )
                return blocks
        # 读缓存值：业务表里的“合计/占比”大多是公式，整份拒绝会让正常表无法导入。
        # 原始文件仍随批次保存，审计时可按需回读公式。
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_links=False)
        try:
            blocks = []
            for ws in wb.worksheets:
                # Excel 整表格式常把 used range 标成 XFD（16384 列），按真实单元格读取并裁掉行尾空列。
                ws.reset_dimensions()
                rows = []
                for row in ws.iter_rows():
                    if len(rows) >= 5000:
                        fail("每张工作表最多5000行")
                    values = []
                    for cell in row:
                        value = cell.value
                        if isinstance(value, (float, int)) and "%" in cell.number_format:
                            value = f"{value * 100:g}%"
                        values.append(str(value) if value is not None else "")
                    while values and not values[-1]:
                        values.pop()
                    rows.append(values)
                blocks.append({"source": ws.title, "rows": rows})
            return blocks
        finally:
            wb.close()
    except (zipfile.BadZipFile, KeyError, ET.ParseError, OSError, ValueError):
        fail("无法读取文档，请使用有效的docx或xlsx文件")


def _append_grade_rules(
    header: list[str], rows: list[list[str]], index: int, source: str, grades: list[dict]
) -> None:
    if (
        any("等级" in str(cell) for cell in header)
        and any("总分区间" in str(cell) or "分数区间" in str(cell) for cell in header)
    ):
        level_col = _pick_column(header, ("等级",), contains=True)
        range_col = _pick_column(header, ("总分区间", "分数区间", "区间"), contains=True)
        for row_no, row in enumerate(rows[index + 1 :], index + 2):
            level = _cell(row, level_col)
            if not level:
                continue
            condition = _cell(row, range_col)
            description = "；".join(
                f"{header[i]}：{_cell(row, i)}"
                for i in range(len(header))
                if i not in (level_col, range_col) and _cell(row, i)
            )
            if any(g["level"] == level and g["condition"] == condition for g in grades):
                continue
            grades.append(
                {
                    "level": level,
                    "condition": condition,
                    "description": description,
                    "source": f"{source}第{row_no}行",
                }
            )
        return
    # 横排等级表：下一行是「每月总分」区间，再往下是「绩效」等结果应用。
    normalized = [_normalize_header(cell) for cell in header]
    level_label_col = next(
        (i for i, text in enumerate(normalized) if text in ("等级", "等级/级别")), None
    )
    if level_label_col is None or index + 1 >= len(rows):
        return
    condition_row = rows[index + 1]
    label_text = "".join(_normalize_header(c) for c in condition_row[: level_label_col + 1])
    if not any(token in label_text for token in ("总分", "分数区间", "得分区间")):
        return
    level_cols = [
        col
        for col in range(level_label_col + 1, len(header))
        if _cell(header, col) and col < len(condition_row) and _cell(condition_row, col)
    ]
    if len(level_cols) < 2:
        return
    descriptions: dict[int, list[str]] = {col: [] for col in level_cols}
    for row in rows[index + 2 : index + 5]:
        label = next((_cell(row, col) for col in range(level_label_col + 1) if _cell(row, col)), "")
        values = {col: _cell(row, col) for col in level_cols}
        if not label or not any(values.values()):
            break
        if any(token in label for token in ("签名", "签字", "确认", "日期")):
            break
        for col, value in values.items():
            if value:
                descriptions[col].append(f"{label}：{value}")
    for col in level_cols:
        level = _cell(header, col)
        condition = _cell(condition_row, col)
        if any(g["level"] == level and g["condition"] == condition for g in grades):
            continue
        grades.append(
            {
                "level": level,
                "condition": condition,
                "description": "；".join(descriptions[col]),
                "source": f"{source}第{index + 1}行",
            }
        )


def _append_adjustments(
    header: list[str],
    rows: list[list[str]],
    index: int,
    source: str,
    adjustments: list[dict],
) -> None:
    if any("加减分" in str(cell) for cell in header):
        for row in rows[index + 1 :]:
            if any(str(cell).strip() for cell in row):
                adjustments.append({"source": source, "cells": row})
        return
    # 单行式条款：如 B 列写「问责项」「加分项」，同行给出情形与扣/加分值。
    if any(
        marker in _normalize_header(cell) for cell in header[:3] for marker in _ADJUSTMENT_MARKERS
    ):
        cells = [str(cell).strip() for cell in header if str(cell).strip()]
        if len(cells) > 1:
            adjustments.append({"source": source, "cells": cells})


def _parse_blocks(
    blocks: list[dict], content: bytes, filename: str, defaults: dict
) -> dict | None:
    """Recognize scored tables in one block set; retain unsupported content verbatim."""
    metrics, grades, adjustments, issues = [], [], [], []
    appendix = False
    heading = ""
    for block in blocks:
        if "text" in block:
            text = block["text"].strip()
            if text and _looks_like_heading(text):
                heading = text
            if "附录" in text or "附件" in text:
                appendix = True
            continue
        rows = block.get("rows", [])
        for index, header in enumerate(rows):
            filled = [str(cell).strip() for cell in header if str(cell).strip()]
            if len(filled) == 1 and _looks_like_heading(filled[0]):
                heading = filled[0]
                continue
            if any(
                marker in str(cell)
                for cell in header
                for marker in _STANDARD_MARKERS
            ):
                continue
            _append_grade_rules(header, rows, index, block["source"], grades)
            _append_adjustments(header, rows, index, block["source"], adjustments)
            points_col = _pick_column(header, _POINTS_HEADERS)
            metric_col = _pick_metric_column(header, rows, index, points_col)
            description_cols = _description_columns(header)
            target_col = _pick_column(header, _TARGET_HEADERS)
            if metric_col is None or points_col is None:
                _append_paired_metrics(
                    header, rows, index, block["source"], heading, metrics
                )
                continue
            group_cols = _group_columns(header, rows, index, metric_col)
            group_fill: dict[int, str] = {}
            dimension = heading
            for row_no, row in enumerate(rows[index + 1 :], index + 2):
                if not any(str(cell).strip() for cell in row):
                    group_fill.clear()
                    continue
                for col in group_cols:
                    if _cell(row, col):
                        group_fill[col] = _cell(row, col)
                name = re.sub(r"\s+", " ", _cell(row, metric_col)).strip()
                raw_points = _cell(row, points_col)
                if name in ("姓名", "被考核人", "绩效得分", "绩效金额", "本人签名"):
                    break
                if not name or name in _SKIP_NAMES:
                    continue
                if any(token in name for token in ("合计", "总计", "小计", "签字", "绩效得分")):
                    continue
                if re.fullmatch(r"\d+(?:\.\d+)?", name):
                    continue
                if group_cols:
                    parts = [group_fill.get(col, "") for col in group_cols]
                    dimension = " / ".join(part for part in parts if part) or heading
                else:
                    first = _cell(row, 0)
                    if (
                        first
                        and first != name
                        and not re.fullmatch(r"\d+(?:\.\d+)?", first)
                        and any(
                            token in first
                            for token in (
                                "分", "维度", "KPI", "综合", "关键", "一、", "二、", "三、", "四、", "五、",
                            )
                        )
                    ):
                        dimension = first
                match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*分?", raw_points)
                if not match:
                    continue
                points = float(match[1])
                source = f"{block['source']}第{row_no}行"
                existing = next((m for m in metrics if m["name"] == name), None)
                if existing:
                    if existing["max_score"] != points:
                        issues.append(
                            f"{name}：正文为{existing['max_score']:g}分，{source}为{points:g}分。"
                            "当前以首次完整评分标准为依据，发布前须核对并确认。"
                        )
                    continue
                if appendix:
                    continue
                description = _row_description(row, description_cols, header)
                if not description:
                    target = _cell(row, target_col)
                    description = f"按原文目标：{target}" if target else "按原文标准评定"
                    issues.append(f"{source}：{name}缺少评分说明，发布前须补充并确认。")
                metrics.append(
                    {
                        "code": f"KPI_{len(metrics) + 1}",
                        "name": name,
                        "type": "narrative",
                        "weight": points,
                        "max_score": points,
                        "scoring_method": "manager_review",
                        "scoring_description": description,
                        "dimension": dimension,
                        "source": source,
                        "rules": [],
                    }
                )
            _append_paired_metrics(header, rows, index, block["source"], dimension, metrics)
    if not metrics:
        return None
    total = sum(m["max_score"] for m in metrics)
    if abs(total - 100) > 1e-9:
        issues.append(
            f"指标合计 {total:g} 分，不是100分；发布前须核对分值/权重，系统不会自动归一化。"
        )
    if grades:
        issues.append(
            "等级按原文保留，未自动补齐边界或转换自然语言；主管须结合实际总分填写等级及判定依据。"
        )
    else:
        issues.append("未识别到等级及总分区间，请在原文中核对并配置等级后发布。")
    if adjustments:
        issues.append("识别到加减分条款，请核对加减分上下限；系统不从自然语言猜测封顶值。")
    return {
        "code": defaults.get("scheme_code") or "DOC_" + hashlib.sha256(content).hexdigest()[:12],
        "name": defaults.get("scheme_name") or filename.rsplit(".", 1)[0],
        "output_mode": "narrative",
        "scoring_mode": "direct_points",
        "binding": {
            key: defaults.get(key, "")
            for key in (
                "department_id",
                "position",
                "period_type",
                "effective_from",
                "effective_to",
            )
        },
        "metrics": metrics,
        "grades": [],
        "fields": [],
        "document": {
            "blocks": blocks,
            "grade_rules": grades,
            "adjustment_rules": adjustments,
            "issues": list(dict.fromkeys(issues)),
            "review_confirmed": False,
            "review_note": "",
            "adjustment_min": 0,
            "adjustment_max": 0,
            "grading_mode": "manager_confirmed",
            "base_score": sum(m["max_score"] for m in metrics),
            "person_name": _find_person_name(blocks),
        },
    }


def ensure_default_grades(payload: dict) -> dict:
    """手工导入时补公司默认等级；自动同步仍保持“无等级不发布”。"""
    document = payload.setdefault("document", {})
    if document.get("grade_rules"):
        return payload
    document["grade_rules"] = _default_grade_rules()
    document.setdefault("issues", []).append(
        "原文未提供等级及总分区间，已按公司默认 A/B/C/D（90/80/70/60）生成，请核对后确认。"
    )
    return payload


def parse_documents(content: bytes, filename: str, defaults: dict) -> list[dict]:
    """一份工作簿里多个岗位工作表时，按工作表拆成多套方案。"""
    blocks = extract_blocks(content, filename)
    if filename.lower().endswith(".docx"):
        payload = _parse_blocks(blocks, content, filename, defaults)
        return [payload] if payload else []
    groups: dict[str, list[dict]] = {}
    for block in blocks:
        if "rows" in block:
            groups.setdefault(block["source"], []).append(block)
    metric_groups = []
    for name, group in groups.items():
        payload = _parse_blocks(group, content, filename, defaults)
        if payload:
            metric_groups.append((name, payload))
    shared_sheets = {b["source"] for b in blocks if "rows" in b} & {
        "等级",
        "等级规则",
        "评分区间",
        "加减分",
        "表单字段",
        "指标明细",
    }
    separates_roles = (
        len(metric_groups) >= 2
        and not shared_sheets
        and all(
            sum(m["max_score"] for m in payload["metrics"]) >= 80
            for _, payload in metric_groups
        )
    )
    if not separates_roles:
        payload = _parse_blocks(blocks, content, filename, defaults)
        return [payload] if payload else []
    payloads = []
    for name, payload in metric_groups:
        payload["name"] = f"{payload['name']} - {name}"
        suffix = hashlib.sha256(name.encode("utf-8")).hexdigest()[:6]
        payload["code"] = f"{payload['code']}_{suffix}"
        payload["document"]["sheet"] = name
        payloads.append(payload)
    return payloads


def parse_document(content: bytes, filename: str, defaults: dict) -> dict | None:
    """兼容旧调用：多工作表时返回第一套；新导入请用 ``parse_documents``。"""
    payloads = parse_documents(content, filename, defaults)
    return payloads[0] if payloads else None
