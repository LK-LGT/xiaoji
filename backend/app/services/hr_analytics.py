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


def _status_label(row: dict[str, Any]) -> str:
    return _text(row, "员工状态") or "未填写"


def _is_active_label(label: str) -> bool:
    return "在职" in label and "试用" not in label and label != "未填写"


def _gender_label(row: dict[str, Any]) -> str:
    gender_text = _text(row, "性别")
    if "女" in gender_text:
        return "女"
    if "男" in gender_text:
        return "男"
    return "未填写"


def _birthday_of(row: dict[str, Any]) -> date | None:
    return parse_date(_text(row, "出生日期"))


def _age_of(row: dict[str, Any], today: date) -> int | None:
    birthday = _birthday_of(row)
    if birthday is not None:
        age = _age_from_birthday(birthday, today)
        if 0 <= age <= 100:
            return age
    raw_age = _text(row, "年龄")
    if raw_age.isdigit():
        parsed_age = int(raw_age)
        if 14 <= parsed_age <= 100:
            return parsed_age
    return None


def _age_range_label(age: int | None) -> str:
    if age is None:
        return "未填写"
    if age < 25:
        return "25岁以下"
    if age <= 30:
        return "25-30岁"
    if age <= 35:
        return "31-35岁"
    if age <= 40:
        return "36-40岁"
    return "40岁以上"


def _joined_of(row: dict[str, Any]) -> date | None:
    return parse_date(_text(row, "入职日期"))


SUPPORTED_DRILLDOWN_DIMENSIONS: frozenset[str] = frozenset(
    {
        "all",
        "status",
        "active",
        "probation",
        "otherStatus",
        "gender",
        "constellation",
        "birthdayKnown",
        "birthdayMissing",
        "department",
        "departmentDetail",
        "education",
        "educationKnown",
        "educationMissing",
        "ageRange",
        "joinedLast90Days",
        "joinedThisYear",
    }
)


def employee_matches(
    row: dict[str, Any],
    dimension: str,
    value: str = "",
    *,
    today: date | None = None,
) -> bool:
    """判断一条花名册记录是否属于统计页某个可下钻的维度值。"""
    today = today or (datetime.now(UTC) + timedelta(hours=8)).date()
    value = (value or "").strip()

    if dimension == "all":
        return True
    if dimension == "status":
        return _status_label(row) == value
    if dimension == "active":
        return _is_active_label(_status_label(row))
    if dimension == "probation":
        return "试用" in _status_label(row)
    if dimension == "otherStatus":
        label = _status_label(row)
        return not _is_active_label(label) and "试用" not in label
    if dimension == "gender":
        return _gender_label(row) == value
    if dimension == "constellation":
        birthday = _birthday_of(row)
        if value == "未填写":
            return birthday is None
        if birthday is None:
            return False
        return constellation_of(birthday.month, birthday.day) == value
    if dimension == "birthdayKnown":
        return _birthday_of(row) is not None
    if dimension == "birthdayMissing":
        return _birthday_of(row) is None
    if dimension == "department":
        return _top_department(_text(row, "所属部门")) == value
    if dimension == "departmentDetail":
        return (_text(row, "所属部门") or "未填写") == value
    if dimension == "education":
        return (_text(row, "学历") or "未填写") == value
    if dimension == "educationKnown":
        return bool(_text(row, "学历"))
    if dimension == "educationMissing":
        return not _text(row, "学历")
    if dimension == "ageRange":
        return _age_range_label(_age_of(row, today)) == value
    if dimension == "joinedLast90Days":
        joined = _joined_of(row)
        if joined is None:
            return False
        days = (today - joined).days
        return 0 <= days <= 90
    if dimension == "joinedThisYear":
        joined = _joined_of(row)
        return joined is not None and joined.year == today.year
    return False


def build_employee_summary(
    row: dict[str, Any],
    record_id: str,
    *,
    today: date | None = None,
) -> dict[str, Any]:
    """返回下钻列表可展示的员工摘要（不含联系方式、证件、银行卡等敏感字段）。"""
    today = today or (datetime.now(UTC) + timedelta(hours=8)).date()
    birthday = _birthday_of(row)
    joined = _joined_of(row)
    days = (today - joined).days if joined is not None else None
    tenure = round(days / 365.25, 1) if days is not None and days >= 0 else None
    return {
        "recordId": record_id,
        "name": _text(row, "人员") or _text(row, "姓名") or "未填写",
        "position": _text(row, "岗位"),
        "department": _text(row, "所属部门") or "未填写",
        "status": _status_label(row),
        "gender": _gender_label(row),
        "birthday": birthday.isoformat() if birthday else "",
        "age": _age_of(row, today),
        "education": _text(row, "学历") or "未填写",
        "joinedAt": joined.isoformat() if joined else "",
        "tenureYears": tenure,
    }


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
        status = _status_label(row)
        status_counter[status] += 1

        gender_counter[_gender_label(row)] += 1

        dept = _text(row, "所属部门")
        top_dept_counter[_top_department(dept)] += 1
        detail_dept_counter[dept or "未填写"] += 1

        education = _text(row, "学历") or "未填写"
        edu_counter[education] += 1

        birthday = _birthday_of(row)
        if birthday is not None:
            known_birthday += 1
            zodiac = constellation_of(birthday.month, birthday.day)
            if zodiac:
                zodiac_counter[zodiac] += 1
        age = _age_of(row, today)
        if age is not None:
            ages.append(age)
        age_range_counter[_age_range_label(age)] += 1

        joined = _joined_of(row)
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
