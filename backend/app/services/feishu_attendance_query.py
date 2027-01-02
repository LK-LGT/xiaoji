"""飞书端「查员工考勤」——**只读**查询（2026-12-27）。

林雅静在微信里问：「机器人可以帮我加个调取员工考勤的信息吗」。
HR / 主管直接在飞书对小绩说一句就能看到某位员工的：

- 月度汇总（正常 / 迟到 / 早退 / 缺卡 / 旷工 / 请假 / 免打卡 / 休息）；
- 异常日期明细（逐天列出，不截断）。

口径与前端「考勤明细」完全一致：
- 可见范围复用 ``attendance_visibility``（HR/管理员看全员；主管看汇报线；
  部门负责人看所管部门；普通员工只看本人）——**看不到的员工与不存在的员工
  返回同一句话**，不泄露存在性；
- 判定复用 ``attendance_period_notice.build_employee_period``（规则引擎 /
  无排班旧口径 / 请假标签都走同一套）；
- 考勤数据只作参考，**不参与算分**，也不写任何业务数据。

本模块：
- ``is_attendance_query`` / ``parse_query`` / ``resolve_target`` 为纯函数；
- ``run_query`` 只读数据库；
- 卡片排版在 ``feishu_card.build_attendance_query_card``。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..domain.models import Department, Employee
from . import attendance_period_notice as apn
from . import feishu_card
from .attendance_visibility import visible_employees

# ===========================================================================
# 意图判定（纯函数）
# ===========================================================================

_FULLWIDTH = str.maketrans("０１２３４５６７８９，．／：", "0123456789,./:")

#: 出现这些词才算「在谈考勤」——避免把「查一下我绩效情况」抢走
ATTENDANCE_CONTEXT: tuple[str, ...] = (
    "考勤",
    "打卡",
    "缺卡",
    "出勤",
    "工时",
)

#: 明确的查询说法
QUERY_VERBS: tuple[str, ...] = (
    "查询",
    "查",
    "查一下",
    "查一查",
    "查查",
    "查下",
    "查看",
    "帮我查",
    "给我查",
    "帮查",
    "调取",
    "调出",
    "调一下",
    "拉取",
    "拉一下",
    "导出",
    "统计",
    "明细",
    "记录",
    "汇总",
    "报表",
    "情况",
    "怎么样",
    "如何",
    "多少",
    "有没有",
    "看看",
    "看一下",
    "看下",
    "给我看",
    "发我",
)

#: 员工本人在讲「我的考勤不对」的明确说法 —— 一律仍走异议确认卡（写操作）
EXPLICIT_DISPUTE_MARKERS: tuple[str, ...] = (
    "异议",
    "复核",
    "申诉",
    "不是缺卡",
    "不是漏",
    "我是休息",
    "我休息",
    "我请假",
    "我是请假",
    "忘了打卡",
    "忘打卡",
    "忘记打卡",
)

_FIRST_PERSON_RE = re.compile(r"我|本人|自己")

_ISO_MONTH = re.compile(r"(20\d{2})\s*[-/.年]\s*(\d{1,2})\s*月?")
_MONTH_ONLY = re.compile(r"(?<!\d)(\d{1,2})\s*月")

_PREV_MONTH_WORDS = ("上个月", "上月")
_THIS_MONTH_WORDS = ("这个月", "本月", "当月", "这月")

#: 没有查询动词时，这些措辞说明是在问规则 / 质疑数据，不是「调取信息」
_NOT_QUERY_PHRASES: tuple[str, ...] = (
    "不对",
    "错误",
    "有误",
    "有问题",
    "说明",
    "怎么回事",
    "为什么",
    "怎么算",
    "规则",
    "制度",
    "政策",
    "算分",
    "口径",
    "标准",
)

#: 没有动词、没有月份时，「XX的考勤」也算查询（「我的考勤」不算，留给异议/反问）
_NO_VERB_OWNED: tuple[str, ...] = (
    "的考勤",
    "的打卡",
    "的考勤记录",
    "的打卡记录",
)


def _normalize(text: str) -> str:
    return (text or "").translate(_FULLWIDTH).strip().lower()


def is_attendance_query(text: str) -> bool:
    """这句话是不是「查（某人的）考勤」。

    ⚠️ 必须在「考勤异议」之前判定：
    旧的 ``is_attendance_dispute`` 只要出现「考勤」就命中，
    「查一下谢楚华 11 月考勤」会被当成员工本人在提异议，
    机器人反问「哪几天有问题」—— HR 当场懵掉。

    但**员工本人的异议**（「11月1号我是休息，不是缺卡」）不能被抢走：
    命中明确异议标记 → 不算查询。

    2026-12-27 18:12 生产第一次真实提问是「谢楚华 2026年12月考勤」——
    **没有动词**，被旧的「必须有查询动词」规则漏给了异议反问。
    ⇒ 没动词时：必须是「考勤 / 打卡记录」这种名词短语（不是「11月1号缺卡了」
    这种叙述）、不带第一人称、不是质疑/规则类措辞，且有明确月份
    （或「XX的考勤」）才算查询。
    """
    normalized = _normalize(text)
    if not normalized:
        return False
    if not any(keyword in normalized for keyword in ATTENDANCE_CONTEXT):
        return False
    if any(marker in normalized for marker in EXPLICIT_DISPUTE_MARKERS):
        return False
    if any(phrase in normalized for phrase in _NOT_QUERY_PHRASES):
        return False
    if any(verb in normalized for verb in QUERY_VERBS):
        return True
    if _FIRST_PERSON_RE.search(normalized):
        return False
    has_month = bool(_ISO_MONTH.search(normalized) or _MONTH_ONLY.search(normalized))
    if "考勤" in normalized and (has_month or any(phrase in normalized for phrase in _NO_VERB_OWNED)):
        return True
    return has_month and "打卡记录" in normalized


# ===========================================================================
# 表格导出请求（2026-12-27 19:06 李凯：「我要表格的」）
# ===========================================================================

#: 「要一份表格 / Excel」的措辞
EXPORT_REQUEST_KEYWORDS: tuple[str, ...] = (
    "表格",
    "excel",
    "xlsx",
    "xls",
    "导出",
    "下载",
    "附件",
    "表格版",
    "表格的",
    "表格式",
    "发我一份",
    "发我个",
    "来一份",
)

#: 夹带这些词说明是在**问怎么用** / 问规则，不是要导出
_EXPORT_NOT_REQUEST: tuple[str, ...] = (
    "怎么",
    "如何",
    "为什么",
    "在哪",
    "哪里",
    "填",
    "规则",
    "说明",
    "是什么",
)


def is_attendance_export_request(text: str) -> bool:
    """「我要表格的」/「导出表格」/「发我 excel」这类**表格导出**请求。"""
    normalized = _normalize(text)
    if not normalized:
        return False
    if any(word in normalized for word in _EXPORT_NOT_REQUEST):
        return False
    return any(keyword in normalized for keyword in EXPORT_REQUEST_KEYWORDS)


# ===========================================================================
# 最近一次查询的上下文（跟在「我要表格的」后面用）
# ===========================================================================

#: 存在 ``BotSession.qa_state`` 里的键名（独立于绩效问答槽位）
ATTENDANCE_QUERY_STATE_KEY = "attendance_query"
#: 上下文有效期 / 秒 —— 隔太久就不猜了，重新问
ATTENDANCE_QUERY_STATE_TTL_SECONDS = 1800


@dataclass(frozen=True)
class AttendanceQueryContext:
    target_id: str
    year: int
    month: int

    def draft(self) -> AttendanceQueryDraft:
        return AttendanceQueryDraft(
            year=self.year, month=self.month, explicit_month=True
        )


def remember_query_context(
    session: Any,
    *,
    viewer_id: str,
    target_id: str,
    year: int,
    month: int,
    now: float | None = None,
) -> None:
    """记住「谁刚查了谁、哪个月」—— 给随后的「我要表格的」用。

    ⚠️ 整体替换 ``session.qa_state``（SQLAlchemy 不追踪 JSON 列的内部修改），
    只动自己的键，不碰绩效问答槽位。
    """
    if session is None or not target_id:
        return
    raw = getattr(session, "qa_state", None)
    state = dict(raw) if isinstance(raw, dict) else {}
    state[ATTENDANCE_QUERY_STATE_KEY] = {
        "viewer_id": viewer_id,
        "target_id": target_id,
        "year": int(year),
        "month": int(month),
        "ts": float(now if now is not None else time.time()),
    }
    session.qa_state = state


def load_query_context(
    session: Any,
    *,
    viewer_id: str,
    now: float | None = None,
) -> AttendanceQueryContext | None:
    """读回最近一次查询上下文；换人 / 过期 / 坏数据 → ``None``。"""
    if session is None:
        return None
    raw = getattr(session, "qa_state", None)
    if not isinstance(raw, dict):
        return None
    item = raw.get(ATTENDANCE_QUERY_STATE_KEY)
    if not isinstance(item, dict):
        return None
    try:
        if str(item.get("viewer_id") or "") != viewer_id:
            return None
        ts = float(item.get("ts") or 0)
        current = float(now if now is not None else time.time())
        if current - ts > ATTENDANCE_QUERY_STATE_TTL_SECONDS:
            return None
        target_id = str(item.get("target_id") or "")
        year = int(item.get("year"))
        month = int(item.get("month"))
    except (TypeError, ValueError):
        return None
    if not target_id or not (1 <= month <= 12):
        return None
    return AttendanceQueryContext(target_id=target_id, year=year, month=month)


def clear_query_context(session: Any) -> None:
    if session is None:
        return
    raw = getattr(session, "qa_state", None)
    if not isinstance(raw, dict) or ATTENDANCE_QUERY_STATE_KEY not in raw:
        return
    state = dict(raw)
    state.pop(ATTENDANCE_QUERY_STATE_KEY, None)
    session.qa_state = state


# ===========================================================================
# 解析月份
# ===========================================================================


@dataclass(frozen=True)
class AttendanceQueryDraft:
    year: int
    month: int
    explicit_month: bool = False
    raw_text: str = ""

    @property
    def period(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"

    @property
    def period_label(self) -> str:
        return f"{self.year} 年 {self.month} 月"


def _prev_month(year: int, month: int) -> tuple[int, int]:
    if month == 1:
        return year - 1, 12
    return year, month - 1


def parse_query(text: str, *, today: date | None = None) -> AttendanceQueryDraft:
    """从一句话里解析要查的月份；没说月份就查本月。

    支持：``2026年11月`` / ``2026-11`` / ``11月`` / ``上个月`` / ``本月``。
    只说「11月」且 11 月还没到（比如 1 月说 11 月）→ 视为去年 11 月。
    """
    today = today or date.today()
    normalized = _normalize(text)

    year, month = today.year, today.month
    explicit = False

    if any(word in normalized for word in _PREV_MONTH_WORDS):
        year, month = _prev_month(today.year, today.month)
        explicit = True
    elif any(word in normalized for word in _THIS_MONTH_WORDS):
        year, month = today.year, today.month
        explicit = True
    else:
        matched = _ISO_MONTH.search(normalized)
        if matched:
            found_year, found_month = int(matched.group(1)), int(matched.group(2))
            if 1 <= found_month <= 12:
                year, month = found_year, found_month
                explicit = True
        if not explicit:
            matched = _MONTH_ONLY.search(normalized)
            if matched:
                found_month = int(matched.group(1))
                if 1 <= found_month <= 12:
                    month = found_month
                    year = today.year - 1 if found_month > today.month else today.year
                    explicit = True

    return AttendanceQueryDraft(
        year=year,
        month=month,
        explicit_month=explicit,
        raw_text=(text or "").strip(),
    )


def query_month_range(draft: AttendanceQueryDraft, *, today: date | None = None) -> tuple[date, date]:
    """查询区间：整月；若是本月则截止到今天（不看未来日子）。"""
    today = today or date.today()
    start = date(draft.year, draft.month, 1)
    if draft.month == 12:
        next_first = date(draft.year + 1, 1, 1)
    else:
        next_first = date(draft.year, draft.month + 1, 1)
    end = next_first - timedelta(days=1)
    if (draft.year, draft.month) == (today.year, today.month):
        end = min(end, today)
    return start, end


# ===========================================================================
# 匹配目标员工（纯函数）
# ===========================================================================


@dataclass
class TargetResolution:
    #: found / ambiguous / not_found
    kind: str
    target: Employee | None = None
    candidates: list[Employee] = field(default_factory=list)
    matched_name: str = ""


def resolve_target(
    employees: list[Employee],
    text: str,
    *,
    viewer: Employee | None = None,
    department_names: dict[str, str] | None = None,
) -> TargetResolution:
    """在**可见员工集合**里找被查询的人。

    ⚠️ 候选集先收敛为可见员工 —— 看不到的人和不存在的员工结果相同，
    不泄露「公司里有这个人」。

    - 文本里命中员工姓名（≥2 字）→ 取最长匹配（避免「王明」被「王小明」包含）；
    - 重名 → 先看文本里有没有写部门名消歧，仍分不清就返回 ambiguous 让用户补充；
    - 没命中姓名但有「我 / 本人 / 自己」→ 查本人。
    """
    normalized = _normalize(text)
    department_names = department_names or {}

    found: dict[str, list[Employee]] = {}
    for employee in employees:
        name = (employee.name or "").strip()
        if len(name) < 2:
            continue
        if name in normalized:
            found.setdefault(name, []).append(employee)

    if found:
        # 「王小明」与「王明」同时命中时只认更长的那个
        names = [
            name
            for name in found
            if not any(other != name and name in other for other in found)
        ]
        groups = [found[name] for name in names]
        candidates = [employee for group in groups for employee in group]
        matched_name = max(names, key=len)
        if len(candidates) == 1:
            return TargetResolution(
                kind="found", target=candidates[0], matched_name=matched_name
            )
        # 重名消歧：文本里写了部门名
        picked = [
            employee
            for employee in candidates
            if department_names.get(str(employee.department_id or ""))
            and department_names[str(employee.department_id or "")] in normalized
        ]
        if len(picked) == 1:
            return TargetResolution(
                kind="found", target=picked[0], matched_name=matched_name
            )
        return TargetResolution(
            kind="ambiguous", candidates=candidates, matched_name=matched_name
        )

    if viewer is not None and _FIRST_PERSON_RE.search(normalized):
        return TargetResolution(kind="found", target=viewer)
    return TargetResolution(kind="not_found")


# ===========================================================================
# 查询与出卡
# ===========================================================================


@dataclass
class AttendanceQueryOutcome:
    #: found / ambiguous / not_found
    kind: str
    draft: AttendanceQueryDraft
    target: Employee | None = None
    period: Any = None
    department_name: str = ""
    candidates: list[tuple[Employee, str]] = field(default_factory=list)


def _department_names(db: Session, employees: list[Employee]) -> dict[str, str]:
    ids = {str(employee.department_id) for employee in employees if employee.department_id}
    if not ids:
        return {}
    rows = db.execute(select(Department).where(Department.id.in_(ids))).scalars()
    return {row.id: row.name for row in rows}


def run_query(
    db: Session,
    *,
    viewer: Employee,
    draft: AttendanceQueryDraft,
    text: str,
    today: date | None = None,
) -> AttendanceQueryOutcome:
    """只读：解析目标 → 复用周期口径算月度考勤 → 返回结果。"""
    today = today or date.today()
    employees = visible_employees(db, viewer)
    viewer = next((row for row in employees if row.id == viewer.id), viewer)
    dept_names = _department_names(db, employees)

    resolution = resolve_target(
        employees, text, viewer=viewer, department_names=dept_names
    )
    if resolution.kind == "ambiguous":
        return AttendanceQueryOutcome(
            kind="ambiguous",
            draft=draft,
            candidates=[
                (row, dept_names.get(str(row.department_id or ""), "未分配部门"))
                for row in resolution.candidates
            ],
        )
    if resolution.kind != "found" or resolution.target is None:
        return AttendanceQueryOutcome(kind="not_found", draft=draft)

    target = resolution.target
    start, end = query_month_range(draft, today=today)
    no_shift = apn.is_no_shift_employee(db, target.department_id)
    period = apn.build_employee_period(db, target, start, end, no_shift=no_shift)
    return AttendanceQueryOutcome(
        kind="found",
        draft=draft,
        target=target,
        period=period,
        department_name=dept_names.get(str(target.department_id or ""), ""),
    )


def run_query_for_target(
    db: Session,
    *,
    viewer: Employee,
    target_id: str,
    draft: AttendanceQueryDraft,
    today: date | None = None,
) -> AttendanceQueryOutcome:
    """按**已知目标 id** 重新查（「我要表格的」跟进用）。

    ⚠️ 仍会重新做可见范围校验 —— 上下文过期/权限变化时按查不到处理。
    """
    today = today or date.today()
    employees = visible_employees(db, viewer)
    target = next((row for row in employees if row.id == target_id), None)
    if target is None:
        return AttendanceQueryOutcome(kind="not_found", draft=draft)
    dept_names = _department_names(db, employees)
    start, end = query_month_range(draft, today=today)
    no_shift = apn.is_no_shift_employee(db, target.department_id)
    period = apn.build_employee_period(db, target, start, end, no_shift=no_shift)
    return AttendanceQueryOutcome(
        kind="found",
        draft=draft,
        target=target,
        period=period,
        department_name=dept_names.get(str(target.department_id or ""), ""),
    )


def build_export(db: Session, outcome: AttendanceQueryOutcome) -> Any:
    """把已查到的结果渲染成模板版考勤记录 ``TemplateExport``（.xlsx）。"""
    from .attendance_template_export import build_template_export

    assert outcome.period is not None and outcome.target is not None
    return build_template_export(
        db,
        outcome.period,
        employee_name=outcome.target.name,
        department_name=outcome.department_name,
        position=outcome.target.position or "",
    )


def build_export_hint_card() -> dict[str, Any]:
    """没有上下文时收到「我要表格的」→ 告诉用户怎么要表格。"""
    lines = [
        "要谁的考勤表格？请带上姓名和月份直接说，例如：",
        "- `查李凯 12月考勤 表格`",
        "- `查我 12月考勤 表格`",
        "",
        "我会把月度汇总和逐日明细发成 Excel 文件。",
    ]
    return feishu_card.build_card(
        title="考勤查询 · 表格导出",
        elements=[feishu_card._markdown("\n".join(lines))],
        header_template="orange",
    )


def build_query_card(outcome: AttendanceQueryOutcome) -> dict[str, Any]:
    assert outcome.period is not None and outcome.target is not None
    period = outcome.period
    target = outcome.target
    return feishu_card.build_attendance_query_card(
        employee_name=target.name,
        department_name=outcome.department_name,
        position=target.position or "",
        period_label=outcome.draft.period_label,
        start=period.start,
        end=period.end,
        absent_days=period.absent_days,
        leave_days=period.leave_days,
        counts=period.counts,
        no_shift=period.no_shift,
        has_days=bool(period.days),
    )


def build_ambiguous_card(outcome: AttendanceQueryOutcome) -> dict[str, Any]:
    name = outcome.candidates[0][0].name if outcome.candidates else "该姓名"
    lines = [f"「{name}」有 {len(outcome.candidates)} 位在职员工，请补充部门："]
    for _employee, dept in outcome.candidates:
        lines.append(f"- {name}（{dept}）")
    lines += [
        "",
        f"例如：`查 {name} {outcome.candidates[0][1]} {outcome.draft.month}月考勤`",
    ]
    return feishu_card.build_card(
        title="考勤查询 · 请补充部门",
        elements=[feishu_card._markdown("\n".join(lines))],
        header_template="orange",
    )


def build_not_found_card(draft: AttendanceQueryDraft) -> dict[str, Any]:
    """查不到 / 不在可见范围 —— **同一句话**，不泄露员工是否存在。"""
    lines = [
        "没有找到这位员工，或者对方不在你的查看范围内。",
        "",
        "可以这样问我：",
        f"- `查 张三 {draft.month}月考勤`",
        f"- `查我 {draft.month}月考勤`",
        "",
        "查看范围：HR / 管理员可查全员；主管可查汇报线下属；"
        "部门负责人可查所管部门；普通员工仅可查本人。",
    ]
    return feishu_card.build_card(
        title="考勤查询",
        elements=[feishu_card._markdown("\n".join(lines))],
        header_template="orange",
    )


__all__ = [
    "ATTENDANCE_CONTEXT",
    "ATTENDANCE_QUERY_STATE_KEY",
    "ATTENDANCE_QUERY_STATE_TTL_SECONDS",
    "AttendanceQueryContext",
    "AttendanceQueryDraft",
    "AttendanceQueryOutcome",
    "EXPLICIT_DISPUTE_MARKERS",
    "EXPORT_REQUEST_KEYWORDS",
    "QUERY_VERBS",
    "TargetResolution",
    "build_ambiguous_card",
    "build_export",
    "build_export_hint_card",
    "build_not_found_card",
    "build_query_card",
    "clear_query_context",
    "is_attendance_export_request",
    "is_attendance_query",
    "load_query_context",
    "parse_query",
    "query_month_range",
    "remember_query_context",
    "resolve_target",
    "run_query",
    "run_query_for_target",
]
