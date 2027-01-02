"""【多部门差异化考勤规则】配置模型（迁移 0058，2026-12-18）。

- ``attendance_department_rule``：一条可复用规则（弹性班/固定班/排班缓冲/只看工时）；
- ``attendance_rule_department``：规则绑定的根部门（生效范围为该部门及全部下级），
  并标记该部门主管是否免打卡。

判定结果不落库，由 ``attendance_judgment`` 读取时现算，改动规则立即生效。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from .models import Base, _now


class AttendanceDepartmentRule(Base):
    __tablename__ = "attendance_department_rule"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    rule_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    rule_name: Mapped[str] = mapped_column(String(128), nullable=False)
    rule_type: Mapped[str] = mapped_column(String(32), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_now, onupdate=_now, nullable=False
    )


class AttendanceRuleDepartment(Base):
    __tablename__ = "attendance_rule_department"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    rule_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("attendance_department_rule.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    department_id: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True
    )
    leader_exempt: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)


class AttendanceSetting(Base):
    """【考勤记录模板/口径】人事部管理员可配置项（迁移 0066，2027-01-02）。

    单行表（id='default'），未落库时全部回退代码默认/环境变量：
    - ``rest_mode``：现月休计算方式 weekly（按周休日）/ schedule（按排班表）/ fixed（固定天数）；
    - ``rest_weekday``：周休日（周一=0..周日=6），weekly 模式使用；
    - ``fixed_rest_days``：固定应休天数，fixed 模式使用；
    - ``default_daily_hours``：班次取不到时使用的默认日工时（小时）；
    - ``no_shift_department_ids``：免排班部门 ID 列表；为空列表表示明确「无免排班部门」，
      NULL 表示沿用环境变量 ``ATTENDANCE_NO_SHIFT_DEPARTMENTS``。
    """

    __tablename__ = "attendance_setting"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default="default")
    rest_mode: Mapped[str] = mapped_column(String(16), default="weekly", nullable=False)
    rest_weekday: Mapped[int] = mapped_column(Integer, default=6, nullable=False)
    fixed_rest_days: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    default_daily_hours: Mapped[float] = mapped_column(Float, default=9.0, nullable=False)
    no_shift_department_ids: Mapped[list[str] | None] = mapped_column(
        JSON, nullable=True, default=None
    )
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_now, onupdate=_now, nullable=False
    )


class AttendanceRestRule(Base):
    """【部门/个人休息制度】覆盖全局现月休口径（迁移 0067，2027-01-02）。

    优先级：员工 > 所在部门（沿上级部门链就近）> 全局 ``attendance_setting``。
    用于处理「同一部门里某人大小周 / 某人单双休不同」这类情况：
    - ``rest_mode = weekly``：每周固定周休日 ``rest_weekday``（单休）；
    - ``rest_mode = alternating``：大小周，按 ``anchor_date`` 所在周为基准交替，
      大周休 ``big_rest_weekdays``（默认周六+周日），小周休 ``small_rest_weekdays``（默认周日）；
    - ``rest_mode = schedule``：按飞书排班表实际休息日；
    - ``rest_mode = fixed``：每月固定 ``fixed_rest_days`` 天。
    """

    __tablename__ = "attendance_rest_rule"
    __table_args__ = (
        UniqueConstraint("scope_type", "scope_id", name="uq_attendance_rest_rule_scope"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope_type: Mapped[str] = mapped_column(String(16), nullable=False)
    scope_id: Mapped[str] = mapped_column(String(64), nullable=False)
    rest_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    rest_weekday: Mapped[int | None] = mapped_column(Integer, nullable=True)
    big_rest_weekdays: Mapped[list[int] | None] = mapped_column(JSON, nullable=True)
    small_rest_weekdays: Mapped[list[int] | None] = mapped_column(JSON, nullable=True)
    fixed_rest_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    anchor_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    anchor_big: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_now, onupdate=_now, nullable=False
    )
