"""人事统计分析 —— 基于「员工在职花名册」台账记录做只读聚合。

数据来源：``hr_ledger_record`` 中 table_id = ``tbltFhKQCJMTnjQi`` 的行，
字段值是 ``hr_ledger_sync`` 归一化后的展示文本（日期为 YYYY-MM-DD）。
本模块只做聚合统计，不返回姓名、联系方式等个人明细。
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from typing import Any

#: 飞书多维表格「员工在职花名册」的 table_id。
ROSTER_TABLE_ID = "tbltFhKQCJMTnjQi"
ROSTER_TABLE_NAME = "员工在职花名册"

ZODIAC_ORDER: tuple[str, ...] = (
    "白羊座",
    "金牛座",
    "双子座",
    "巨蟹座",
    "狮子座",
    "处女座",
    "天秤座",
    "天蝎座",
    "射手座",
    "摩羯座",
    "水瓶座",
    "双鱼座",
)

_DATE_RE = re.compile(r"(\d{4})\D+(\d{1,2})\D+(\d{1,2})")
_DEPT_SPLIT_RE = re.compile(r"[-/／>＞·]")


def _text(row: dict[str, Any], key: str) -> str:
    value = row.get(key)
    if value is None:
        return ""
    return str(value).strip()


def parse_date(value: Any) -> date | None:
    """解析台账里的日期文本（兼容 ``YYYY-MM-DD`` 与带时分格式）。"""
    text = str(value or "").strip()
    if not text:
        return None
    match = _DATE_RE.search(text)
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def constellation_of(month: int, day: int) -> str | None:
    """按公历月日返回星座；非法日期返回 None。"""
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    # 每个星座的起始日期（月, 日）与名称
    boundaries: tuple[tuple[int, int, str], ...] = (
        (1, 20, "水瓶座"),
        (2, 19, "双鱼座"),
        (3, 21, "白羊座"),
        (4, 20, "金牛座"),
        (5, 21, "双子座"),
        (6, 22, "巨蟹座"),
        (7, 23, "狮子座"),
        (8, 23, "处女座"),
        (9, 23, "天秤座"),
        (10, 24, "天蝎座"),
        (11, 23, "射手座"),
        (12, 22, "摩羯座"),
    )
    result = "摩羯座"
    for b_month, b_day, name in boundaries:
        if (month, day) >= (b_month, b_day):
            result = name
        else:
            break
    return result


def _top_department(name: str) -> str:
    text = name.strip()
    if not text:
        return "未填写"
    head = _DEPT_SPLIT_RE.split(text, maxsplit=1)[0].strip()
    return head or text


def _age_from_birthday(born: date, today: date) -> int:
    years = today.year - born.year
    if (today.month, today.day) < (born.month, born.day):
        years -= 1
    return years


def _bucket_list(counter: Counter[str], *, unknown_label: str = "未填写") -> list[dict[str, Any]]:
    known = sorted(
        ((label, count) for label, count in counter.items() if label != unknown_label),
        key=lambda item: (-item[1], item[0]),
    )
    result = [{"label": label, "count": count} for label, count in known]
    if counter.get(unknown_label):
        result.append({"label": unknown_label, "count": counter[unknown_label]})
    return result


def build_hr_analytics(
    rows: list[dict[str, Any]],
    *,
    table_name: str = ROSTER_TABLE_NAME,
    last_synced_at: datetime | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """把花名册记录聚合成统计分析页所需的数据结构。"""
    today = today or (datetime.now(UTC) + timedelta(hours=8)).date()
    total = len(rows)

    status_counter: Counter[str] = Counter()
    gender_counter: Counter[str] = Counter()
    top_dept_counter: Counter[str] = Counter()
    detail_dept_counter: Counter[str] = Counter()
    edu_counter: Counter[str] = Counter()
    zodiac_counter: Counter[str] = Counter({name: 0 for name in ZODIAC_ORDER})
    age_range_counter: Counter[str] = Counter(
        {"25岁以下": 0, "25-30岁": 0, "31-35岁": 0, "36-40岁": 0, "40岁以上": 0, "未填写": 0}
    )

    ages: list[int] = []
    tenures: list[float] = []
    joined_last_90 = 0
    joined_this_year = 0
    known_birthday = 0

    for row in rows:
        status = _text(row, "员工状态") or "未填写"
        status_counter[status] += 1

        gender_text = _text(row, "性别")
        if "女" in gender_text:
            gender_counter["女"] += 1
        elif "男" in gender_text:
            gender_counter["男"] += 1
        else:
            gender_counter["未填写"] += 1

        dept = _text(row, "所属部门")
        top_dept_counter[_top_department(dept)] += 1
        detail_dept_counter[dept or "未填写"] += 1

        education = _text(row, "学历") or "未填写"
        edu_counter[education] += 1

        birthday = parse_date(_text(row, "出生日期"))
        age: int | None = None
        if birthday is not None:
            known_birthday += 1
            zodiac = constellation_of(birthday.month, birthday.day)
            if zodiac:
                zodiac_counter[zodiac] += 1
            age = _age_from_birthday(birthday, today)
            if age < 0 or age > 100:
                age = None
        if age is None:
            raw_age = _text(row, "年龄")
            if raw_age.isdigit():
                parsed_age = int(raw_age)
                if 14 <= parsed_age <= 100:
                    age = parsed_age
        if age is not None:
            ages.append(age)
            if age < 25:
                age_range_counter["25岁以下"] += 1
            elif age <= 30:
                age_range_counter["25-30岁"] += 1
            elif age <= 35:
                age_range_counter["31-35岁"] += 1
            elif age <= 40:
                age_range_counter["36-40岁"] += 1
            else:
                age_range_counter["40岁以上"] += 1
        else:
            age_range_counter["未填写"] += 1

        joined = parse_date(_text(row, "入职日期"))
        if joined is not None:
            days = (today - joined).days
            if days >= 0:
                tenures.append(days / 365.25)
                if days <= 90:
                    joined_last_90 += 1
            if joined.year == today.year:
                joined_this_year += 1

    active = sum(
        count
        for label, count in status_counter.items()
        if "在职" in label and "试用" not in label and label != "未填写"
    )
    probation = sum(count for label, count in status_counter.items() if "试用" in label)
    other_status = max(total - active - probation, 0)

    top_department_count = len([name for name in top_dept_counter if name != "未填写"])
    sub_department_count = len([name for name in detail_dept_counter if name != "未填写"])
    known_education = total - edu_counter.get("未填写", 0)

    departments = [
        {"name": name, "count": count}
        for name, count in sorted(
            top_dept_counter.items(),
            key=lambda item: (item[0] == "未填写", -item[1], item[0]),
        )
    ]
    department_details = [
        {"name": name, "count": count}
        for name, count in sorted(
            detail_dept_counter.items(),
            key=lambda item: (item[0] == "未填写", -item[1], item[0]),
        )
    ]

    return {
        "source": {
            "tableId": ROSTER_TABLE_ID,
            "tableName": table_name,
            "totalRecords": total,
            "lastSyncedAt": last_synced_at.isoformat() if last_synced_at else None,
        },
        "summary": {
            "total": total,
            "active": active,
            "probation": probation,
            "otherStatus": other_status,
            "male": gender_counter.get("男", 0),
            "female": gender_counter.get("女", 0),
            "genderUnknown": gender_counter.get("未填写", 0),
            "averageAge": round(sum(ages) / len(ages), 1) if ages else None,
            "averageTenureYears": round(sum(tenures) / len(tenures), 1) if tenures else None,
            "joinedLast90Days": joined_last_90,
            "joinedThisYear": joined_this_year,
            "topDepartmentCount": top_department_count,
            "subDepartmentCount": sub_department_count,
            "knownBirthday": known_birthday,
            "missingBirthday": total - known_birthday,
            "knownEducation": known_education,
            "missingEducation": total - known_education,
        },
        "statusDistribution": _bucket_list(status_counter),
        "genderDistribution": [
            {"label": label, "count": gender_counter.get(label, 0)}
            for label in ("男", "女", "未填写")
        ],
        "constellations": [
            {"label": name, "count": zodiac_counter.get(name, 0)} for name in ZODIAC_ORDER
        ],
        "ageRanges": [
            {"label": label, "count": age_range_counter.get(label, 0)}
            for label in ("25岁以下", "25-30岁", "31-35岁", "36-40岁", "40岁以上", "未填写")
        ],
        "educationDistribution": _bucket_list(edu_counter),
        "departments": departments,
        "departmentDetails": department_details,
    }
