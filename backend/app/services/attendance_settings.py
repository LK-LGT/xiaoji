"""【考勤记录模板/口径】人事部管理员可配置项（2027-01-02）。

数据落在单行表 ``attendance_setting``（id='default'），未配置时回退代码默认值 / 环境变量，
改完立即对月度报表、飞书卡片、Excel 导出生效，不需要改代码或重启。

口径说明：
- ``rest_mode = weekly``：现月休 = 当月「周休日」出现次数（单休按星期来），默认周日；
- ``rest_mode = schedule``：现月休 = 排班表休息日天数（旧口径）；
- ``rest_mode = fixed``：现月休 = 固定应休天数 ``fixed_rest_days``；
- ``default_daily_hours``：班次取不到时的默认日工时；
- ``no_shift_department_ids``：免排班部门 ID（含下级）覆盖环境变量
  ``ATTENDANCE_NO_SHIFT_DEPARTMENTS``；列表可为空（明确无免排班部门），NULL 表示沿用环境变量。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..domain.attendance_rule_models import AttendanceRestRule, AttendanceSetting
from ..domain.models import Department, Employee

logger = logging.getLogger(__name__)

SETTING_ID = "default"
REST_MODE_WEEKLY = "weekly"
REST_MODE_SCHEDULE = "schedule"
REST_MODE_FIXED = "fixed"
REST_MODE_ALTERNATING = "alternating"
REST_MODES = (REST_MODE_WEEKLY, REST_MODE_SCHEDULE, REST_MODE_FIXED)
SCOPE_TYPES = ("department", "position", "employee")
DEFAULT_BIG_REST_WEEKDAYS = (5, 6)  # 大周默认周六+周日
DEFAULT_SMALL_REST_WEEKDAYS = (6,)  # 小周默认周日
DEFAULT_REST_WEEKDAY = 6  # 周日
DEFAULT_FIXED_REST_DAYS = 0
DEFAULT_DAILY_HOURS = 9.0


class AttendanceSettingError(ValueError):
    """配置参数不合法。"""


@dataclass(frozen=True)
class AttendanceSettingData:
    rest_mode: str = REST_MODE_WEEKLY
    rest_weekday: int = DEFAULT_REST_WEEKDAY
    fixed_rest_days: int = DEFAULT_FIXED_REST_DAYS
    default_daily_hours: float = DEFAULT_DAILY_HOURS
    no_shift_department_ids: tuple[str, ...] | None = None
    updated_by: str | None = None
    updated_at: datetime | None = None


DEFAULT_SETTINGS = AttendanceSettingData()


def _to_data(row: AttendanceSetting | None) -> AttendanceSettingData:
    if row is None:
        return DEFAULT_SETTINGS
    raw_ids = row.no_shift_department_ids
    ids = None if raw_ids is None else tuple(str(x) for x in raw_ids)
    return AttendanceSettingData(
        rest_mode=row.rest_mode or REST_MODE_WEEKLY,
        rest_weekday=int(row.rest_weekday if row.rest_weekday is not None else DEFAULT_REST_WEEKDAY),
        fixed_rest_days=int(row.fixed_rest_days or 0),
        default_daily_hours=float(row.default_daily_hours or DEFAULT_DAILY_HOURS),
        no_shift_department_ids=ids,
        updated_by=row.updated_by,
        updated_at=row.updated_at,
    )


def load_settings(db: Session) -> AttendanceSettingData:
    """读取当前配置；未落库时返回默认值。"""
    row = db.get(AttendanceSetting, SETTING_ID)
    return _to_data(row)


def no_shift_override(db: Session) -> tuple[bool, set[str]]:
    """返回 (是否由工作台覆盖, 免排班部门 ID 集合)。"""
    data = load_settings(db)
    if data.no_shift_department_ids is None:
        return False, set()
    return True, {d for d in data.no_shift_department_ids if d}


def _env_no_shift_ids(db: Session) -> list[str]:
    from ..core.config import settings

    names = {
        part.strip()
        for part in (settings.attendance_no_shift_departments or "").split(",")
        if part.strip()
    }
    if not names:
        return []
    rows = db.execute(select(Department.id, Department.name)).all()
    return [str(dept_id) for dept_id, name in rows if str(name or "") in names]


def serialize_settings(db: Session, data: AttendanceSettingData | None = None) -> dict[str, Any]:
    data = data or load_settings(db)
    from_env = data.no_shift_department_ids is None
    ids = list(data.no_shift_department_ids or []) if not from_env else _env_no_shift_ids(db)
    names: dict[str, str] = {}
    if ids:
        rows = db.execute(
            select(Department.id, Department.name).where(Department.id.in_(ids))
        ).all()
        names = {str(dept_id): str(name or "") for dept_id, name in rows}
    return {
        "restMode": data.rest_mode,
        "restWeekday": data.rest_weekday,
        "fixedRestDays": data.fixed_rest_days,
        "defaultDailyHours": data.default_daily_hours,
        "noShiftDepartmentIds": ids,
        "noShiftDepartmentNames": names,
        "noShiftFromEnv": from_env,
        "restRules": list_rest_rules(db),
        "updatedBy": data.updated_by,
        "updatedAt": data.updated_at.isoformat() if data.updated_at else None,
    }


def save_settings(
    db: Session, payload: dict[str, Any], *, operator_id: str | None = None
) -> AttendanceSettingData:
    """校验并保存配置（全量覆盖），立即生效。"""
    rest_mode = str(payload.get("restMode") or REST_MODE_WEEKLY).strip()
    if rest_mode not in REST_MODES:
        raise AttendanceSettingError("现月休计算方式不合法，应为 weekly / schedule / fixed")
    try:
        rest_weekday = int(payload.get("restWeekday", DEFAULT_REST_WEEKDAY))
    except (TypeError, ValueError) as exc:
        raise AttendanceSettingError("周休日必须是 0~6 的整数（周一=0，周日=6）") from exc
    if rest_weekday < 0 or rest_weekday > 6:
        raise AttendanceSettingError("周休日必须是 0~6 的整数（周一=0，周日=6）")
    try:
        fixed_rest_days = int(payload.get("fixedRestDays", DEFAULT_FIXED_REST_DAYS))
    except (TypeError, ValueError) as exc:
        raise AttendanceSettingError("固定应休天数必须是 0~31 的整数") from exc
    if fixed_rest_days < 0 or fixed_rest_days > 31:
        raise AttendanceSettingError("固定应休天数必须是 0~31 的整数")
    try:
        daily_hours = float(payload.get("defaultDailyHours", DEFAULT_DAILY_HOURS))
    except (TypeError, ValueError) as exc:
        raise AttendanceSettingError("默认每日工时必须是 0.5~24 之间的数字") from exc
    if daily_hours < 0.5 or daily_hours > 24:
        raise AttendanceSettingError("默认每日工时必须是 0.5~24 之间的数字")
    daily_hours = round(daily_hours, 2)

    raw_ids = payload.get("noShiftDepartmentIds")
    dept_ids: list[str] | None
    if raw_ids is None:
        dept_ids = None
    else:
        if not isinstance(raw_ids, list):
            raise AttendanceSettingError("免排班部门必须是部门 ID 列表")
        dept_ids = list(dict.fromkeys(str(item).strip() for item in raw_ids if str(item).strip()))
        if dept_ids:
            existing = {
                str(x)
                for x in db.execute(
                    select(Department.id).where(Department.id.in_(dept_ids))
                ).scalars()
            }
            unknown = [x for x in dept_ids if x not in existing]
            if unknown:
                raise AttendanceSettingError(f"免排班部门不存在：{'、'.join(unknown)}")

    now = datetime.now(UTC).replace(tzinfo=None)
    row = db.get(AttendanceSetting, SETTING_ID)
    if row is None:
        row = AttendanceSetting(id=SETTING_ID, created_at=now)
        db.add(row)
    row.rest_mode = rest_mode
    row.rest_weekday = rest_weekday
    row.fixed_rest_days = fixed_rest_days
    row.default_daily_hours = daily_hours
    row.no_shift_department_ids = dept_ids
    row.updated_by = operator_id
    row.updated_at = now
    db.flush()
    logger.info(
        "attendance settings updated rest_mode=%s rest_weekday=%s fixed_rest_days=%s "
        "daily_hours=%s no_shift_departments=%s operator=%s",
        rest_mode,
        rest_weekday,
        fixed_rest_days,
        daily_hours,
        len(dept_ids) if dept_ids is not None else "env",
        operator_id or "-",
    )
    return _to_data(row)


# ---------------------------------------------------------------------------
# 部门 / 个人休息制度覆盖（大小周、单双休不同等）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EffectiveRestRule:
    rest_mode: str = REST_MODE_WEEKLY
    rest_weekday: int = DEFAULT_REST_WEEKDAY
    fixed_rest_days: int = DEFAULT_FIXED_REST_DAYS
    big_rest_weekdays: tuple[int, ...] = DEFAULT_BIG_REST_WEEKDAYS
    small_rest_weekdays: tuple[int, ...] = DEFAULT_SMALL_REST_WEEKDAYS
    anchor_date: date | None = None
    anchor_big: bool = True
    source: str = "global"


def _weekdays(raw: Any, fallback: tuple[int, ...]) -> tuple[int, ...]:
    if raw is None:
        return fallback
    out: list[int] = []
    for item in raw if isinstance(raw, (list, tuple)) else []:
        try:
            value = int(item)
        except (TypeError, ValueError):
            continue
        if 0 <= value <= 6 and value not in out:
            out.append(value)
    return tuple(sorted(out)) or fallback


def _rule_to_dict(row: AttendanceRestRule, names: dict[tuple[str, str], str]) -> dict[str, Any]:
    anchor = row.anchor_date
    return {
        "id": row.id,
        "scopeType": row.scope_type,
        "scopeId": row.scope_id,
        "scopeName": names.get((row.scope_type, row.scope_id), row.scope_id),
        "restMode": row.rest_mode,
        "restWeekday": row.rest_weekday if row.rest_weekday is not None else DEFAULT_REST_WEEKDAY,
        "bigRestWeekdays": list(_weekdays(row.big_rest_weekdays, DEFAULT_BIG_REST_WEEKDAYS)),
        "smallRestWeekdays": list(
            _weekdays(
                row.small_rest_weekdays,
                (row.rest_weekday,) if row.rest_weekday is not None else DEFAULT_SMALL_REST_WEEKDAYS,
            )
        ),
        "fixedRestDays": row.fixed_rest_days if row.fixed_rest_days is not None else 0,
        "anchorDate": anchor.isoformat() if anchor else None,
        "anchorBig": bool(row.anchor_big) if row.anchor_big is not None else True,
        "updatedBy": row.updated_by,
        "updatedAt": row.updated_at.isoformat() if row.updated_at else None,
    }


def _scope_names(db: Session, rows: list[AttendanceRestRule]) -> dict[tuple[str, str], str]:
    dept_ids = {r.scope_id for r in rows if r.scope_type == "department"}
    emp_ids = {r.scope_id for r in rows if r.scope_type == "employee"}
    pos_ids = {r.scope_id for r in rows if r.scope_type == "position"}
    names: dict[tuple[str, str], str] = {}
    for pos in pos_ids:
        names[("position", str(pos))] = str(pos)
    if dept_ids:
        for dept_id, name in db.execute(
            select(Department.id, Department.name).where(Department.id.in_(dept_ids))
        ).all():
            names[("department", str(dept_id))] = str(name or "")
    if emp_ids:
        for emp_id, name in db.execute(
            select(Employee.id, Employee.name).where(Employee.id.in_(emp_ids))
        ).all():
            names[("employee", str(emp_id))] = str(name or "")
    return names


def list_rest_rules(db: Session) -> list[dict[str, Any]]:
    rows = list(
        db.execute(select(AttendanceRestRule).order_by(AttendanceRestRule.id)).scalars()
    )
    names = _scope_names(db, rows)
    result = []
    for row in rows:
        item = _rule_to_dict(row, names)
        item.pop("updatedBy", None)
        item.pop("updatedAt", None)
        result.append(item)
    return result


def save_rest_rule(
    db: Session, payload: dict[str, Any], *, operator_id: str | None = None
) -> dict[str, Any]:
    scope_type = str(payload.get("scopeType") or "").strip()
    if scope_type not in SCOPE_TYPES:
        raise AttendanceSettingError(
            "适用范围只能是部门（department）、岗位（position）或员工（employee）"
        )
    scope_id = str(payload.get("scopeId") or "").strip()
    if not scope_id:
        raise AttendanceSettingError("请选择部门、岗位或员工")
    if scope_type == "department":
        if db.get(Department, scope_id) is None:
            raise AttendanceSettingError("所选部门不存在")
    elif scope_type == "position":
        exists = db.scalar(
            select(Employee.id).where(Employee.position == scope_id).limit(1)
        )
        if exists is None:
            raise AttendanceSettingError("所选岗位不存在（请填员工档案里的岗位名称）")
    else:
        if db.get(Employee, scope_id) is None:
            raise AttendanceSettingError("所选员工不存在")

    rest_mode = str(payload.get("restMode") or "").strip()
    if rest_mode not in (*REST_MODES, REST_MODE_ALTERNATING):
        raise AttendanceSettingError("休息制度不合法，应为 weekly / alternating / schedule / fixed")
    try:
        rest_weekday = int(payload.get("restWeekday", DEFAULT_REST_WEEKDAY))
    except (TypeError, ValueError) as exc:
        raise AttendanceSettingError("周休日必须是 0~6 的整数（周一=0，周日=6）") from exc
    if rest_weekday < 0 or rest_weekday > 6:
        raise AttendanceSettingError("周休日必须是 0~6 的整数（周一=0，周日=6）")
    big_days = _weekdays(payload.get("bigRestWeekdays"), DEFAULT_BIG_REST_WEEKDAYS)
    small_days = _weekdays(
        payload.get("smallRestWeekdays"), (rest_weekday,)
    )
    try:
        fixed_days = int(payload.get("fixedRestDays", 0) or 0)
    except (TypeError, ValueError) as exc:
        raise AttendanceSettingError("固定应休天数必须是 0~31 的整数") from exc
    if fixed_days < 0 or fixed_days > 31:
        raise AttendanceSettingError("固定应休天数必须是 0~31 的整数")
    anchor_raw = str(payload.get("anchorDate") or "").strip()
    anchor: date | None = None
    if anchor_raw:
        try:
            anchor = date.fromisoformat(anchor_raw)
        except ValueError as exc:
            raise AttendanceSettingError("大小周基准日期格式应为 YYYY-MM-DD") from exc
    if rest_mode == REST_MODE_ALTERNATING and anchor is None:
        raise AttendanceSettingError("大小周需要填写一个基准日期（该日期所在周是大周还是小周）")
    anchor_big = bool(payload.get("anchorBig", True))

    now = datetime.now(UTC).replace(tzinfo=None)
    row = db.execute(
        select(AttendanceRestRule).where(
            AttendanceRestRule.scope_type == scope_type,
            AttendanceRestRule.scope_id == scope_id,
        )
    ).scalar_one_or_none()
    if row is None:
        row = AttendanceRestRule(
            scope_type=scope_type, scope_id=scope_id, created_at=now
        )
        db.add(row)
    row.rest_mode = rest_mode
    row.rest_weekday = rest_weekday
    row.big_rest_weekdays = list(big_days)
    row.small_rest_weekdays = list(small_days)
    row.fixed_rest_days = fixed_days
    row.anchor_date = anchor
    row.anchor_big = anchor_big
    row.updated_by = operator_id
    row.updated_at = now
    db.flush()
    logger.info(
        "attendance rest rule saved scope_type=%s scope_id=%s rest_mode=%s operator=%s",
        scope_type,
        scope_id,
        rest_mode,
        operator_id or "-",
    )
    return _rule_to_dict(row, _scope_names(db, [row]))


def delete_rest_rule(db: Session, rule_id: int, *, operator_id: str | None = None) -> bool:
    row = db.get(AttendanceRestRule, rule_id)
    if row is None:
        return False
    db.delete(row)
    db.flush()
    logger.info(
        "attendance rest rule deleted id=%s scope_type=%s scope_id=%s operator=%s",
        rule_id,
        row.scope_type,
        row.scope_id,
        operator_id or "-",
    )
    return True


def resolve_rest_rule(
    db: Session,
    employee_id: str | None,
    department_id: str | None,
    position: str | None = None,
) -> EffectiveRestRule:
    """按 员工 > 岗位 > 部门（沿上级链就近）> 全局 解析现月休规则。"""
    if employee_id:
        row = db.execute(
            select(AttendanceRestRule).where(
                AttendanceRestRule.scope_type == "employee",
                AttendanceRestRule.scope_id == str(employee_id),
            )
        ).scalar_one_or_none()
        if row is not None:
            return _effective_from_row(row, "employee")
    pos = str(position or "").strip()
    if pos:
        row = db.execute(
            select(AttendanceRestRule).where(
                AttendanceRestRule.scope_type == "position",
                AttendanceRestRule.scope_id == pos,
            )
        ).scalar_one_or_none()
        if row is not None:
            return _effective_from_row(row, "position")
    seen: set[str] = set()
    dept_id = str(department_id) if department_id else ""
    while dept_id and dept_id not in seen:
        seen.add(dept_id)
        row = db.execute(
            select(AttendanceRestRule).where(
                AttendanceRestRule.scope_type == "department",
                AttendanceRestRule.scope_id == dept_id,
            )
        ).scalar_one_or_none()
        if row is not None:
            return _effective_from_row(row, "department")
        parent = db.execute(
            select(Department.parent_id).where(Department.id == dept_id)
        ).scalar_one_or_none()
        dept_id = str(parent) if parent else ""
    data = load_settings(db)
    return EffectiveRestRule(
        rest_mode=data.rest_mode,
        rest_weekday=data.rest_weekday,
        fixed_rest_days=data.fixed_rest_days,
        big_rest_weekdays=DEFAULT_BIG_REST_WEEKDAYS,
        small_rest_weekdays=(data.rest_weekday,),
        source="global",
    )


def _effective_from_row(row: AttendanceRestRule, source: str) -> EffectiveRestRule:
    rest_weekday = row.rest_weekday if row.rest_weekday is not None else DEFAULT_REST_WEEKDAY
    return EffectiveRestRule(
        rest_mode=row.rest_mode,
        rest_weekday=rest_weekday,
        fixed_rest_days=row.fixed_rest_days if row.fixed_rest_days is not None else 0,
        big_rest_weekdays=_weekdays(row.big_rest_weekdays, DEFAULT_BIG_REST_WEEKDAYS),
        small_rest_weekdays=_weekdays(row.small_rest_weekdays, (rest_weekday,)),
        anchor_date=row.anchor_date,
        anchor_big=bool(row.anchor_big) if row.anchor_big is not None else True,
        source=source,
    )


def count_full_month_rest_days(
    rule: EffectiveRestRule,
    dates: list[date],
    holidays: set[date],
    *,
    schedule_rest_days: int,
    total_days: int,
) -> int:
    """整月「现月休」：按规则数应休日（节假日不计入应休）。"""
    if rule.rest_mode == REST_MODE_FIXED:
        return max(0, min(total_days, int(rule.fixed_rest_days)))
    if rule.rest_mode == REST_MODE_SCHEDULE:
        return int(schedule_rest_days)
    if rule.rest_mode == REST_MODE_ALTERNATING and rule.anchor_date is not None:
        anchor_monday = rule.anchor_date - timedelta(days=rule.anchor_date.weekday())
        count = 0
        for day in dates:
            if day in holidays:
                continue
            monday = day - timedelta(days=day.weekday())
            week_diff = (monday - anchor_monday).days // 7
            is_big = (week_diff % 2 == 0) == rule.anchor_big
            weekdays = rule.big_rest_weekdays if is_big else rule.small_rest_weekdays
            if day.weekday() in weekdays:
                count += 1
        return count
    return sum(
        1
        for day in dates
        if day.weekday() == rule.rest_weekday and day not in holidays
    )


__all__ = [
    "AttendanceSettingData",
    "AttendanceSettingError",
    "DEFAULT_SETTINGS",
    "REST_MODE_ALTERNATING",
    "REST_MODE_FIXED",
    "REST_MODE_SCHEDULE",
    "REST_MODE_WEEKLY",
    "REST_MODES",
    "EffectiveRestRule",
    "count_full_month_rest_days",
    "delete_rest_rule",
    "list_rest_rules",
    "load_settings",
    "no_shift_override",
    "resolve_rest_rule",
    "save_rest_rule",
    "save_settings",
    "serialize_settings",
]
