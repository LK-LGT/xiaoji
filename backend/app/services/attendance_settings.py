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
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..domain.attendance_rule_models import AttendanceSetting
from ..domain.models import Department

logger = logging.getLogger(__name__)

SETTING_ID = "default"
REST_MODE_WEEKLY = "weekly"
REST_MODE_SCHEDULE = "schedule"
REST_MODE_FIXED = "fixed"
REST_MODES = (REST_MODE_WEEKLY, REST_MODE_SCHEDULE, REST_MODE_FIXED)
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


__all__ = [
    "AttendanceSettingData",
    "AttendanceSettingError",
    "DEFAULT_SETTINGS",
    "REST_MODE_FIXED",
    "REST_MODE_SCHEDULE",
    "REST_MODE_WEEKLY",
    "REST_MODES",
    "load_settings",
    "no_shift_override",
    "save_settings",
    "serialize_settings",
]
