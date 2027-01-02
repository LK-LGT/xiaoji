"""四色性格测试（招聘版）模型（迁移 0068，2027-01-02 并入喜又人力）。

原独立服务 ``四色性格测试复刻/04-招聘版`` 的 positions / submissions / outbox
三张表迁移到业务库，字段语义保持不变：

- ``personality_position``：岗位码（code 印在二维码链接里）；
- ``personality_submission``：一次 40 题 DISC 测评提交；
- ``personality_outbox``：飞书群卡片推送事件（同步投递 + 定时重试）。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .models import Base, _now


class PersonalityPosition(Base):
    __tablename__ = "personality_position"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)


class PersonalitySubmission(Base):
    __tablename__ = "personality_submission"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    position_code: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    position_name: Mapped[str] = mapped_column(String(60), nullable=False)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    phone: Mapped[str] = mapped_column(String(11), nullable=False)
    d: Mapped[int] = mapped_column(Integer, nullable=False)
    i: Mapped[int] = mapped_column(Integer, nullable=False)
    s: Mapped[int] = mapped_column(Integer, nullable=False)
    c: Mapped[int] = mapped_column(Integer, nullable=False)
    dominant: Mapped[str] = mapped_column(String(16), nullable=False)
    answers: Mapped[str] = mapped_column(Text, nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)


class PersonalityOutbox(Base):
    __tablename__ = "personality_outbox"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(40), unique=True, index=True, nullable=False)
    submission_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), default="feishu_card", nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
