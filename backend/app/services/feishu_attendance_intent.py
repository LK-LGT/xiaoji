"""识别员工在飞书对话框里提交的「考勤异议」。

员工不一定用前端（见 2026-12-05 的反馈），很多人会直接对小绩说：
「11月1号和7号我是休息，不是缺卡」。

这里只做**规则解析**（纯函数，不碰数据库）：

- 抽出日期（支持「11月1号」「1、7、15号」「2026-11-01」）；
- 判断异议类型（休息 / 请假 / 漏打卡 / 其他）；
- 抽不出日期时返回空列表，由调用方反问一句，**不猜**。

模型兜底放在 agent-service（模型只产建议），
本模块不调用任何模型。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

#: 命中这些词才进入「考勤异议」意图。
#:
#: ⚠️ 故意**不包含**「休息」「请假」这类日常词 ——
#:    「我想休息」「下周请假」不是异议，抢走它们会让问答失灵。
#:    必须出现考勤语境词（考勤/缺卡/复核…）才认。
ATTENDANCE_KEYWORDS: tuple[str, ...] = (
    "考勤",
    "缺卡",
    "漏打卡",
    "忘打卡",
    "忘记打卡",
    "补卡",
    "未打卡",
    "没打卡",
    "异议",
    "复核",
    "核对考勤",
)

REASON_REST = "rest"
REASON_LEAVE = "leave"
REASON_MAKEUP = "makeup"
REASON_OTHER = "other"

REASON_LABELS = {
    REASON_REST: "休息",
    REASON_LEAVE: "请假",
    REASON_MAKEUP: "漏打卡 / 补卡",
    REASON_OTHER: "其他",
}

_REASON_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    # ⚠️ 顺序即优先级：「我是休息，不是缺卡」里既有「休息」也有「缺卡」，
    #    先判休息才对。
    (REASON_REST, ("休息", "调休", "没上班", "休假", "在家")),
    (REASON_LEAVE, ("请假", "病假", "事假", "年假", "婚假", "丧假", "产假")),
    (REASON_MAKEUP, ("补卡", "漏打卡", "忘打卡", "忘记打卡", "未打卡", "没打卡")),
)

_FULLWIDTH = str.maketrans("０１２３４５６７８９，．／", "0123456789,./")

_ISO_DATE = re.compile(r"(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})")
_MONTH_DAY = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[号日]?")
_DAY_LIST = re.compile(r"(\d{1,2}(?:\s*[、,，和及/]\s*\d{1,2})+)\s*[号日]")
_SINGLE_DAY = re.compile(r"(\d{1,2})\s*[号日]")

_MAX_DAYS = 31


@dataclass
class AttendanceDisputeDraft:
    """解析结果（只用于回显确认，不落库）。"""

    period: str
    days: list[int] = field(default_factory=list)
    reason: str = REASON_OTHER
    raw_text: str = ""

    @property
    def reason_label(self) -> str:
        return REASON_LABELS.get(self.reason, REASON_LABELS[REASON_OTHER])

    @property
    def day_text(self) -> str:
        if not self.days:
            return ""
        return "、".join(f"{d} 号" for d in self.days)

    def is_complete(self) -> bool:
        return bool(self.days)


def is_attendance_dispute(text: str) -> bool:
    """这句话是否在讲考勤（用于意图识别）。"""
    if not text:
        return False
    normalized = text.translate(_FULLWIDTH).strip().lower()
    return any(keyword in normalized for keyword in ATTENDANCE_KEYWORDS)


def _classify_reason(text: str) -> str:
    for reason, keywords in _REASON_KEYWORDS:
        if any(keyword in text for keyword in keywords):
            return reason
    return REASON_OTHER


def _default_period(today: date | None = None) -> tuple[int, int]:
    """默认核对期 = 上个月（月度考勤在次月初发布）。"""
    today = today or date.today()
    year, month = today.year, today.month - 1
    if month == 0:
        year, month = year - 1, 12
    return year, month


def parse_dispute(
    text: str,
    *,
    period: str | None = None,
    today: date | None = None,
) -> AttendanceDisputeDraft:
    """把员工的一句话解析成「哪几天 + 什么原因」。

    Args:
        text: 员工原文。
        period: 指定核对期（``YYYY-MM``）；不传则按文本里的月份，
            文本里也没有月份就用上个月。
        today: 方便测试注入「今天」。
    """
    normalized = (text or "").translate(_FULLWIDTH)

    default_year, default_month = _default_period(today)
    if period and re.fullmatch(r"20\d{2}-\d{2}", period):
        default_year, default_month = (int(part) for part in period.split("-"))

    year, month = default_year, default_month
    explicit_year_month = False
    days: set[int] = set()

    for match in _ISO_DATE.finditer(normalized):
        found_year, found_month, found_day = (
            int(match.group(1)),
            int(match.group(2)),
            int(match.group(3)),
        )
        if 1 <= found_month <= 12 and 1 <= found_day <= _MAX_DAYS:
            year, month = found_year, found_month
            explicit_year_month = True
            days.add(found_day)

    if not explicit_year_month:
        for match in _MONTH_DAY.finditer(normalized):
            found_month, found_day = int(match.group(1)), int(match.group(2))
            if 1 <= found_month <= 12 and 1 <= found_day <= _MAX_DAYS:
                month = found_month
                explicit_year_month = True
                days.add(found_day)

    for match in _DAY_LIST.finditer(normalized):
        for part in re.split(r"[、,，和及/]", match.group(1)):
            part = part.strip()
            if part.isdigit() and 1 <= int(part) <= _MAX_DAYS:
                days.add(int(part))

    for match in _SINGLE_DAY.finditer(normalized):
        found_day = int(match.group(1))
        if 1 <= found_day <= _MAX_DAYS:
            days.add(found_day)

    return AttendanceDisputeDraft(
        period=f"{year:04d}-{month:02d}",
        days=sorted(days),
        reason=_classify_reason(normalized),
        raw_text=(text or "").strip(),
    )


__all__ = [
    "ATTENDANCE_KEYWORDS",
    "AttendanceDisputeDraft",
    "REASON_LABELS",
    "REASON_LEAVE",
    "REASON_MAKEUP",
    "REASON_OTHER",
    "REASON_REST",
    "is_attendance_dispute",
    "parse_dispute",
]
