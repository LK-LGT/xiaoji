"""考勤周期提醒（周/月/核对）的发送日志、核对状态与异议（2026-12-14）。

三张表各管一件事：

- ``attendance_period_notice_log``：逐人逐周期的发送日志。
  唯一键 ``(notice_type, period_key, employee_id)`` 是「只推一次」的物理保证。
- ``attendance_month_reconcile``：月度核对状态机
  （pending → confirmed / disputed → reminded → locked）。
- ``attendance_month_dispute``：员工对某一天的异议，**只留痕**，
  不改 ``attendance_record``、不进算分。
"""
from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from .models import Base


def _now() -> datetime:
    """与全库约定一致：UTC、去掉 tzinfo（数据库存 naive UTC）。"""
    return datetime.now(UTC).replace(tzinfo=None)


#: notice_type 取值
NOTICE_WEEKLY = "weekly"
NOTICE_MONTHLY = "monthly"
NOTICE_RECONCILE = "reconcile"
NOTICE_REMIND = "remind"
NOTICE_LOCK = "lock"
#: 人事部每日考勤异常日报；period_key = 日期 YYYY-MM-DD
NOTICE_HR_DAILY = "hr_daily"
#: 排班与打卡对冲提醒（排休/请假但实际有打卡）；period_key = 日期 YYYY-MM-DD
NOTICE_REST_WORK = "rest_work"


class AttendancePeriodNoticeLog(Base):
    """一个员工一个周期一行；唯一键保证补跑/重启都不会重复发送。"""

    __tablename__ = "attendance_period_notice_log"
    __table_args__ = (
        UniqueConstraint(
            "notice_type",
            "period_key",
            "employee_id",
            name="uq_attendance_period_notice",
        ),
        Index(
            "ix_attendance_period_notice_period",
            "notice_type",
            "period_key",
            "status",
        ),
        Index("ix_attendance_period_notice_employee", "employee_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    #: weekly / monthly / reconcile / remind / lock
    notice_type: Mapped[str] = mapped_column(String(16), nullable=False)
    #: weekly: ``2026-W46``；monthly/reconcile: ``2026-11``
    period_key: Mapped[str] = mapped_column(String(16), nullable=False)
    employee_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("employee.id"), nullable=False
    )
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    #: pending / sending / sent / failed / skipped_no_open_id
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: 发送时的汇总快照：{"late": 3, "missing_punch": 1, "absent_days": 4}
    summary: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_now, onupdate=_now, nullable=False
    )


class AttendanceMonthReconcile(Base):
    """员工 × 月份的核对状态。

    状态机：``pending`` →（员工点确认）``confirmed``；
    ``pending`` →（员工提异议）``disputed``，异议不改考勤，仍算未确认；
    ``pending/disputed`` →（截止日催办）``reminded``；
    ``reminded`` →（截止 +3 天）``locked``。
    ``confirmed`` 之后不再催办、不再锁定。
    """

    __tablename__ = "attendance_month_reconcile"
    __table_args__ = (
        UniqueConstraint(
            "employee_id", "period_key", name="uq_attendance_month_reconcile"
        ),
        Index("ix_attendance_month_reconcile_period", "period_key", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    employee_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("employee.id"), nullable=False
    )
    #: ``YYYY-MM``
    period_key: Mapped[str] = mapped_column(String(16), nullable=False)
    period_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    period_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    #: pending / confirmed / disputed / reminded / locked
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    dispute_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    remind_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    #: 最近一张核对卡的 message_id，便于后续更新卡片
    card_message_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_now, onupdate=_now, nullable=False
    )


class AttendanceMonthDispute(Base):
    """员工对某一天考勤的异议（只留痕，不改考勤、不进算分）。"""

    __tablename__ = "attendance_month_dispute"
    __table_args__ = (
        Index(
            "ix_attendance_month_dispute_period", "period_key", "status"
        ),
        Index("ix_attendance_month_dispute_employee", "employee_id", "work_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    employee_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("employee.id"), nullable=False
    )
    period_key: Mapped[str] = mapped_column(String(16), nullable=False)
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    #: rest / business_trip / field_work / forgot_punch / system_error / other
    reason: Mapped[str] = mapped_column(String(32), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: card / chat
    source: Mapped[str] = mapped_column(String(16), default="card", nullable=False)
    #: pending / accepted / rejected
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    handled_by: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("employee.id"), nullable=True
    )
    handled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)


class AttendanceRestBalance(Base):
    """月度考勤核对审核通过后，结转到次月的余休余额（小时口径，迁移 0069）。

    - ``source_period_key``：产生余休的月份（如 ``2026-12``）；
    - ``period_key``：余额生效的月份（次月，如 ``2027-01``）；
    - ``carry_days`` × ``daily_hours`` = ``carry_hours``（天数换算成小时）；
    - 次月有请假/调休时按小时抵扣，剩余 = carry_hours − 抵扣小时。
    """

    __tablename__ = "attendance_rest_balance"
    __table_args__ = (
        UniqueConstraint("employee_id", "period_key", name="uq_attendance_rest_balance"),
        Index("ix_attendance_rest_balance_period", "period_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    employee_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("employee.id"), nullable=False
    )
    source_period_key: Mapped[str] = mapped_column(String(16), nullable=False)
    period_key: Mapped[str] = mapped_column(String(16), nullable=False)
    carry_days: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    daily_hours: Mapped[float] = mapped_column(Float, default=9.0, nullable=False)
    carry_hours: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    approved_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approved_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_now, onupdate=_now, nullable=False
    )
