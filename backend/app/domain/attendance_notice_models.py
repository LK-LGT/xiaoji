"""考勤异常次日提醒的批次与逐人日志（2026-12-11）。"""
from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Date,
    DateTime,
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


class AttendanceAnomalyNoticeRun(Base):
    """一个 work_date 一行，记录这一天整体处理到哪一步。"""

    __tablename__ = "attendance_anomaly_notice_run"
    __table_args__ = (
        UniqueConstraint("work_date", name="uq_attendance_notice_run_date"),
        Index("ix_attendance_notice_run_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    #: pending / running / done / skipped
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    #: ok / partial / failed / skipped；NULL = 本轮尚未同步
    sync_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    candidate_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sent_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_now, onupdate=_now, nullable=False
    )


class AttendanceAnomalyNoticeLog(Base):
    """逐人发送日志；``(employee_id, work_date)`` 唯一保证只发一次。"""

    __tablename__ = "attendance_anomaly_notice_log"
    __table_args__ = (
        UniqueConstraint("employee_id", "work_date", name="uq_attendance_notice_log"),
        Index("ix_attendance_notice_log_date_status", "work_date", "status"),
        Index("ix_attendance_notice_log_employee", "employee_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    employee_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("employee.id"), nullable=False
    )
    #: pending / sending / sent / failed / skipped_no_open_id / skipped_corrected
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: 发送时的异常快照：[{shiftSeq, taskShiftType, shift, types}]
    anomaly_detail: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_now, onupdate=_now, nullable=False
    )


class AttendanceEarlyWarningLog(Base):
    """仓储弹性班工时预警日志；``(employee_id, month_key)`` 唯一，每人每月只提醒一次。"""

    __tablename__ = "attendance_early_warning_log"
    __table_args__ = (
        UniqueConstraint("employee_id", "month_key", name="uq_attendance_early_warning"),
        Index("ix_attendance_early_warning_month", "month_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    employee_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("employee.id"), nullable=False
    )
    #: 业务月份 YYYY-MM
    month_key: Mapped[str] = mapped_column(String(7), nullable=False)
    #: 触发时当月累计早退（工时不足）分钟数
    total_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    #: pending / sending / sent / failed / skipped_no_open_id
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_now, onupdate=_now, nullable=False
    )
