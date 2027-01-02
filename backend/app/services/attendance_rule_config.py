"""【多部门差异化考勤规则】配置读写、规则解析与批量加载（设计 2026-12-18）。

- 规则存 ``attendance_department_rule`` / ``attendance_rule_department``（迁移 0058）；
- 绑定部门生效范围为该部门及其全部下级；
- 每次请求调用一次 :func:`load_rule_book`，向下传递，避免逐员工查库；
- 判定结果不缓存、不落库，规则修改后下一次读取立即生效。
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..domain.attendance_rule_models import (
    AttendanceDepartmentRule,
    AttendanceRuleDepartment,
)
from ..domain.models import AttendanceRecord, Department, Employee
from ..domain.shift_models import EmployeeShiftDay
from ..domain.workday_models import (
    RULE_STATUS_ENABLED,
    RULE_TYPE_LEAVE,
    WorkdayRule,
)
from . import attendance_judgment as judgment
from .attendance_judgment import EarlyBuffer, EffectiveRule, LateBuffer

logger = logging.getLogger(__name__)

_TIME_FIELDS = ("start", "end", "late_grace_until")


class RuleConfigError(ValueError):
    """规则配置校验错误（路由层转 400）。"""


@dataclass(frozen=True)
class RuleBinding:
    rule_id: int
    rule_key: str
    rule_name: str
    rule_type: str
    config: dict[str, Any]
    sort_order: int
    department_id: str
    leader_exempt: bool


@dataclass
class RuleBook:
    """一次请求加载的规则快照。"""

    departments: dict[str, Department] = field(default_factory=dict)
    bindings_by_department: dict[str, RuleBinding] = field(default_factory=dict)
    all_bindings: list[RuleBinding] = field(default_factory=list)
    exempt_positions: set[str] = field(default_factory=set)

    def is_configured_department(self, department_id: str | None) -> bool:
        if not department_id:
            return False
        return self._find_binding_department(department_id) is not None

    def configured_root_for(self, department_id: str | None) -> RuleBinding | None:
        return self._find_binding_department(department_id)

    def _find_binding_department(self, department_id: str) -> RuleBinding | None:
        cursor: str | None = department_id
        seen: set[str] = set()
        while cursor and cursor not in seen:
            seen.add(cursor)
            binding = self.bindings_by_department.get(cursor)
            if binding is not None:
                return binding
            dept = self.departments.get(cursor)
            cursor = dept.parent_id if dept is not None else None
        return None

    def path_to_root(self, department_id: str | None) -> list[Department]:
        """从员工所属部门到绑定根部门（含）的部门链。"""
        binding = self._find_binding_department(department_id) if department_id else None
        if binding is None or not department_id:
            return []
        chain: list[Department] = []
        cursor: str | None = department_id
        seen: set[str] = set()
        while cursor and cursor not in seen:
            seen.add(cursor)
            dept = self.departments.get(cursor)
            if dept is None:
                break
            chain.append(dept)
            if cursor == binding.department_id:
                break
            cursor = dept.parent_id
        return chain


def _parse_late_buffer(raw: Any) -> LateBuffer | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise RuleConfigError("late_buffer 必须是对象")
    max_count = raw.get("max_count", 5)
    max_minutes = raw.get("max_minutes", 30)
    if not isinstance(max_count, int) or isinstance(max_count, bool) or max_count < 0:
        raise RuleConfigError("late_buffer.max_count 必须是非负整数")
    if (
        not isinstance(max_minutes, int)
        or isinstance(max_minutes, bool)
        or max_minutes < 0
    ):
        raise RuleConfigError("late_buffer.max_minutes 必须是非负整数")
    trigger = raw.get("trigger", "from_trigger")
    if trigger != "from_trigger":
        raise RuleConfigError("late_buffer.trigger 仅支持 from_trigger")
    return LateBuffer(max_count=max_count, max_minutes=max_minutes, trigger=trigger)


def _parse_early_buffer(raw: Any) -> EarlyBuffer | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise RuleConfigError("early_buffer 必须是对象")
    threshold = raw.get("threshold_minutes", 30)
    if not isinstance(threshold, int) or isinstance(threshold, bool) or threshold <= 0:
        raise RuleConfigError("early_buffer.threshold_minutes 必须是正整数")
    return EarlyBuffer(threshold_minutes=threshold)


def validate_config(rule_type: str, config: Any) -> dict[str, Any]:
    """校验规则配置；合法返回归一化后的 dict，非法抛 RuleConfigError。"""
    if rule_type not in judgment.RULE_TYPES:
        raise RuleConfigError(f"不支持的规则类型：{rule_type}")
    if config is None:
        config = {}
    if not isinstance(config, dict):
        raise RuleConfigError("规则配置必须是对象")
    cleaned: dict[str, Any] = {}

    if rule_type == judgment.RULE_SHIFT_FLEX:
        buffer = _parse_early_buffer(config.get("early_buffer"))
        if buffer is None:
            raise RuleConfigError("排班弹性规则必须配置 early_buffer")
        cleaned["early_buffer"] = {"threshold_minutes": buffer.threshold_minutes}
        if config.get("late_buffer") is not None:
            late_buffer = _parse_late_buffer(config["late_buffer"])
            cleaned["late_buffer"] = {
                "max_count": late_buffer.max_count,
                "max_minutes": late_buffer.max_minutes,
            }
        position_shifts = config.get("position_shifts")
        if position_shifts is not None:
            if not isinstance(position_shifts, dict):
                raise RuleConfigError("position_shifts 必须是 岗位→{start,end} 对象")
            cleaned_shifts: dict[str, dict[str, str]] = {}
            for raw_position, raw_shift in position_shifts.items():
                position_name = str(raw_position or "").strip()
                if not position_name:
                    raise RuleConfigError("position_shifts 中存在空岗位名称")
                if not isinstance(raw_shift, dict):
                    raise RuleConfigError(f"岗位「{position_name}」的基准时间格式不正确")
                start_raw = raw_shift.get("start")
                end_raw = raw_shift.get("end")
                if not start_raw or not end_raw:
                    raise RuleConfigError(f"岗位「{position_name}」必须配置 start/end")
                try:
                    start_minute = judgment.parse_hhmm(str(start_raw))
                    end_minute = judgment.parse_hhmm(str(end_raw))
                except ValueError as exc:
                    raise RuleConfigError(str(exc)) from exc
                if start_minute >= end_minute:
                    raise RuleConfigError(f"岗位「{position_name}」start 必须早于 end")
                cleaned_shifts[position_name] = {
                    "start": str(start_raw),
                    "end": str(end_raw),
                }
            if cleaned_shifts:
                cleaned["position_shifts"] = cleaned_shifts
        return cleaned

    if rule_type == judgment.RULE_EXEMPT:
        cleaned_exempt: dict[str, Any] = {}
        positions = config.get("positions")
        if positions is not None:
            if not isinstance(positions, list):
                raise RuleConfigError("positions 必须是岗位名称数组")
            normalized_positions: list[str] = []
            for raw_position in positions:
                if not isinstance(raw_position, str) or not raw_position.strip():
                    raise RuleConfigError("positions 中存在空岗位名称")
                value = raw_position.strip()
                if value not in normalized_positions:
                    normalized_positions.append(value)
            if normalized_positions:
                cleaned_exempt["positions"] = normalized_positions
        return cleaned_exempt

    if rule_type == judgment.RULE_HOURS_ONLY:
        if config:
            raise RuleConfigError("只看工时规则不接受时间或缓冲参数")
        return {}

    if rule_type == judgment.RULE_MONTHLY_BUFFER:
        buffer = _parse_late_buffer(config.get("late_buffer"))
        if buffer is None:
            raise RuleConfigError("排班缓冲规则必须配置 late_buffer")
        cleaned["late_buffer"] = {
            "max_count": buffer.max_count,
            "max_minutes": buffer.max_minutes,
        }
        return cleaned

    # flex_time / fixed_time
    start_raw = config.get("start")
    end_raw = config.get("end")
    if not start_raw or not end_raw:
        raise RuleConfigError("必须配置上下班时间 start/end")
    try:
        start_minute = judgment.parse_hhmm(str(start_raw))
        end_minute = judgment.parse_hhmm(str(end_raw))
    except ValueError as exc:
        raise RuleConfigError(str(exc)) from exc
    if start_minute >= end_minute:
        raise RuleConfigError("start 必须早于 end")
    cleaned["start"] = str(start_raw)
    cleaned["end"] = str(end_raw)

    if rule_type == judgment.RULE_FLEX_TIME:
        grace_raw = config.get("late_grace_until")
        if not grace_raw:
            raise RuleConfigError("弹性班必须配置 late_grace_until")
        try:
            grace_minute = judgment.parse_hhmm(str(grace_raw))
        except ValueError as exc:
            raise RuleConfigError(str(exc)) from exc
        if grace_minute < start_minute:
            raise RuleConfigError("late_grace_until 不能早于 start")
        cleaned["late_grace_until"] = str(grace_raw)
        required_minutes = config.get("required_minutes")
        if (
            not isinstance(required_minutes, int)
            or isinstance(required_minutes, bool)
            or required_minutes <= 0
        ):
            raise RuleConfigError("required_minutes 必须是正整数")
        cleaned["required_minutes"] = required_minutes
        if "leader_late_buffer" in config and config["leader_late_buffer"] is not None:
            buffer = _parse_late_buffer(config["leader_late_buffer"])
            cleaned["leader_late_buffer"] = {
                "max_count": buffer.max_count,
                "max_minutes": buffer.max_minutes,
            }
        if config.get("late_buffer") is not None:
            buffer = _parse_late_buffer(config["late_buffer"])
            cleaned["late_buffer"] = {
                "max_count": buffer.max_count,
                "max_minutes": buffer.max_minutes,
            }
    else:
        if config.get("late_buffer") is not None:
            buffer = _parse_late_buffer(config["late_buffer"])
            cleaned["late_buffer"] = {
                "max_count": buffer.max_count,
                "max_minutes": buffer.max_minutes,
            }
    return cleaned


def _effective_rule_from_binding(
    binding: RuleBinding, *, is_leader: bool, position: str = ""
) -> EffectiveRule:
    rule_type = binding.rule_type
    config = binding.config or {}
    if is_leader and binding.leader_exempt:
        return EffectiveRule(
            rule_key=binding.rule_key,
            rule_type=judgment.RULE_EXEMPT,
            leader_exempt=True,
        )
    if rule_type == judgment.RULE_SHIFT_FLEX:
        position_start: int | None = None
        position_end: int | None = None
        position_shifts = config.get("position_shifts") or {}
        if position and isinstance(position_shifts, dict):
            pos_cfg = position_shifts.get(position)
            if isinstance(pos_cfg, dict) and pos_cfg.get("start") and pos_cfg.get("end"):
                position_start = judgment.parse_hhmm(str(pos_cfg["start"]))
                position_end = judgment.parse_hhmm(str(pos_cfg["end"]))
        return EffectiveRule(
            rule_key=binding.rule_key,
            rule_type=judgment.RULE_SHIFT_FLEX,
            early_buffer=_parse_early_buffer(config.get("early_buffer")),
            late_buffer=_parse_late_buffer(config.get("late_buffer")),
            position_start_minute=position_start,
            position_end_minute=position_end,
        )
    if is_leader and rule_type == judgment.RULE_FLEX_TIME:
        return EffectiveRule(
            rule_key=binding.rule_key,
            rule_type=judgment.RULE_FIXED_TIME,
            start_minute=judgment.parse_hhmm(config["start"]),
            end_minute=judgment.parse_hhmm(config["end"]),
            late_buffer=_parse_late_buffer(config.get("leader_late_buffer")),
            leader_exempt=False,
        )
    if rule_type == judgment.RULE_FLEX_TIME:
        return EffectiveRule(
            rule_key=binding.rule_key,
            rule_type=judgment.RULE_FLEX_TIME,
            start_minute=judgment.parse_hhmm(config["start"]),
            end_minute=judgment.parse_hhmm(config["end"]),
            late_grace_until_minute=judgment.parse_hhmm(config["late_grace_until"]),
            required_minutes=int(config["required_minutes"]),
            late_buffer=_parse_late_buffer(config.get("late_buffer")),
        )
    if rule_type == judgment.RULE_FIXED_TIME:
        return EffectiveRule(
            rule_key=binding.rule_key,
            rule_type=judgment.RULE_FIXED_TIME,
            start_minute=judgment.parse_hhmm(config["start"]),
            end_minute=judgment.parse_hhmm(config["end"]),
            late_buffer=_parse_late_buffer(config.get("late_buffer")),
        )
    if rule_type == judgment.RULE_MONTHLY_BUFFER:
        return EffectiveRule(
            rule_key=binding.rule_key,
            rule_type=judgment.RULE_MONTHLY_BUFFER,
            late_buffer=_parse_late_buffer(config.get("late_buffer")),
        )
    if rule_type == judgment.RULE_EXEMPT:
        return EffectiveRule(
            rule_key=binding.rule_key,
            rule_type=judgment.RULE_EXEMPT,
            leader_exempt=True,
        )
    return EffectiveRule(
        rule_key=binding.rule_key,
        rule_type=judgment.RULE_HOURS_ONLY,
    )


def resolve_employee_rule(
    employee: Employee,
    department_id: str | None,
    book: RuleBook,
) -> EffectiveRule:
    """解析员工生效规则（未命中任何绑定 → legacy）。"""
    position = str(getattr(employee, "position", "") or "").strip()
    if position and position in book.exempt_positions:
        return EffectiveRule(
            rule_key="position_exempt",
            rule_type=judgment.RULE_EXEMPT,
            leader_exempt=False,
        )
    binding = book._find_binding_department(department_id) if department_id else None
    if binding is None:
        return EffectiveRule(rule_type=judgment.RULE_LEGACY)
    chain = book.path_to_root(department_id)
    is_leader = any(dept.leader_id == employee.id for dept in chain)
    return _effective_rule_from_binding(binding, is_leader=is_leader, position=position)


def load_rule_book(db: Session) -> RuleBook:
    """加载全部启用规则与其部门绑定（一次查询）。"""
    departments = {
        row.id: row for row in db.execute(select(Department)).scalars()
    }
    rules = list(
        db.execute(
            select(AttendanceDepartmentRule)
            .where(AttendanceDepartmentRule.enabled.is_(True))
            .order_by(
                AttendanceDepartmentRule.sort_order,
                AttendanceDepartmentRule.id,
            )
        ).scalars()
    )
    rule_by_id = {rule.id: rule for rule in rules}
    bindings: list[RuleBinding] = []
    if rule_by_id:
        rows = list(
            db.execute(
                select(AttendanceRuleDepartment).where(
                    AttendanceRuleDepartment.rule_id.in_(rule_by_id.keys())
                )
            ).scalars()
        )
        for row in rows:
            rule = rule_by_id.get(row.rule_id)
            if rule is None:
                continue
            bindings.append(
                RuleBinding(
                    rule_id=rule.id,
                    rule_key=rule.rule_key,
                    rule_name=rule.rule_name,
                    rule_type=rule.rule_type,
                    config=dict(rule.config or {}),
                    sort_order=rule.sort_order,
                    department_id=row.department_id,
                    leader_exempt=bool(row.leader_exempt),
                )
            )
    exempt_positions: set[str] = set()
    for rule in rules:
        if rule.rule_type != judgment.RULE_EXEMPT:
            continue
        raw_positions = (rule.config or {}).get("positions") or []
        if isinstance(raw_positions, list):
            for raw_position in raw_positions:
                if isinstance(raw_position, str) and raw_position.strip():
                    exempt_positions.add(raw_position.strip())
    return RuleBook(
        departments=departments,
        bindings_by_department={b.department_id: b for b in bindings},
        all_bindings=bindings,
        exempt_positions=exempt_positions,
    )


def _ancestors(department_id: str, departments: dict[str, Department]) -> list[str]:
    chain: list[str] = []
    cursor: str | None = department_id
    seen: set[str] = set()
    while cursor and cursor not in seen:
        seen.add(cursor)
        chain.append(cursor)
        dept = departments.get(cursor)
        cursor = dept.parent_id if dept is not None else None
    return chain


def list_rules(db: Session) -> dict[str, Any]:
    """返回规则配置页数据：规则 + 绑定 + 全部部门。"""
    departments = list(
        db.execute(
            select(Department)
            .where(Department.active.is_(True))
            .order_by(Department.name, Department.id)
        ).scalars()
    )
    dept_by_id = {row.id: row for row in departments}
    rules = list(
        db.execute(
            select(AttendanceDepartmentRule).order_by(
                AttendanceDepartmentRule.sort_order,
                AttendanceDepartmentRule.id,
            )
        ).scalars()
    )
    bindings = list(
        db.execute(
            select(AttendanceRuleDepartment).order_by(AttendanceRuleDepartment.id)
        ).scalars()
    )
    bindings_by_rule: dict[int, list[AttendanceRuleDepartment]] = defaultdict(list)
    for binding in bindings:
        bindings_by_rule[binding.rule_id].append(binding)

    result_rules: list[dict[str, Any]] = []
    bound_dept_ids: set[str] = set()
    for rule in rules:
        rule_bindings = bindings_by_rule.get(rule.id, [])
        entries: list[dict[str, Any]] = []
        for binding in rule_bindings:
            dept = dept_by_id.get(binding.department_id)
            if dept is None:
                continue
            bound_dept_ids.add(dept.id)
            entries.append(
                {
                    "department_id": dept.id,
                    "department_name": dept.name,
                    "leader_exempt": bool(binding.leader_exempt),
                }
            )
        result_rules.append(
            {
                "id": rule.id,
                "rule_key": rule.rule_key,
                "rule_name": rule.rule_name,
                "rule_type": rule.rule_type,
                "config": dict(rule.config or {}),
                "enabled": bool(rule.enabled),
                "sort_order": rule.sort_order,
                "departments": entries,
            }
        )

    # 已绑定部门的全部下级同样视为已配置（不再列为未绑定）
    configured_any: set[str] = set(bound_dept_ids)
    changed = True
    while changed:
        changed = False
        for dept in departments:
            if dept.id in configured_any or not dept.parent_id:
                continue
            if dept.parent_id in configured_any:
                configured_any.add(dept.id)
                changed = True

    unassigned = [
        {
            "id": dept.id,
            "name": dept.name,
            "parent_id": dept.parent_id,
        }
        for dept in departments
        if dept.id not in configured_any
    ]
    return {
        "rules": result_rules,
        "departments": [
            {
                "id": dept.id,
                "name": dept.name,
                "parent_id": dept.parent_id,
                "leader_id": dept.leader_id,
            }
            for dept in departments
        ],
        "unassigned_departments": unassigned,
    }


def _validate_payload_rules(
    payload: Any, departments: dict[str, Department]
) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise RuleConfigError("请求体必须是对象")
    raw_rules = payload.get("rules")
    if not isinstance(raw_rules, list):
        raise RuleConfigError("rules 必须是数组")

    seen_keys: set[str] = set()
    bound_depts: list[tuple[str, str]] = []  # (dept_id, rule_name)
    bound_dept_ids: set[str] = set()
    normalized: list[dict[str, Any]] = []

    for index, raw in enumerate(raw_rules):
        if not isinstance(raw, dict):
            raise RuleConfigError(f"第 {index + 1} 条规则格式不正确")
        rule_key = str(raw.get("rule_key") or "").strip()
        rule_name = str(raw.get("rule_name") or "").strip()
        rule_type = str(raw.get("rule_type") or "").strip()
        if not rule_key:
            raise RuleConfigError(f"第 {index + 1} 条规则缺少 rule_key")
        if not rule_name:
            raise RuleConfigError(f"规则 {rule_key} 缺少名称")
        if rule_key in seen_keys:
            raise RuleConfigError(f"rule_key 重复：{rule_key}")
        seen_keys.add(rule_key)
        try:
            config = validate_config(rule_type, raw.get("config") or {})
        except RuleConfigError as exc:
            raise RuleConfigError(f"规则「{rule_name}」配置错误：{exc}") from exc
        enabled = bool(raw.get("enabled", True))
        sort_order = raw.get("sort_order", 0)
        if not isinstance(sort_order, int) or isinstance(sort_order, bool):
            raise RuleConfigError(f"规则「{rule_name}」sort_order 必须是整数")
        raw_depts = raw.get("departments") or []
        if not isinstance(raw_depts, list):
            raise RuleConfigError(f"规则「{rule_name}」departments 必须是数组")
        dept_entries: list[dict[str, Any]] = []
        used_in_rule: set[str] = set()
        for raw_dept in raw_depts:
            if not isinstance(raw_dept, dict):
                raise RuleConfigError(f"规则「{rule_name}」的部门绑定格式不正确")
            dept_id = str(raw_dept.get("department_id") or "").strip()
            if not dept_id:
                raise RuleConfigError(f"规则「{rule_name}」存在空的部门绑定")
            if dept_id not in departments:
                raise RuleConfigError(f"规则「{rule_name}」绑定了不存在的部门：{dept_id}")
            if dept_id in used_in_rule:
                raise RuleConfigError(f"规则「{rule_name}」重复绑定同一部门")
            used_in_rule.add(dept_id)
            if enabled and dept_id in bound_dept_ids:
                raise RuleConfigError(
                    f"部门「{departments[dept_id].name}」被多条规则重复绑定"
                )
            if enabled:
                bound_dept_ids.add(dept_id)
                bound_depts.append((dept_id, rule_name))
            dept_entries.append(
                {
                    "department_id": dept_id,
                    "leader_exempt": bool(raw_dept.get("leader_exempt", False)),
                }
            )
        normalized.append(
            {
                "rule_key": rule_key,
                "rule_name": rule_name,
                "rule_type": rule_type,
                "config": config,
                "enabled": enabled,
                "sort_order": sort_order,
                "departments": dept_entries,
            }
        )

    # 校验绑定部门之间不能互为祖先/后代（只看启用中的绑定）
    for i, (dept_a, rule_a) in enumerate(bound_depts):
        ancestors_a = set(_ancestors(dept_a, departments)[1:])
        for dept_b, rule_b in bound_depts[i + 1 :]:
            if dept_b in ancestors_a or dept_a in set(
                _ancestors(dept_b, departments)[1:]
            ):
                name_a = departments[dept_a].name
                name_b = departments[dept_b].name
                raise RuleConfigError(
                    f"部门「{name_a}」与「{name_b}」互为上下级，不能同时作为绑定根部门"
                    f"（规则「{rule_a}」/「{rule_b}」）"
                )
    return normalized


def replace_rules(
    db: Session, payload: Any, *, operator_id: str | None
) -> None:
    """全量替换规则与绑定（先校验后事务写入）。"""
    departments = {
        row.id: row for row in db.execute(select(Department)).scalars()
    }
    normalized = _validate_payload_rules(payload, departments)
    now = date.today()
    # 先删除所有绑定再删除规则，避免外键/唯一约束冲突
    db.execute(delete(AttendanceRuleDepartment))
    db.execute(delete(AttendanceDepartmentRule))
    db.flush()
    from datetime import datetime

    stamp = datetime.utcnow()
    for item in normalized:
        rule = AttendanceDepartmentRule(
            rule_key=item["rule_key"],
            rule_name=item["rule_name"],
            rule_type=item["rule_type"],
            config=item["config"],
            enabled=item["enabled"],
            sort_order=item["sort_order"],
            updated_by=operator_id,
            created_at=stamp,
            updated_at=stamp,
        )
        db.add(rule)
        db.flush()
        for entry in item["departments"]:
            db.add(
                AttendanceRuleDepartment(
                    rule_id=rule.id,
                    department_id=entry["department_id"],
                    leader_exempt=entry["leader_exempt"],
                    created_at=stamp,
                )
            )
    db.flush()
    logger.info(
        "attendance rule config updated rules=%d bindings=%d operator=%s day=%s",
        len(normalized),
        sum(len(item["departments"]) for item in normalized),
        operator_id or "-",
        now.isoformat(),
    )


def no_shift_department_ids(db: Session) -> set[str]:
    """返回「无排班部门」ID 集合：环境变量名单中未命中任何启用规则绑定的部门（含下级）。"""
    from ..core.config import settings
    from .access_control import _department_descendants
    from .attendance_settings import no_shift_override

    departments = list(db.execute(select(Department)).scalars())
    dept_by_id = {dept.id: dept for dept in departments}
    overridden, override_ids = no_shift_override(db)
    if overridden:
        # 工作台「考勤设置」配置了免排班部门（可为空列表 = 无免排班部门），优先于环境变量。
        root_ids = {dept_id for dept_id in override_ids if dept_id in dept_by_id}
        names: set[str] = set()
    else:
        names = {
            part.strip()
            for part in (settings.attendance_no_shift_departments or "").split(",")
            if part.strip()
        }
        if not names:
            return set()
        root_ids = {dept.id for dept in departments if dept.name in names}
    if not root_ids:
        if not names:
            return set()
        logger.warning("考勤无排班部门配置未匹配到任何部门，本次按全部有排班处理")
        return set()
    expanded = set(root_ids) | set(_department_descendants(db, root_ids))
    book = load_rule_book(db)
    configured: set[str] = set()
    for dept in departments:
        if book.is_configured_department(dept.id):
            configured.add(dept.id)
    result: set[str] = set()
    for dept_id in expanded:
        if dept_id in configured:
            continue
        # 绑定根的下级也算配置（已由 is_configured_department 覆盖）
        result.add(dept_id)
    # 去掉未在部门表中的 id
    return {dept_id for dept_id in result if dept_id in dept_by_id}


# ---------------------------------------------------------------------------
# 批量加载：请假、自然月判定
# ---------------------------------------------------------------------------


def load_leave_dates(
    db: Session, employee_ids: Iterable[str], start_date: date, end_date: date
) -> dict[str, set[date]]:
    """加载区间内员工已审批的「年假/事假」日期（每人每天取最新启用版本）。"""
    ids = {str(eid) for eid in employee_ids if eid}
    if not ids:
        return {}
    rules = list(
        db.execute(
            select(WorkdayRule)
            .where(
                WorkdayRule.rule_date >= start_date,
                WorkdayRule.rule_date <= end_date,
                WorkdayRule.rule_type == RULE_TYPE_LEAVE,
                WorkdayRule.status == RULE_STATUS_ENABLED,
                WorkdayRule.employee_id.in_(ids),
            )
            .order_by(
                WorkdayRule.employee_id,
                WorkdayRule.rule_date,
                WorkdayRule.version_no.desc(),
            )
        ).scalars()
    )
    latest: dict[tuple[str, date], WorkdayRule] = {}
    for rule in rules:
        if not rule.employee_id or rule.rule_date is None:
            continue
        key = (rule.employee_id, rule.rule_date)
        if key not in latest:
            latest[key] = rule
    result: dict[str, set[date]] = defaultdict(set)
    for (employee_id, rule_date), rule in latest.items():
        text_value = (rule.description or "").strip()
        if "年假" in text_value or "事假" in text_value:
            result[employee_id].add(rule_date)
    return dict(result)


def load_month_judgments(
    db: Session,
    employees: Iterable[Employee],
    book: RuleBook,
    year: int,
    month: int,
    *,
    today: date,
    department_by_employee: dict[str, str | None] | None = None,
) -> dict[str, dict[date, judgment.DayJudgment]]:
    """批量计算若干员工在某自然月的生效判定（只对配置规则员工）。

    返回 ``{employee_id: {date: DayJudgment}}``；legacy 员工不在返回中。
    ``department_by_employee`` 可传入已解析的部门映射（如主岗/兼岗）。
    """
    employee_list = list(employees)
    if not employee_list:
        return {}
    effective_by_employee: dict[str, EffectiveRule] = {}
    for employee in employee_list:
        dept_id = (
            department_by_employee.get(employee.id)
            if department_by_employee is not None
            else employee.department_id
        )
        rule = resolve_employee_rule(employee, dept_id, book)
        if not rule.is_legacy:
            effective_by_employee[employee.id] = rule
    if not effective_by_employee:
        return {}

    days = judgment.month_range(year, month)
    start_date, end_date = days[0], days[-1]
    ids = set(effective_by_employee)

    records_by_employee: dict[str, dict[date, list[AttendanceRecord]]] = defaultdict(
        lambda: defaultdict(list)
    )
    rows = list(
        db.execute(
            select(AttendanceRecord)
            .where(
                AttendanceRecord.employee_id.in_(ids),
                AttendanceRecord.work_date >= start_date,
                AttendanceRecord.work_date <= end_date,
            )
            .order_by(
                AttendanceRecord.employee_id,
                AttendanceRecord.work_date,
                AttendanceRecord.shift_seq,
            )
        ).scalars()
    )
    for row in rows:
        records_by_employee[row.employee_id][row.work_date].append(row)

    shift_by_employee: dict[str, dict[date, EmployeeShiftDay]] = defaultdict(dict)
    shift_rows = list(
        db.execute(
            select(EmployeeShiftDay)
            .where(
                EmployeeShiftDay.employee_id.in_(ids),
                EmployeeShiftDay.work_date >= start_date,
                EmployeeShiftDay.work_date <= end_date,
            )
            .order_by(EmployeeShiftDay.id)
        ).scalars()
    )
    for shift_row in shift_rows:
        shift_by_employee[shift_row.employee_id].setdefault(
            shift_row.work_date, shift_row
        )

    leave_by_employee = load_leave_dates(db, ids, start_date, end_date)

    result: dict[str, dict[date, judgment.DayJudgment]] = {}
    for employee_id, rule in effective_by_employee.items():
        # 当月没有任何排班数据的员工不参与规则引擎，调用方回退旧口径（按打卡记录）。
        if employee_id not in shift_by_employee:
            continue
        result[employee_id] = judgment.judge_month(
            records_by_employee.get(employee_id, {}),
            shift_by_employee.get(employee_id, {}),
            leave_by_employee.get(employee_id, set()),
            rule,
            today=today,
            dates=days,
        )
    return result


def employees_with_schedule_in_range(
    db: Session,
    employee_ids: Iterable[str],
    start_date: date,
    end_date: date,
) -> set[str]:
    """返回区间内有任意排班记录（employee_shift_day）的员工 ID 集合。"""
    ids = {str(eid) for eid in employee_ids if eid}
    if not ids:
        return set()
    rows = db.execute(
        select(EmployeeShiftDay.employee_id)
        .where(
            EmployeeShiftDay.employee_id.in_(ids),
            EmployeeShiftDay.work_date >= start_date,
            EmployeeShiftDay.work_date <= end_date,
        )
        .distinct()
    ).scalars()
    return {str(value) for value in rows if value is not None}


def employees_missing_schedule(
    db: Session,
    employee_ids: Iterable[str],
    months: Iterable[tuple[int, int]],
) -> set[str]:
    """返回在给定自然月中有任一月完全缺少排班数据的员工 ID 集合。"""
    ids = {str(eid) for eid in employee_ids if eid}
    month_list = sorted(set(months))
    if not ids or not month_list:
        return set()
    first_year, first_month = month_list[0]
    start_date = date(first_year, first_month, 1)
    last_year, last_month = month_list[-1]
    if last_month == 12:
        end_date = date(last_year + 1, 1, 1)
    else:
        end_date = date(last_year, last_month + 1, 1)
    end_date = end_date.replace(day=1)
    rows = db.execute(
        select(EmployeeShiftDay.employee_id, EmployeeShiftDay.work_date).where(
            EmployeeShiftDay.employee_id.in_(ids),
            EmployeeShiftDay.work_date >= start_date,
            EmployeeShiftDay.work_date < end_date,
        )
    ).all()
    seen: dict[str, set[tuple[int, int]]] = defaultdict(set)
    for employee_id, work_date in rows:
        if work_date is not None:
            seen[str(employee_id)].add((work_date.year, work_date.month))
    missing: set[str] = set()
    for employee_id in ids:
        covered = seen.get(employee_id, set())
        if any(month not in covered for month in month_list):
            missing.add(employee_id)
    return missing
