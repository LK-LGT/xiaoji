# 考勤异常次日提醒 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** D 日有迟到/早退/缺卡的员工，D+1 日 10:00 收到一条飞书私聊卡片；同一员工同一天只发一次，补卡修正后不补发，批次与逐人日志可在 HR 页面查询。

**Architecture:** 独立调度线程（60s tick，业务本地 UTC+8）在每天 10:00 后按 `work_date` 串行处理。每天先做一次单日增量同步刷新 `anomaly_types`，再按 `(employee_id, work_date)` 唯一键占位并发送；批次表记录整体进度，逐人日志记录发送状态与重试次数。

**Tech Stack:** Python 3.12 / FastAPI / SQLAlchemy 2 / Alembic / SQLite + PostgreSQL / Vue 3 + Element Plus / pytest / node:test

**Spec:** `framework/docs/33-考勤异常次日提醒-20261211.md`

## Global Constraints

- 业务时间统一按 **UTC+8** 解释；调度用 `weekly_report_reminder.local_now()`，不要用服务器 `datetime.now()`。
- 默认 **关闭**：`ATTENDANCE_ANOMALY_NOTICE_ENABLED=false`；默认推送时间 **10:00**；补跑窗口 **2 天**；最多重试 **3 次**。
- 只提醒 `late` / `early_leave` / `missing_punch`；`leave` / `outside` / `overtime` 不提醒。
- 同一 `(employee_id, work_date)` 只能有一条日志；唯一键是「只推一次」的物理保证。
- 考勤数据只产出 `reference_only` 证据，**禁止**写 `MetricValue` 算分集。
- 日志、接口、异常信息不得出现 `feishu_open_id`、姓名、手机号、卡片正文、`raw_json`。
- 新表同时兼容 SQLite 与 PostgreSQL；只新增表，不改存量表。
- API 响应统一 `{"code": 0, "data": ...}`；权限统一用 `PermissionAction.SYNC_ATTENDANCE`。
- 测试数据库使用内存 SQLite；测试通过 `db` / `client` / `now` 注入，不依赖真实飞书。
- **本计划不自动执行 git commit**：用户尚未授权提交。每个任务结束只跑测试并汇报；用户明确说「提交」后再统一提交。

## Review Focus

1. **补卡两个时点**：发送前补卡 → 不发；发送后补卡 → 不补发。对应 Task 3 的 `test_corrected_before_send_is_skipped` / `test_sends_once_and_marks_batch_done`。
2. **跨天与宕机**：10:00 前启动、10:00 后启动、宕机一天，必须补跑且不回溯过久。对应 Task 4 的 `test_target_dates_bootstrap_only_yesterday` / `test_target_dates_catchup_marks_old_days_skipped`。
3. **多实例并发**：锁被占时不能重复发送。对应 Task 4 的 `test_lock_occupied_skips`。
4. **发送中崩溃**：`sending` 悬挂不能无限重试或重复发。对应 Task 3 的 `test_stale_sending_is_not_resent`。
5. **无 open_id / 飞书凭证缺失**：不能整批崩，必须可见地跳过。对应 Task 3 的 `test_missing_open_id_is_skipped` 与 Task 4 的 `test_run_once_without_feishu_returns_error`。

---

### Task 1: 配置、模型与迁移

**Files:**
- Modify: `backend/app/core/config.py:527-538`（在员工周报提醒配置后追加）
- Create: `backend/app/domain/attendance_notice_models.py`
- Modify: `backend/app/domain/models.py:1453-1466`（末尾导入新模型模块）
- Create: `backend/migrations/versions/0056_attendance_anomaly_notice.py`
- Test: `backend/app/tests/test_attendance_anomaly_notice_models.py`

**Interfaces:**
- Consumes: `backend/app/domain/models.py` 的 `Base`、`Employee.id`。
- Produces:
  - `AttendanceAnomalyNoticeRun`（表 `attendance_anomaly_notice_run`）
  - `AttendanceAnomalyNoticeLog`（表 `attendance_anomaly_notice_log`）
  - 配置项 `settings.attendance_anomaly_notice_enabled` / `_hour` / `_minute` / `_catchup_days` / `_max_attempts` / `_web_base_url`

- [ ] **Step 1: 写失败测试**

```python
"""考勤异常提醒模型与配置（2026-12-11）。"""
from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError

from backend.app.core.config import settings
from backend.app.domain.attendance_notice_models import (
    AttendanceAnomalyNoticeLog,
    AttendanceAnomalyNoticeRun,
)
from backend.app.domain.models import Employee


def test_tables_registered():
    assert AttendanceAnomalyNoticeRun.__tablename__ == "attendance_anomaly_notice_run"
    assert AttendanceAnomalyNoticeLog.__tablename__ == "attendance_anomaly_notice_log"


def test_run_work_date_is_unique(db):
    db.add(AttendanceAnomalyNoticeRun(work_date=date(2026, 12, 10)))
    db.commit()
    db.add(AttendanceAnomalyNoticeRun(work_date=date(2026, 12, 10)))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_log_employee_date_is_unique(db):
    db.add(Employee(id="E1", name="张三", employment_status="active", account_status="enabled"))
    db.commit()
    db.add(AttendanceAnomalyNoticeLog(work_date=date(2026, 12, 10), employee_id="E1"))
    db.commit()
    db.add(AttendanceAnomalyNoticeLog(work_date=date(2026, 12, 10), employee_id="E1"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_settings_default_off():
    assert settings.attendance_anomaly_notice_enabled is False
    assert settings.attendance_anomaly_notice_hour == 10
    assert settings.attendance_anomaly_notice_minute == 0
    assert settings.attendance_anomaly_notice_catchup_days == 2
    assert settings.attendance_anomaly_notice_max_attempts == 3
    assert settings.attendance_anomaly_notice_web_base_url == ""
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest backend/app/tests/test_attendance_anomaly_notice_models.py -q`
Expected: FAIL，`ModuleNotFoundError: backend.app.domain.attendance_notice_models` 或 `AttributeError`。

- [ ] **Step 3: 加配置项**

在 `backend/app/core/config.py` 的 `weekly_report_reminder_scheduler_enabled` 之后追加：

```python
    # ─────────────────────────────────────────────────────────────
    # ★ 考勤异常次日提醒（2026-12-11）
    #
    # ⚠️ **默认关闭** —— 会主动给员工发飞书私聊，必须业务确认后开启。
    # 只提醒迟到/早退/缺卡；请假/外勤/加班不提醒。
    # ─────────────────────────────────────────────────────────────
    attendance_anomaly_notice_enabled: bool = False
    attendance_anomaly_notice_hour: int = 10
    attendance_anomaly_notice_minute: int = 0
    #: 服务宕机后最多补跑几天；更早的日期只记 skipped 批次，不再打扰员工。
    attendance_anomaly_notice_catchup_days: int = 2
    attendance_anomaly_notice_max_attempts: int = 3
    #: 卡片「查看我的考勤」链接前缀；为空回退 weekly_report_web_base_url。
    attendance_anomaly_notice_web_base_url: str = ""
```

- [ ] **Step 4: 写模型**

创建 `backend/app/domain/attendance_notice_models.py`：

```python
"""考勤异常次日提醒的批次与逐人日志（2026-12-11）。"""
from __future__ import annotations

from datetime import date, datetime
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
    return datetime.now()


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
```

在 `backend/app/domain/models.py` 末尾按字母序加入：

```python
from . import attendance_notice_models as _attendance_notice_models  # noqa: E402,F401
```

- [ ] **Step 5: 写迁移**

创建 `backend/migrations/versions/0056_attendance_anomaly_notice.py`：

```python
"""考勤异常次日提醒：批次表 + 逐人日志（2026-12-11）。

Revision ID: 0056_attendance_anomaly_notice
Revises: 0055_employee_weekly_report
"""

import sqlalchemy as sa
from alembic import op

revision = "0056_attendance_anomaly_notice"
down_revision = "0055_employee_weekly_report"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "attendance_anomaly_notice_run",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("sync_status", sa.String(length=16), nullable=True),
        sa.Column("candidate_count", sa.Integer(), nullable=False),
        sa.Column("sent_count", sa.Integer(), nullable=False),
        sa.Column("failed_count", sa.Integer(), nullable=False),
        sa.Column("skipped_count", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("work_date", name="uq_attendance_notice_run_date"),
    )
    op.create_index(
        "ix_attendance_notice_run_status",
        "attendance_anomaly_notice_run",
        ["status"],
    )

    op.create_table(
        "attendance_anomaly_notice_log",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("employee_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=True),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("anomaly_detail", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["employee_id"], ["employee.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "employee_id", "work_date", name="uq_attendance_notice_log"
        ),
    )
    op.create_index(
        "ix_attendance_notice_log_date_status",
        "attendance_anomaly_notice_log",
        ["work_date", "status"],
    )
    op.create_index(
        "ix_attendance_notice_log_employee",
        "attendance_anomaly_notice_log",
        ["employee_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_attendance_notice_log_employee", table_name="attendance_anomaly_notice_log")
    op.drop_index(
        "ix_attendance_notice_log_date_status", table_name="attendance_anomaly_notice_log"
    )
    op.drop_table("attendance_anomaly_notice_log")
    op.drop_index("ix_attendance_notice_run_status", table_name="attendance_anomaly_notice_run")
    op.drop_table("attendance_anomaly_notice_run")
```

- [ ] **Step 6: 运行测试确认通过**

Run: `python -m pytest backend/app/tests/test_attendance_anomaly_notice_models.py -q`
Expected: PASS（4 passed）。

- [ ] **Step 7: 校验迁移与 ORM 一致**

Run: `cd backend && python -m alembic upgrade head`
Expected: 升级到 `0056_attendance_anomaly_notice`，无报错。
Run: `cd .. && python -m pytest backend/app/tests/test_migration_orm_schema_parity.py -q`
Expected: PASS。

---

### Task 2: 候选收集与飞书卡片

**Files:**
- Create: `backend/app/services/attendance_anomaly_notice.py`
- Modify: `backend/app/services/feishu_card.py:1825` 之后（在周报提醒卡后追加）
- Create: `backend/app/tests/attendance_notice_test_utils.py`
- Test: `backend/app/tests/test_attendance_anomaly_notice_candidates.py`

**Interfaces:**
- Consumes: `backend/app/domain/models.py` 的 `AttendanceRecord` / `Employee`；`backend/app/domain/enums.py` 的 `AttendanceAnomalyType`；`backend/app/services/feishu_card.py` 的 `build_card` / `_markdown` / `_button`。
- Produces:
  - `NOTICE_ANOMALY_TYPES: frozenset[str]`
  - `format_shift_time(value: int | None) -> str | None`
  - `NoticeEntry` / `NoticeCandidate`
  - `collect_candidates(db: Session, work_date: date) -> list[NoticeCandidate]`
  - `build_notice_card(candidate: NoticeCandidate, *, web_base_url: str) -> dict[str, Any]`
  - `build_attendance_anomaly_notice_card(*, work_date: str, entries: list[dict[str, Any]], url: str = "") -> dict[str, Any]`

- [ ] **Step 1: 写测试共用夹具**

创建 `backend/app/tests/attendance_notice_test_utils.py`：

```python
"""考勤异常提醒测试共用夹具（2026-12-11）。"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from backend.app.domain.models import AttendanceRecord, Employee

LOCAL_TZ = timezone(timedelta(hours=8))


def epoch(hour: int, minute: int = 0, day: date = date(2026, 12, 10)) -> int:
    return int(datetime(day.year, day.month, day.day, hour, minute, tzinfo=LOCAL_TZ).timestamp())


def add_employee(
    db,
    *,
    id: str = "E1",
    name: str = "张三",
    open_id: str | None = "ou_1",
    employment_status: str = "active",
    department_id: str | None = None,
) -> Employee:
    employee = Employee(
        id=id,
        name=name,
        feishu_open_id=open_id,
        employment_status=employment_status,
        account_status="enabled",
        department_id=department_id,
        token_version=1,
    )
    db.add(employee)
    db.commit()
    return employee


def add_record(
    db,
    *,
    employee_id: str,
    work_date: date = date(2026, 12, 10),
    shift_seq: int = 0,
    task_shift_type: int = 0,
    anomaly_types: list[str] | None = None,
) -> AttendanceRecord:
    record = AttendanceRecord(
        id=f"{employee_id}-{work_date.isoformat()}-{shift_seq}",
        employee_id=employee_id,
        work_date=work_date,
        shift_seq=shift_seq,
        task_shift_type=task_shift_type,
        anomaly_types=anomaly_types or [],
        check_in_shift_time=epoch(9, 0, work_date),
        check_out_shift_time=epoch(18, 0, work_date),
    )
    db.add(record)
    db.commit()
    return record


class FakeNoticeClient:
    """同时实现同步拉取与卡片发送的假飞书客户端。"""

    def __init__(self, *, fail_times: int = 0, fetch_error: Exception | None = None) -> None:
        self.fail_times = fail_times
        self.fetch_error = fetch_error
        self.sent: list[tuple[str, dict]] = []
        self.fetch_calls: list[dict] = []
        self.closed = False

    def fetch_attendance_tasks(self, user_ids, start_date, end_date, need_overtime_result=True):
        if self.fetch_error is not None:
            raise self.fetch_error
        self.fetch_calls.append(
            {"user_ids": list(user_ids), "start_date": start_date, "end_date": end_date}
        )
        return []

    def send_card_message(self, receive_id: str, card: dict, **kwargs):
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("feishu send failed")
        self.sent.append((receive_id, card))
        return {"message_id": f"m{len(self.sent)}"}

    def close(self):
        self.closed = True
```

- [ ] **Step 2: 写失败测试**

创建 `backend/app/tests/test_attendance_anomaly_notice_candidates.py`：

```python
"""候选收集与卡片内容（2026-12-11）。"""
from __future__ import annotations

import json
from datetime import date

from backend.app.services.attendance_anomaly_notice import (
    build_notice_card,
    collect_candidates,
    format_shift_time,
)
from backend.app.tests.attendance_notice_test_utils import (
    add_employee,
    add_record,
    epoch,
)

D = date(2026, 12, 10)


def test_only_late_early_leave_missing_punch(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, shift_seq=0, anomaly_types=["late", "outside"])
    add_record(db, employee_id=e.id, shift_seq=1, anomaly_types=["leave"])
    add_record(db, employee_id=e.id, shift_seq=2, anomaly_types=["overtime"])

    candidates = collect_candidates(db, D)

    assert len(candidates) == 1
    assert candidates[0].employee.id == "E1"
    assert candidates[0].entries[0].types == ("late",)


def test_inactive_employee_is_ignored(db):
    e = add_employee(db, employment_status="inactive")
    add_record(db, employee_id=e.id, anomaly_types=["late"])

    assert collect_candidates(db, D) == []


def test_multiple_shifts_merge_and_sort(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, shift_seq=1, task_shift_type=1, anomaly_types=["early_leave"])
    add_record(db, employee_id=e.id, shift_seq=0, task_shift_type=0, anomaly_types=["missing_punch"])

    candidate = collect_candidates(db, D)[0]

    assert [entry.shift_seq for entry in candidate.entries] == [0, 1]
    assert candidate.entries[0].types == ("missing_punch",)
    assert candidate.entries[1].types == ("early_leave",)


def test_card_contains_date_shift_and_labels(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, anomaly_types=["late", "missing_punch"])

    card = build_notice_card(
        collect_candidates(db, D)[0],
        web_base_url="https://perf.example.com/",
    )
    text = json.dumps(card, ensure_ascii=False)

    assert "2026-12-10" in text
    assert "迟到" in text and "缺卡" in text
    assert "09:00-18:00" in text
    assert "https://perf.example.com/employee/dashboard" in text


def test_card_has_no_link_when_web_base_url_empty(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, anomaly_types=["late"])

    card = build_notice_card(collect_candidates(db, D)[0], web_base_url="")

    assert "/employee/dashboard" not in json.dumps(card, ensure_ascii=False)


def test_shift_time_is_utc_plus_8():
    assert format_shift_time(epoch(9, 0)) == "09:00"
    assert format_shift_time(None) is None
```

- [ ] **Step 3: 运行测试确认失败**

Run: `python -m pytest backend/app/tests/test_attendance_anomaly_notice_candidates.py -q`
Expected: FAIL，`ModuleNotFoundError: backend.app.services.attendance_anomaly_notice`。

- [ ] **Step 4: 实现候选收集**

创建 `backend/app/services/attendance_anomaly_notice.py`：

```python
"""考勤异常次日提醒：候选收集与发送编排（2026-12-11）。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..domain.enums import AttendanceAnomalyType
from ..domain.models import AttendanceRecord, Employee
from .feishu_card import build_attendance_anomaly_notice_card

LOCAL_TZ = timezone(timedelta(hours=8))

NOTICE_ANOMALY_TYPES = frozenset(
    {
        AttendanceAnomalyType.LATE.value,
        AttendanceAnomalyType.EARLY_LEAVE.value,
        AttendanceAnomalyType.MISSING_PUNCH.value,
    }
)
_TYPE_ORDER = (
    AttendanceAnomalyType.LATE.value,
    AttendanceAnomalyType.EARLY_LEAVE.value,
    AttendanceAnomalyType.MISSING_PUNCH.value,
)


@dataclass(frozen=True)
class NoticeEntry:
    shift_seq: int
    task_shift_type: int
    shift_label: str | None
    types: tuple[str, ...]


@dataclass(frozen=True)
class NoticeCandidate:
    employee: Employee
    work_date: date
    entries: tuple[NoticeEntry, ...]

    def card_entries(self) -> list[dict[str, Any]]:
        return [
            {
                "shiftSeq": entry.shift_seq,
                "taskShiftType": entry.task_shift_type,
                "shift": entry.shift_label,
                "types": list(entry.types),
            }
            for entry in self.entries
        ]


def format_shift_time(value: int | None) -> str | None:
    """epoch 秒 → 业务本地时间 HH:MM；缺失返回 None。"""
    if not value:
        return None
    return datetime.fromtimestamp(int(value), tz=UTC).astimezone(LOCAL_TZ).strftime("%H:%M")


def _shift_label(record: AttendanceRecord) -> str | None:
    start = format_shift_time(record.check_in_shift_time)
    end = format_shift_time(record.check_out_shift_time)
    if start and end:
        return f"{start}-{end}"
    return None


def collect_candidates(db: Session, work_date: date) -> list[NoticeCandidate]:
    """在职员工 + 命中迟到/早退/缺卡的记录，按员工合并多班段。"""
    rows = db.execute(
        select(AttendanceRecord, Employee)
        .join(Employee, Employee.id == AttendanceRecord.employee_id)
        .where(
            AttendanceRecord.work_date == work_date,
            Employee.employment_status == "active",
        )
    ).all()

    grouped: dict[str, tuple[Employee, list[NoticeEntry]]] = {}
    for record, employee in rows:
        present = set(record.anomaly_types or [])
        types = tuple(value for value in _TYPE_ORDER if value in present)
        if not types:
            continue
        entry = NoticeEntry(
            shift_seq=record.shift_seq,
            task_shift_type=record.task_shift_type,
            shift_label=_shift_label(record),
            types=types,
        )
        if employee.id not in grouped:
            grouped[employee.id] = (employee, [])
        grouped[employee.id][1].append(entry)

    candidates: list[NoticeCandidate] = []
    for employee, entries in grouped.values():
        entries.sort(key=lambda item: (item.task_shift_type, item.shift_seq))
        candidates.append(
            NoticeCandidate(
                employee=employee,
                work_date=work_date,
                entries=tuple(entries),
            )
        )
    candidates.sort(key=lambda item: item.employee.id)
    return candidates


def _web_url(web_base_url: str) -> str:
    base = (web_base_url or "").strip().rstrip("/")
    return f"{base}/employee/dashboard" if base else ""


def build_notice_card(candidate: NoticeCandidate, *, web_base_url: str) -> dict[str, Any]:
    return build_attendance_anomaly_notice_card(
        work_date=candidate.work_date.isoformat(),
        entries=candidate.card_entries(),
        url=_web_url(web_base_url),
    )
```

- [ ] **Step 5: 实现卡片构造器**

在 `backend/app/services/feishu_card.py` 的 `build_weekly_report_reminder_card` 之后追加：

```python
_ATTENDANCE_NOTICE_LABELS = {
    "late": "迟到",
    "early_leave": "早退",
    "missing_punch": "缺卡",
}


def build_attendance_anomaly_notice_card(
    *,
    work_date: str,
    entries: list[dict[str, Any]],
    url: str = "",
) -> dict[str, Any]:
    """考勤异常次日提醒卡；``url`` 为空时不发链接按钮。"""
    lines = [f"系统检测到你 **{work_date}** 的考勤有以下异常：", ""]
    for entry in entries:
        shift_seq = int(entry.get("shiftSeq") or 0)
        task_shift_type = int(entry.get("taskShiftType") or 0)
        label = "加班班段" if task_shift_type == 1 else f"班段 {shift_seq + 1}"
        shift = entry.get("shift")
        if shift:
            label += f"（{shift}）"
        types = "、".join(
            _ATTENDANCE_NOTICE_LABELS.get(str(value), str(value))
            for value in (entry.get("types") or [])
        )
        lines.append(f"- {label}：{types}")
    lines += [
        "",
        "如已补卡或已提交审批，请忽略本条提醒；如尚未处理，请及时在飞书补卡。",
    ]

    elements: list[dict[str, Any]] = [_markdown("\n".join(lines))]
    if url:
        button = _button(
            "查看我的考勤",
            "attendance_anomaly_notice_view",
            {},
            type="default",
            url=url,
            name="attendance_notice_web",
        )
        button["width"] = "fill"
        elements.append(button)

    return build_card(
        title=f"考勤异常提醒 · {work_date}",
        elements=elements,
        header_template="orange",
    )
```

- [ ] **Step 6: 运行测试确认通过**

Run: `python -m pytest backend/app/tests/test_attendance_anomaly_notice_candidates.py -q`
Expected: PASS（6 passed）。

---

### Task 3: 单日处理（重同步、去重、重试）

**Files:**
- Modify: `backend/app/services/attendance_anomaly_notice.py`（追加批次与发送逻辑）
- Test: `backend/app/tests/test_attendance_anomaly_notice_sending.py`

**Interfaces:**
- Consumes: Task 1 的两个模型；Task 2 的 `collect_candidates` / `build_notice_card`；`AttendanceSyncService.sync(start_date, end_date, *, employee_ids=None, limit=None, generate_evidence=True, need_overtime_result=True)`；`settings.attendance_anomaly_notice_*`。
- Produces:
  - `process_date(db: Session, work_date: date, *, now: datetime, client: Any, sync_client: Any | None = None) -> dict[str, Any]`
  - 返回 `{"workDate", "status", "syncStatus", "candidates", "sent", "failed", "skipped", "error"}`

- [ ] **Step 1: 写失败测试**

创建 `backend/app/tests/test_attendance_anomaly_notice_sending.py`：

```python
"""单日处理：重同步、去重、补卡、重试（2026-12-11）。"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import select

from backend.app.domain.attendance_notice_models import (
    AttendanceAnomalyNoticeLog,
    AttendanceAnomalyNoticeRun,
)
from backend.app.domain.models import AttendanceRecord
from backend.app.services.attendance_anomaly_notice import process_date
from backend.app.services.feishu_client import FeishuError
from backend.app.tests.attendance_notice_test_utils import (
    FakeNoticeClient,
    add_employee,
    add_record,
)

D = date(2026, 12, 10)
NOW = datetime(2026, 12, 11, 10, 0)


def _log(db, employee_id="E1"):
    return db.scalar(
        select(AttendanceAnomalyNoticeLog).where(
            AttendanceAnomalyNoticeLog.work_date == D,
            AttendanceAnomalyNoticeLog.employee_id == employee_id,
        )
    )


def test_sends_once_and_marks_batch_done(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, anomaly_types=["late"])
    client = FakeNoticeClient()

    first = process_date(db, D, now=NOW, client=client)

    assert first["status"] == "done"
    assert first["sent"] == 1
    assert len(client.sent) == 1
    assert len(client.fetch_calls) == 1

    second = process_date(db, D, now=NOW, client=client)

    assert second["sent"] == 1
    assert len(client.sent) == 1
    assert len(client.fetch_calls) == 1


def test_corrected_before_send_is_skipped(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, anomaly_types=["late"])
    db.add(AttendanceAnomalyNoticeRun(work_date=D, status="running"))
    db.add(
        AttendanceAnomalyNoticeLog(
            work_date=D,
            employee_id=e.id,
            status="pending",
            anomaly_detail=[],
        )
    )
    db.commit()
    record = db.scalar(select(AttendanceRecord).where(AttendanceRecord.employee_id == e.id))
    record.anomaly_types = []
    db.commit()
    client = FakeNoticeClient()

    result = process_date(db, D, now=NOW, client=client)

    assert result["sent"] == 0
    assert result["skipped"] == 1
    assert _log(db).status == "skipped_corrected"
    assert client.sent == []


def test_corrected_after_send_does_not_resend(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, anomaly_types=["late"])
    client = FakeNoticeClient()
    process_date(db, D, now=NOW, client=client)
    record = db.scalar(select(AttendanceRecord).where(AttendanceRecord.employee_id == e.id))
    record.anomaly_types = []
    db.commit()

    process_date(db, D, now=NOW + timedelta(hours=1), client=client)

    assert len(client.sent) == 1


def test_missing_open_id_is_skipped(db):
    e = add_employee(db, open_id=None)
    add_record(db, employee_id=e.id, anomaly_types=["late"])
    client = FakeNoticeClient()

    result = process_date(db, D, now=NOW, client=client)

    assert result["sent"] == 0
    assert result["skipped"] == 1
    assert _log(db).status == "skipped_no_open_id"
    assert client.sent == []


def test_failure_is_retried_then_sent(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, anomaly_types=["late"])
    client = FakeNoticeClient(fail_times=1)

    first = process_date(db, D, now=NOW, client=client)

    log = _log(db)
    assert first["status"] == "running"
    assert log.status == "failed"
    assert log.attempts == 1
    assert log.next_attempt_at == NOW + timedelta(minutes=2)

    second = process_date(db, D, now=NOW + timedelta(minutes=3), client=client)

    assert second["status"] == "done"
    assert second["sent"] == 1
    assert log.attempts == 2
    assert log.status == "sent"


def test_three_failures_are_terminal(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, anomaly_types=["late"])
    client = FakeNoticeClient(fail_times=3)

    result = None
    for offset in (0, 3, 15):
        result = process_date(db, D, now=NOW + timedelta(minutes=offset), client=client)

    log = _log(db)
    assert log.status == "failed"
    assert log.attempts == 3
    assert log.next_attempt_at is None
    assert result["status"] == "done"

    process_date(db, D, now=NOW + timedelta(minutes=30), client=client)
    assert log.attempts == 3
    assert len(client.sent) == 0


def test_sync_failure_does_not_block_send(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, anomaly_types=["late"])
    client = FakeNoticeClient(fetch_error=FeishuError("boom"))

    result = process_date(db, D, now=NOW, client=client)

    assert result["syncStatus"] == "partial"
    assert result["sent"] == 1
    assert len(client.sent) == 1


def test_stale_sending_is_not_resent(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, anomaly_types=["late"])
    db.add(
        AttendanceAnomalyNoticeLog(
            work_date=D,
            employee_id=e.id,
            status="sending",
            attempts=1,
            updated_at=NOW - timedelta(minutes=11),
        )
    )
    db.commit()
    client = FakeNoticeClient()

    result = process_date(db, D, now=NOW, client=client)

    log = _log(db)
    assert result["status"] == "done"
    assert log.status == "failed"
    assert log.last_error == "unknown_outcome"
    assert log.attempts == 3
    assert client.sent == []


def test_no_candidates_marks_done(db):
    add_employee(db)
    client = FakeNoticeClient()

    result = process_date(db, D, now=NOW, client=client)

    assert result["status"] == "done"
    assert result["candidates"] == 0
    assert client.sent == []
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest backend/app/tests/test_attendance_anomaly_notice_sending.py -q`
Expected: FAIL，`ImportError: cannot import name 'process_date'`。

- [ ] **Step 3: 实现批次与发送**

在 `backend/app/services/attendance_anomaly_notice.py` 追加（同时补 import）：

```python
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from ..core.config import settings
from ..core.observability import safe_exception_text
from ..domain.attendance_notice_models import (
    AttendanceAnomalyNoticeLog,
    AttendanceAnomalyNoticeRun,
)
from .attendance_sync import AttendanceSyncService

RUN_PENDING = "pending"
RUN_RUNNING = "running"
RUN_DONE = "done"
RUN_SKIPPED = "skipped"

STATUS_PENDING = "pending"
STATUS_SENDING = "sending"
STATUS_SENT = "sent"
STATUS_FAILED = "failed"
STATUS_SKIPPED_NO_OPEN_ID = "skipped_no_open_id"
STATUS_SKIPPED_CORRECTED = "skipped_corrected"

_TERMINAL_LOG_STATUSES = frozenset(
    {STATUS_SENT, STATUS_FAILED, STATUS_SKIPPED_NO_OPEN_ID, STATUS_SKIPPED_CORRECTED}
)


def _max_attempts() -> int:
    return max(1, int(settings.attendance_anomaly_notice_max_attempts))


def _detail(candidate: NoticeCandidate) -> list[dict[str, Any]]:
    return candidate.card_entries()


def _get_or_create_run(db: Session, work_date: date, now: datetime) -> AttendanceAnomalyNoticeRun:
    run = db.scalar(
        select(AttendanceAnomalyNoticeRun).where(
            AttendanceAnomalyNoticeRun.work_date == work_date
        )
    )
    if run is not None:
        return run
    run = AttendanceAnomalyNoticeRun(
        work_date=work_date,
        status=RUN_PENDING,
        started_at=now,
    )
    try:
        with db.begin_nested():
            db.add(run)
            db.flush()
    except IntegrityError:
        run = db.scalar(
            select(AttendanceAnomalyNoticeRun).where(
                AttendanceAnomalyNoticeRun.work_date == work_date
            )
        )
        if run is None:
            raise
    return run


def _logs_for_date(db: Session, work_date: date) -> list[AttendanceAnomalyNoticeLog]:
    return list(
        db.execute(
            select(AttendanceAnomalyNoticeLog)
            .where(AttendanceAnomalyNoticeLog.work_date == work_date)
            .order_by(AttendanceAnomalyNoticeLog.id)
        ).scalars()
    )


def _needs_sync(logs: list[AttendanceAnomalyNoticeLog]) -> bool:
    if not logs:
        return True
    return any(log.status not in _TERMINAL_LOG_STATUSES for log in logs)


def _active_employee_ids(db: Session) -> list[str]:
    return [
        str(value)
        for value in db.execute(
            select(Employee.id)
            .where(Employee.employment_status == "active")
            .order_by(Employee.id)
        ).scalars()
    ]


def _pre_sync(db: Session, work_date: date, client: Any) -> tuple[str, str]:
    try:
        report = AttendanceSyncService(db, client).sync(
            work_date,
            work_date,
            employee_ids=_active_employee_ids(db),
            generate_evidence=True,
            need_overtime_result=True,
        )
        if report.errors:
            return "partial", "; ".join(str(item) for item in report.errors)[:500]
        return "ok", ""
    except Exception as exc:  # noqa: BLE001 - 同步失败不能阻塞本地已同步数据的发送
        db.rollback()
        return "failed", safe_exception_text(exc)[:500]


def _reserve_log(
    db: Session, candidate: NoticeCandidate
) -> AttendanceAnomalyNoticeLog | None:
    row = AttendanceAnomalyNoticeLog(
        work_date=candidate.work_date,
        employee_id=candidate.employee.id,
        status=STATUS_PENDING,
        attempts=0,
        anomaly_detail=_detail(candidate),
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        return None
    return row


def _close_stale_sending(
    db: Session, work_date: date, now: datetime
) -> None:
    cutoff = now - timedelta(minutes=10)
    rows = list(
        db.execute(
            select(AttendanceAnomalyNoticeLog).where(
                AttendanceAnomalyNoticeLog.work_date == work_date,
                AttendanceAnomalyNoticeLog.status == STATUS_SENDING,
                AttendanceAnomalyNoticeLog.updated_at < cutoff,
            )
        ).scalars()
    )
    changed = False
    for row in rows:
        row.status = STATUS_FAILED
        row.attempts = _max_attempts()
        row.next_attempt_at = None
        row.last_error = "unknown_outcome"
        changed = True
    if changed:
        db.commit()


def _send_one(
    db: Session,
    log: AttendanceAnomalyNoticeLog,
    candidate: NoticeCandidate,
    client: Any,
    *,
    now: datetime,
    web_base_url: str,
) -> None:
    log.attempts += 1
    log.status = STATUS_SENDING
    log.next_attempt_at = None
    db.commit()

    try:
        client.send_card_message(
            candidate.employee.feishu_open_id or "",
            build_notice_card(candidate, web_base_url=web_base_url),
        )
    except Exception as exc:  # noqa: BLE001 - 单人失败不能阻塞其余人
        log.status = STATUS_FAILED
        log.last_error = safe_exception_text(exc)[:1000]
        max_attempts = _max_attempts()
        if log.attempts < max_attempts:
            delay = 2 if log.attempts == 1 else 10
            log.next_attempt_at = now + timedelta(minutes=delay)
        else:
            log.next_attempt_at = None
        db.commit()
        return

    log.status = STATUS_SENT
    log.sent_at = now
    log.last_error = None
    db.commit()


def _send_due(
    db: Session,
    work_date: date,
    *,
    now: datetime,
    client: Any,
    candidates: list[NoticeCandidate],
    web_base_url: str,
) -> None:
    candidate_map = {item.employee.id: item for item in candidates}
    max_attempts = _max_attempts()
    rows = list(
        db.execute(
            select(AttendanceAnomalyNoticeLog)
            .where(
                AttendanceAnomalyNoticeLog.work_date == work_date,
                AttendanceAnomalyNoticeLog.status.in_((STATUS_PENDING, STATUS_FAILED)),
                AttendanceAnomalyNoticeLog.attempts < max_attempts,
                or_(
                    AttendanceAnomalyNoticeLog.next_attempt_at.is_(None),
                    AttendanceAnomalyNoticeLog.next_attempt_at <= now,
                ),
            )
            .order_by(AttendanceAnomalyNoticeLog.id)
        ).scalars()
    )

    for log in rows:
        candidate = candidate_map.get(log.employee_id)
        if candidate is None:
            log.status = STATUS_SKIPPED_CORRECTED
            log.next_attempt_at = None
            db.commit()
            continue
        if not (candidate.employee.feishu_open_id or "").strip():
            log.status = STATUS_SKIPPED_NO_OPEN_ID
            log.next_attempt_at = None
            db.commit()
            continue
        _send_one(
            db,
            log,
            candidate,
            client,
            now=now,
            web_base_url=web_base_url,
        )


def _summarize_run(
    db: Session,
    run: AttendanceAnomalyNoticeRun,
    *,
    now: datetime,
    candidate_count: int,
    sync_status: str,
    sync_error: str,
) -> None:
    logs = _logs_for_date(db, run.work_date)
    max_attempts = _max_attempts()
    run.sync_status = sync_status
    run.candidate_count = candidate_count
    run.sent_count = sum(1 for log in logs if log.status == STATUS_SENT)
    run.failed_count = sum(1 for log in logs if log.status == STATUS_FAILED)
    run.skipped_count = sum(
        1
        for log in logs
        if log.status in (STATUS_SKIPPED_NO_OPEN_ID, STATUS_SKIPPED_CORRECTED)
    )
    run.error = sync_error or None

    retryable = any(
        log.status == STATUS_FAILED and log.attempts < max_attempts for log in logs
    )
    non_terminal = any(
        log.status in (STATUS_PENDING, STATUS_SENDING) for log in logs
    ) or retryable
    if non_terminal:
        run.status = RUN_RUNNING
    else:
        run.status = RUN_DONE
        run.finished_at = now


def _summary(run: AttendanceAnomalyNoticeRun) -> dict[str, Any]:
    return {
        "workDate": run.work_date.isoformat(),
        "status": run.status,
        "syncStatus": run.sync_status or "pending",
        "candidates": run.candidate_count,
        "sent": run.sent_count,
        "failed": run.failed_count,
        "skipped": run.skipped_count,
        "error": run.error or "",
    }


def process_date(
    db: Session,
    work_date: date,
    *,
    now: datetime,
    client: Any,
    sync_client: Any | None = None,
) -> dict[str, Any]:
    """处理一个 work_date；重复调用幂等。"""
    run = _get_or_create_run(db, work_date, now)
    if run.status in (RUN_DONE, RUN_SKIPPED):
        return _summary(run)

    run.status = RUN_RUNNING
    if run.started_at is None:
        run.started_at = now
    db.commit()

    logs = _logs_for_date(db, work_date)
    sync_status = run.sync_status or "skipped"
    sync_error = ""
    if _needs_sync(logs):
        sync_status, sync_error = _pre_sync(db, work_date, sync_client or client)
        db.commit()

    candidates = collect_candidates(db, work_date)
    existing_ids = {log.employee_id for log in _logs_for_date(db, work_date)}
    for candidate in candidates:
        if candidate.employee.id not in existing_ids:
            _reserve_log(db, candidate)
    db.commit()

    candidate_ids = {candidate.employee.id for candidate in candidates}
    for log in _logs_for_date(db, work_date):
        if log.status == STATUS_PENDING and log.employee_id not in candidate_ids:
            log.status = STATUS_SKIPPED_CORRECTED
            log.next_attempt_at = None
    db.commit()

    _close_stale_sending(db, work_date, now)
    _send_due(
        db,
        work_date,
        now=now,
        client=client,
        candidates=candidates,
        web_base_url=_notice_web_base_url(),
    )
    _summarize_run(
        db,
        run,
        now=now,
        candidate_count=len(candidates),
        sync_status=sync_status,
        sync_error=sync_error,
    )
    db.commit()
    return _summary(run)


def _notice_web_base_url() -> str:
    return (
        settings.attendance_anomaly_notice_web_base_url
        or settings.weekly_report_web_base_url
        or ""
    )
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest backend/app/tests/test_attendance_anomaly_notice_sending.py -q`
Expected: PASS（9 passed）。

- [ ] **Step 5: 跑现有考勤同步回归**

Run: `python -m pytest backend/app/tests/test_attendance_sync.py backend/app/tests/test_attendance_scheduler.py -q`
Expected: PASS，现有同步行为未变。

---

### Task 4: 调度线程与启动接线

**Files:**
- Create: `backend/app/services/attendance_anomaly_notice_scheduler.py`
- Modify: `backend/app/main.py:710-719`（启动）
- Modify: `backend/app/main.py:806-813`（停止）
- Test: `backend/app/tests/test_attendance_anomaly_notice_scheduler.py`

**Interfaces:**
- Consumes: Task 3 的 `process_date`；`job_lock_service.acquire_job_lock` / `release_job_lock` / `current_holder_id`；`weekly_report_reminder.local_now`；`observed_job`；`settings.attendance_anomaly_notice_*`。
- Produces:
  - `JOB_NAME = "attendance_anomaly_notice"`
  - `get_scheduler_status() -> dict[str, Any]`
  - `_target_dates(db, today: date, now: datetime) -> list[date]`
  - `_should_run(now: datetime) -> bool`
  - `run_once(today=None, *, now=None, db=None, client=None) -> dict[str, Any]`
  - `start()` / `stop()`

- [ ] **Step 1: 写失败测试**

创建 `backend/app/tests/test_attendance_anomaly_notice_scheduler.py`：

```python
"""调度线程：目标日期、补跑、锁、状态（2026-12-11）。"""
from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from backend.app.core.config import settings
from backend.app.domain.attendance_notice_models import AttendanceAnomalyNoticeRun
from backend.app.services import attendance_anomaly_notice_scheduler as scheduler
from backend.app.services import job_lock_service
from backend.app.tests.attendance_notice_test_utils import (
    FakeNoticeClient,
    add_employee,
    add_record,
)

D = date(2026, 12, 10)
NOW = datetime(2026, 12, 11, 10, 0)


@pytest.fixture(autouse=True)
def _reset_scheduler(monkeypatch):
    monkeypatch.setattr(scheduler, "_thread", None)
    scheduler._state.clear()
    scheduler._state.update(
        {
            "started": False,
            "last_run_at": None,
            "last_finished_at": None,
            "last_result": None,
            "last_error": "",
            "last_work_date": None,
            "last_summary": {},
            "run_count": 0,
            "skip_count": 0,
            "consecutive_failures": 0,
        }
    )
    scheduler._stop_event.clear()
    yield
    scheduler._stop_event.set()


def test_target_dates_bootstrap_only_yesterday(db):
    assert scheduler._target_dates(db, NOW.date(), NOW) == [D]


def test_target_dates_catchup_marks_old_days_skipped(db, monkeypatch):
    monkeypatch.setattr(settings, "attendance_anomaly_notice_catchup_days", 2)
    db.add(AttendanceAnomalyNoticeRun(work_date=date(2026, 12, 7), status="done"))
    db.commit()

    dates = scheduler._target_dates(db, NOW.date(), NOW)

    assert dates == [date(2026, 12, 9), D]
    skipped = db.scalar(
        select(AttendanceAnomalyNoticeRun).where(
            AttendanceAnomalyNoticeRun.work_date == date(2026, 12, 8)
        )
    )
    assert skipped is not None
    assert skipped.status == "skipped"


def test_should_run_after_configured_time(monkeypatch):
    monkeypatch.setattr(settings, "attendance_anomaly_notice_hour", 10)
    monkeypatch.setattr(settings, "attendance_anomaly_notice_minute", 0)

    assert scheduler._should_run(datetime(2026, 12, 11, 9, 59)) is False
    assert scheduler._should_run(datetime(2026, 12, 11, 10, 0)) is True


def test_run_once_sends_for_yesterday(db):
    e = add_employee(db)
    add_record(db, employee_id=e.id, work_date=D, anomaly_types=["late"])
    client = FakeNoticeClient()

    result = scheduler.run_once(now=NOW, db=db, client=client)

    assert result["status"] == "ok"
    assert len(client.sent) == 1
    run = db.scalar(
        select(AttendanceAnomalyNoticeRun).where(
            AttendanceAnomalyNoticeRun.work_date == D
        )
    )
    assert run is not None and run.status == "done"


def test_lock_occupied_skips(db, monkeypatch):
    monkeypatch.setattr(job_lock_service, "acquire_job_lock", lambda *a, **k: False)
    client = FakeNoticeClient()

    result = scheduler._run_once_with_lock(now=NOW, db=db, client=client)

    assert result["status"] == "skipped_locked"
    assert client.sent == []


def test_run_once_without_feishu_returns_error(db, monkeypatch):
    monkeypatch.setattr(settings, "feishu_app_id", "")
    monkeypatch.setattr(settings, "feishu_app_secret", "")

    result = scheduler.run_once(now=NOW, db=db, client=None)

    assert result["status"] == "error"
    assert result["error"] == "feishu_not_configured"


def test_status_fields(monkeypatch):
    monkeypatch.setattr(settings, "attendance_anomaly_notice_hour", 10)
    monkeypatch.setattr(settings, "attendance_anomaly_notice_minute", 0)
    monkeypatch.setattr(settings, "attendance_anomaly_notice_catchup_days", 2)
    monkeypatch.setattr(settings, "attendance_anomaly_notice_max_attempts", 3)

    status = scheduler.get_scheduler_status()

    assert status["hour"] == 10
    assert status["minute"] == 0
    assert status["catchupDays"] == 2
    assert status["maxAttempts"] == 3
    assert "enabled" in status
    assert "running" in status


def test_start_disabled_does_not_create_thread(monkeypatch):
    monkeypatch.setattr(settings, "attendance_anomaly_notice_enabled", False)

    scheduler.start()

    assert scheduler._thread is None
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest backend/app/tests/test_attendance_anomaly_notice_scheduler.py -q`
Expected: FAIL，`ModuleNotFoundError: backend.app.services.attendance_anomaly_notice_scheduler`。

- [ ] **Step 3: 实现调度线程**

创建 `backend/app/services/attendance_anomaly_notice_scheduler.py`：

```python
"""考勤异常次日提醒调度器（2026-12-11）。

- 60 秒 tick，业务本地 UTC+8；
- 每天 10:00 后处理「上次已完成日 + 1 .. 昨天」；
- 批次表即状态，进程重启/当天错过都能补跑；
- 分布式锁保证多实例只有一个在发；
- 发送失败最多重试 3 次，最终失败留日志。
"""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from ..core.config import settings
from ..core.db import get_sessionmaker
from ..core.observability import log_exception, observed_job
from ..domain.attendance_notice_models import AttendanceAnomalyNoticeRun
from .attendance_anomaly_notice import (
    RUN_DONE,
    RUN_SKIPPED,
    process_date,
)
from .feishu_client import FeishuClient
from .weekly_report_reminder import local_now

logger = logging.getLogger(__name__)

JOB_NAME = "attendance_anomaly_notice"
_TICK_SECONDS = 60
_LOCK_TTL_SECONDS = 1800
_STOP_JOIN_TIMEOUT_SECONDS = 5.0

_stop_event = threading.Event()
_thread: threading.Thread | None = None

_state: dict[str, Any] = {
    "started": False,
    "last_run_at": None,
    "last_finished_at": None,
    "last_result": None,
    "last_error": "",
    "last_work_date": None,
    "last_summary": {},
    "run_count": 0,
    "skip_count": 0,
    "consecutive_failures": 0,
}


def get_scheduler_status() -> dict[str, Any]:
    return {
        "enabled": bool(settings.attendance_anomaly_notice_enabled),
        "running": bool(_thread and _thread.is_alive()),
        "hour": int(settings.attendance_anomaly_notice_hour),
        "minute": int(settings.attendance_anomaly_notice_minute),
        "catchupDays": int(settings.attendance_anomaly_notice_catchup_days),
        "maxAttempts": int(settings.attendance_anomaly_notice_max_attempts),
        "started": bool(_state.get("started")),
        "lastRunAt": _state["last_run_at"].isoformat() if _state.get("last_run_at") else None,
        "lastFinishedAt": (
            _state["last_finished_at"].isoformat()
            if _state.get("last_finished_at")
            else None
        ),
        "lastResult": _state.get("last_result"),
        "lastError": _state.get("last_error") or "",
        "lastWorkDate": _state.get("last_work_date"),
        "lastSummary": _state.get("last_summary") or {},
        "consecutiveFailures": int(_state.get("consecutive_failures") or 0),
        "runCount": int(_state.get("run_count") or 0),
        "skipCount": int(_state.get("skip_count") or 0),
    }


def _should_run(now: datetime) -> bool:
    target = int(settings.attendance_anomaly_notice_hour) * 60 + int(
        settings.attendance_anomaly_notice_minute
    )
    return now.hour * 60 + now.minute >= target


def _mark_skipped(db, work_date: date, now: datetime) -> None:
    run = db.scalar(
        select(AttendanceAnomalyNoticeRun).where(
            AttendanceAnomalyNoticeRun.work_date == work_date
        )
    )
    if run is None:
        db.add(
            AttendanceAnomalyNoticeRun(
                work_date=work_date,
                status=RUN_SKIPPED,
                error="超出补跑窗口",
                started_at=now,
                finished_at=now,
            )
        )
    else:
        run.status = RUN_SKIPPED
        run.error = "超出补跑窗口"
        run.finished_at = now
    db.commit()


def _target_dates(db, today: date, now: datetime) -> list[date]:
    yesterday = today - timedelta(days=1)
    last_terminal = db.scalar(
        select(func.max(AttendanceAnomalyNoticeRun.work_date)).where(
            AttendanceAnomalyNoticeRun.status.in_((RUN_DONE, RUN_SKIPPED))
        )
    )
    if last_terminal is None:
        return [yesterday]
    start = last_terminal + timedelta(days=1)
    if start > yesterday:
        return []
    dates = [start + timedelta(days=offset) for offset in range((yesterday - start).days + 1)]
    catchup = max(1, int(settings.attendance_anomaly_notice_catchup_days))
    if len(dates) > catchup:
        for old in dates[:-catchup]:
            _mark_skipped(db, old, now)
        dates = dates[-catchup:]
    return dates


def _build_client() -> FeishuClient | None:
    if not settings.feishu_app_id or not settings.feishu_app_secret:
        logger.info("考勤异常提醒已跳过：飞书应用凭证未配置")
        return None
    return FeishuClient(
        app_id=settings.feishu_app_id,
        app_secret=settings.feishu_app_secret,
        tenant_id=settings.feishu_tenant_id,
    )


@observed_job("attendance-anomaly-notice")
def run_once(
    today: date | None = None,
    *,
    now: datetime | None = None,
    db=None,
    client=None,
) -> dict[str, Any]:
    current = now or local_now()
    today = today or current.date()
    own_session = db is None
    session = db or get_sessionmaker()()
    own_client = client is None
    feishu = client
    try:
        dates = _target_dates(session, today, current)
        if not dates:
            return {"status": "skipped_no_dates", "dates": [], "results": []}
        if feishu is None:
            feishu = _build_client()
        if feishu is None:
            return {
                "status": "error",
                "error": "feishu_not_configured",
                "dates": [day.isoformat() for day in dates],
                "results": [],
            }

        results: list[dict[str, Any]] = []
        for work_date in dates:
            result = process_date(
                session,
                work_date,
                now=current,
                client=feishu,
            )
            results.append(result)
            if result["status"] == "running":
                break
        return {
            "status": "ok",
            "dates": [day.isoformat() for day in dates],
            "results": results,
        }
    finally:
        if own_client and feishu is not None:
            try:
                feishu.close()
            except Exception:  # pragma: no cover - 关闭失败不影响调度
                pass
        if own_session:
            session.close()


def _run_once_with_lock(
    today: date | None = None,
    *,
    now: datetime | None = None,
    db=None,
    client=None,
) -> dict[str, Any]:
    from .job_lock_service import (
        acquire_job_lock,
        current_holder_id,
        release_job_lock,
    )

    session = db or get_sessionmaker()()
    holder = current_holder_id()
    locked = False
    try:
        if not acquire_job_lock(
            session, JOB_NAME, holder, ttl_seconds=_LOCK_TTL_SECONDS
        ):
            _state["skip_count"] = int(_state.get("skip_count") or 0) + 1
            return {"status": "skipped_locked", "dates": [], "results": []}
        locked = True
        return run_once(today, now=now, db=session, client=client)
    finally:
        if locked:
            try:
                release_job_lock(session, JOB_NAME, holder)
            except Exception as exc:  # pragma: no cover
                log_exception(logger, "释放考勤异常提醒分布式锁失败", exc=exc)
        if db is None:
            session.close()


def _loop() -> None:
    while not _stop_event.wait(_TICK_SECONDS):
        now = local_now()
        if not _should_run(now):
            continue
        _state["last_run_at"] = now
        try:
            result = _run_once_with_lock(now=now)
            if result.get("status") == "skipped_locked":
                continue
            if result.get("status") == "error":
                _state.update(
                    last_finished_at=local_now(),
                    last_result="error",
                    last_error=str(result.get("error") or ""),
                    consecutive_failures=int(_state.get("consecutive_failures") or 0) + 1,
                )
                logger.error("考勤异常提醒轮次失败: %s", result.get("error"))
                continue

            results = result.get("results") or []
            last = results[-1] if results else {}
            _state.update(
                last_finished_at=local_now(),
                last_result="sent" if last.get("sent") else "skipped",
                last_error="",
                last_work_date=last.get("workDate"),
                last_summary={
                    "candidates": last.get("candidates", 0),
                    "sent": last.get("sent", 0),
                    "failed": last.get("failed", 0),
                    "skipped": last.get("skipped", 0),
                },
                run_count=int(_state.get("run_count") or 0) + 1,
                consecutive_failures=0,
            )
            logger.info(
                "考勤异常提醒轮次完成 dates=%s last=%s",
                result.get("dates"),
                last,
            )
        except Exception as exc:  # noqa: BLE001 - 调度线程不能死
            log_exception(logger, "考勤异常提醒轮次异常", exc=exc)
            _state.update(
                last_finished_at=local_now(),
                last_result="error",
                last_error=safe_error_text(exc),
                consecutive_failures=int(_state.get("consecutive_failures") or 0) + 1,
            )


def safe_error_text(exc: BaseException) -> str:
    from ..core.observability import safe_exception_text

    return safe_exception_text(exc)[:500]


def start() -> None:
    global _thread
    if not settings.attendance_anomaly_notice_enabled:
        logger.info("考勤异常提醒调度器已关闭（ATTENDANCE_ANOMALY_NOTICE_ENABLED=false）")
        return
    if _thread and _thread.is_alive():
        return
    _stop_event.clear()
    _state["started"] = True
    _thread = threading.Thread(
        target=_loop, name="attendance-anomaly-notice", daemon=True
    )
    _thread.start()
    logger.info(
        "考勤异常提醒调度器已启动（每天 %02d:%02d）",
        int(settings.attendance_anomaly_notice_hour),
        int(settings.attendance_anomaly_notice_minute),
    )


def stop() -> None:
    _stop_event.set()
    _state["started"] = False
    thread = _thread
    if thread is None or not thread.is_alive():
        return
    thread.join(timeout=_STOP_JOIN_TIMEOUT_SECONDS)
    if thread.is_alive():
        logger.warning(
            "考勤异常提醒线程未在 %.1f 秒内退出，将由 daemon 机制回收",
            _STOP_JOIN_TIMEOUT_SECONDS,
        )


__all__ = [
    "JOB_NAME",
    "get_scheduler_status",
    "run_once",
    "start",
    "stop",
]
```

- [ ] **Step 4: 接线启动与停止**

在 `backend/app/main.py` 的 `_start_schedulers()` 中，员工周报提醒之后追加：

```python
    try:
        # ★ 考勤异常次日提醒（2026-12-11）
        # ⚠️ 默认关闭（``attendance_anomaly_notice_enabled``）。
        from .services.attendance_anomaly_notice_scheduler import (
            start as start_attendance_anomaly_notice,
        )
        start_attendance_anomaly_notice()
    except Exception:
        logging.getLogger(__name__).exception("启动考勤异常提醒失败")
```

在 `_shutdown()` 中同样追加：

```python
    try:
        # ★ 考勤异常次日提醒（2026-12-11）
        from .services.attendance_anomaly_notice_scheduler import (
            stop as stop_attendance_anomaly_notice,
        )
        stop_attendance_anomaly_notice()
    except Exception:
        logging.getLogger(__name__).exception("停止考勤异常提醒失败")
```

- [ ] **Step 5: 运行测试确认通过**

Run: `python -m pytest backend/app/tests/test_attendance_anomaly_notice_scheduler.py -q`
Expected: PASS（8 passed）。

---

### Task 5: API（状态 + 推送日志）

**Files:**
- Modify: `backend/app/routes/v1/attendance.py`（在 `/scheduler` 之后追加）
- Test: `backend/app/tests/test_attendance_anomaly_notice_api.py`

**Interfaces:**
- Consumes: Task 4 的 `get_scheduler_status()`；`AttendanceAnomalyNoticeLog`；`_require_sync_permission`；`_parse_date`。
- Produces:
  - `GET /v1/attendance/anomaly-notice/status`
  - `GET /v1/attendance/anomaly-notice/logs?workDate=&status=&page=&pageSize=`
  - 响应字段：`workDate`、`employeeId`、`employeeName`、`departmentName`、`status`、`attempts`、`sentAt`、`lastError`、`anomalyDetail`

- [ ] **Step 1: 写失败测试**

创建 `backend/app/tests/test_attendance_anomaly_notice_api.py`：

```python
"""考勤异常提醒 API（2026-12-11）。"""
from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.core.db import get_db
from backend.app.domain.attendance_notice_models import AttendanceAnomalyNoticeLog
from backend.app.domain.models import (
    Base,
    Department,
    Employee,
    EmployeeDepartment,
    HrDepartmentConfig,
    SystemAdmin,
)
from backend.app.main import app


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def org(db):
    db.add_all(
        [
            Department(id="D_HR", name="人力资源部", active=True),
            Department(id="D_BIZ", name="业务部", active=True),
        ]
    )
    db.flush()
    db.add_all(
        [
            Employee(
                id="E_HR",
                name="HR负责人",
                department_id="D_HR",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_ADMIN",
                name="系统管理员",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_EMP",
                name="普通员工",
                department_id="D_BIZ",
                employment_status="active",
                account_status="enabled",
            ),
        ]
    )
    db.flush()
    db.add(EmployeeDepartment(employee_id="E_HR", department_id="D_HR", is_primary=True))
    db.add(EmployeeDepartment(employee_id="E_EMP", department_id="D_BIZ", is_primary=True))
    db.add(HrDepartmentConfig(department_id="D_HR", active=True))
    db.add(SystemAdmin(employee_id="E_ADMIN", active=True))
    db.commit()


@pytest.fixture()
def client(db, org):
    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def auth(employee_id: str) -> dict[str, str]:
    from backend.app.routes.auth import _generate_token

    token, _refresh = _generate_token(employee_id, employee_id, 1)
    return {"Authorization": f"Bearer {token}"}


def test_hr_can_read_status(client):
    resp = client.get("/v1/attendance/anomaly-notice/status", headers=auth("E_HR"))

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["hour"] == 10
    assert data["enabled"] is False
    assert "lastSummary" in data


def test_employee_cannot_read_status(client):
    resp = client.get("/v1/attendance/anomaly-notice/status", headers=auth("E_EMP"))

    assert resp.status_code == 403


def test_hr_can_filter_logs_and_sees_department(client, db):
    db.add(
        AttendanceAnomalyNoticeLog(
            work_date=date(2026, 12, 10),
            employee_id="E_EMP",
            status="sent",
            attempts=1,
            anomaly_detail=[
                {
                    "shiftSeq": 0,
                    "taskShiftType": 0,
                    "shift": "09:00-18:00",
                    "types": ["late"],
                }
            ],
        )
    )
    db.commit()

    resp = client.get(
        "/v1/attendance/anomaly-notice/logs",
        params={"workDate": "2026-12-10", "status": "sent"},
        headers=auth("E_HR"),
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] == 1
    item = data["items"][0]
    assert item["employeeName"] == "普通员工"
    assert item["departmentName"] == "业务部"
    assert item["anomalyDetail"][0]["types"] == ["late"]
    assert "feishu_open_id" not in item


def test_employee_cannot_read_logs(client):
    resp = client.get("/v1/attendance/anomaly-notice/logs", headers=auth("E_EMP"))

    assert resp.status_code == 403


def test_invalid_status_is_400(client):
    resp = client.get(
        "/v1/attendance/anomaly-notice/logs",
        params={"status": "unknown"},
        headers=auth("E_HR"),
    )

    assert resp.status_code == 400


def test_logs_pagination(client, db):
    for day in (8, 9, 10):
        db.add(
            AttendanceAnomalyNoticeLog(
                work_date=date(2026, 12, day),
                employee_id="E_EMP",
                status="sent",
                attempts=1,
                anomaly_detail=[],
            )
        )
    db.commit()

    resp = client.get(
        "/v1/attendance/anomaly-notice/logs",
        params={"page": 1, "pageSize": 2},
        headers=auth("E_HR"),
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] == 3
    assert len(data["items"]) == 2
    assert data["page"] == 1
    assert data["pageSize"] == 2
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest backend/app/tests/test_attendance_anomaly_notice_api.py -q`
Expected: FAIL，404（路由不存在）。

- [ ] **Step 3: 实现路由**

在 `backend/app/routes/v1/attendance.py` 的 `/scheduler` 之后追加：

```python
_NOTICE_LOG_STATUSES = {
    "pending",
    "sending",
    "sent",
    "failed",
    "skipped_no_open_id",
    "skipped_corrected",
}


@router.get("/anomaly-notice/status")
def get_attendance_anomaly_notice_status(
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """考勤异常次日提醒调度器状态（HR / 管理员）。"""
    _require_sync_permission(db, current_user)
    from ...services.attendance_anomaly_notice_scheduler import get_scheduler_status

    return {"code": 0, "data": get_scheduler_status()}


@router.get("/anomaly-notice/logs")
def list_attendance_anomaly_notice_logs(
    work_date: str | None = Query(default=None, alias="workDate"),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100, alias="pageSize"),
    current_user: Employee = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """考勤异常提醒逐人日志（HR / 管理员）。"""
    _require_sync_permission(db, current_user)
    from ...domain.attendance_notice_models import AttendanceAnomalyNoticeLog

    filters = []
    if work_date:
        filters.append(
            AttendanceAnomalyNoticeLog.work_date
            == _parse_date(work_date, "workDate")
        )
    if status:
        if status not in _NOTICE_LOG_STATUSES:
            raise HTTPException(status_code=400, detail=f"未知状态：{status}")
        filters.append(AttendanceAnomalyNoticeLog.status == status)

    total = (
        db.scalar(
            select(func.count())
            .select_from(AttendanceAnomalyNoticeLog)
            .where(*filters)
        )
        or 0
    )
    rows = db.execute(
        select(AttendanceAnomalyNoticeLog, Employee)
        .join(Employee, Employee.id == AttendanceAnomalyNoticeLog.employee_id)
        .where(*filters)
        .order_by(
            AttendanceAnomalyNoticeLog.work_date.desc(),
            AttendanceAnomalyNoticeLog.id.desc(),
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    dept_ids = {employee.department_id for _, employee in rows if employee.department_id}
    dept_names: dict[str, str] = {}
    if dept_ids:
        dept_names = {
            dept_id: name
            for dept_id, name in db.execute(
                select(Department.id, Department.name).where(
                    Department.id.in_(dept_ids)
                )
            ).all()
        }

    items = [
        {
            "id": log.id,
            "workDate": log.work_date.isoformat(),
            "employeeId": log.employee_id,
            "employeeName": employee.name,
            "departmentName": dept_names.get(employee.department_id or "", ""),
            "status": log.status,
            "attempts": log.attempts,
            "sentAt": log.sent_at.isoformat() if log.sent_at else None,
            "lastError": log.last_error,
            "anomalyDetail": list(log.anomaly_detail or []),
        }
        for log, employee in rows
    ]

    return {
        "code": 0,
        "data": {
            "items": items,
            "total": total,
            "page": page,
            "pageSize": page_size,
        },
    }
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest backend/app/tests/test_attendance_anomaly_notice_api.py -q`
Expected: PASS（6 passed）。

- [ ] **Step 5: 跑现有考勤 API 回归**

Run: `python -m pytest backend/app/tests/test_attendance_api.py backend/app/tests/test_attendance_visible_records.py -q`
Expected: PASS。

---

### Task 6: 前端 API 与「异常提醒」区块

**Files:**
- Modify: `frontend/src/api/attendance.ts`（文件末尾追加）
- Modify: `frontend/src/views/system/AttendanceSyncManagement.vue`
- Modify: `frontend/tests/attendance-sync-ui.test.ts`
- Test: `cd frontend && npm run test:ci && npm run test:component && npm run build`

**Interfaces:**
- Consumes: Task 5 的两个接口；现有 `ATTENDANCE_ANOMALY_LABELS`。
- Produces:
  - `fetchAttendanceNoticeStatus()`
  - `fetchAttendanceNoticeLogs({ workDate?, status?, page?, pageSize? })`
  - `AttendanceNoticeStatus` / `AttendanceNoticeLogItem` / `AttendanceNoticeLogs` 类型

- [ ] **Step 1: 写失败测试**

在 `frontend/tests/attendance-sync-ui.test.ts` 末尾追加：

```ts
test('考勤异常提醒区块调用状态与日志两个后端接口', () => {
  assert.match(api, /'\/attendance\/anomaly-notice\/status'/)
  assert.match(api, /'\/attendance\/anomaly-notice\/logs'/)
  assert.match(view, /fetchAttendanceNoticeStatus/)
  assert.match(view, /fetchAttendanceNoticeLogs/)
  assert.match(view, /异常提醒/)
  assert.match(view, /skipped_corrected/)
})
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd frontend && npm run test:ci`
Expected: FAIL，新增断言匹配不到。

- [ ] **Step 3: 加 API 封装**

在 `frontend/src/api/attendance.ts` 末尾追加：

```ts
// ---------------------------------------------------------------------------
// 考勤异常次日提醒（2026-12-11）
// ---------------------------------------------------------------------------

export type AttendanceNoticeStatusValue =
  | 'pending'
  | 'sending'
  | 'sent'
  | 'failed'
  | 'skipped_no_open_id'
  | 'skipped_corrected'

export interface AttendanceNoticeStatus {
  enabled: boolean
  running: boolean
  hour: number
  minute: number
  catchupDays: number
  maxAttempts: number
  started: boolean
  lastRunAt: string | null
  lastFinishedAt: string | null
  lastResult: string | null
  lastError: string
  lastWorkDate: string | null
  lastSummary: {
    candidates?: number
    sent?: number
    failed?: number
    skipped?: number
  }
  consecutiveFailures: number
  runCount: number
  skipCount: number
}

export interface AttendanceNoticeAnomalyEntry {
  shiftSeq: number
  taskShiftType: number
  shift: string | null
  types: string[]
}

export interface AttendanceNoticeLogItem {
  id: number
  workDate: string
  employeeId: string
  employeeName: string
  departmentName: string
  status: AttendanceNoticeStatusValue
  attempts: number
  sentAt: string | null
  lastError: string | null
  anomalyDetail: AttendanceNoticeAnomalyEntry[]
}

export interface AttendanceNoticeLogs {
  items: AttendanceNoticeLogItem[]
  total: number
  page: number
  pageSize: number
}

export async function fetchAttendanceNoticeStatus() {
  return http.get<AttendanceNoticeStatus, AttendanceNoticeStatus>(
    '/attendance/anomaly-notice/status',
  )
}

export async function fetchAttendanceNoticeLogs(
  params: {
    workDate?: string
    status?: string
    page?: number
    pageSize?: number
  } = {},
) {
  return http.get<AttendanceNoticeLogs, AttendanceNoticeLogs>(
    '/attendance/anomaly-notice/logs',
    {
      params: {
        workDate: params.workDate || undefined,
        status: params.status || undefined,
        page: params.page ?? 1,
        pageSize: params.pageSize ?? 20,
      },
    },
  )
}
```

- [ ] **Step 4: 加页面区块**

在 `frontend/src/views/system/AttendanceSyncManagement.vue` 的「自动同步说明」`section-card` 之后追加：

```html
    <div class="section-card mt16">
      <div class="section-header">
        <div>
          <h2>异常提醒</h2>
          <p>
            每天 10:00 给前一天有迟到、早退、缺卡的员工发飞书私聊；同一员工同一天只发一次，已补卡的不发。
          </p>
        </div>
        <el-button :icon="Refresh" :loading="noticeLoading" @click="loadNotice">刷新</el-button>
      </div>

      <el-alert
        v-if="noticeError"
        type="error"
        show-icon
        :closable="false"
        title="异常提醒数据读取失败"
        :description="noticeError"
        class="mt16"
      />

      <div class="metric-grid mt16">
        <div class="metric" :class="noticeStatus?.enabled ? 'success' : 'warning'">
          <span>提醒开关</span>
          <strong>{{ noticeStatus?.enabled ? '已启用' : '未启用' }}</strong>
          <small>配置改动需重启后端</small>
        </div>
        <div class="metric" :class="noticeStatus?.running ? 'success' : 'warning'">
          <span>调度线程</span>
          <strong>{{ noticeStatus?.running ? '运行中' : '未运行' }}</strong>
          <small>每天 {{ noticeScheduleText }}</small>
        </div>
        <div class="metric">
          <span>上次执行</span>
          <strong>{{ formatDateTime(noticeStatus?.lastFinishedAt) }}</strong>
          <small>结果：{{ noticeLastResultText }}</small>
        </div>
        <div class="metric" :class="(noticeStatus?.consecutiveFailures ?? 0) > 0 ? 'danger' : ''">
          <span>连续失败</span>
          <strong>{{ noticeStatus?.consecutiveFailures ?? 0 }}</strong>
          <small>
            上次异常日 {{ noticeStatus?.lastWorkDate ?? '—' }} · 发送
            {{ noticeStatus?.lastSummary?.sent ?? 0 }} 人
          </small>
        </div>
      </div>

      <div class="toolbar notice-toolbar mt16">
        <el-date-picker
          v-model="noticeDate"
          type="date"
          value-format="YYYY-MM-DD"
          placeholder="异常日期"
          clearable
          style="max-width: 180px"
        />
        <el-select
          v-model="noticeStatusFilter"
          placeholder="全部状态"
          clearable
          style="max-width: 200px"
        >
          <el-option
            v-for="item in noticeStatusOptions"
            :key="item.value"
            :label="item.label"
            :value="item.value"
          />
        </el-select>
        <el-button type="primary" @click="searchNotice">查询</el-button>
      </div>

      <el-table :data="noticeLogs" v-loading="noticeLoading" class="mt16" empty-text="暂无推送记录">
        <el-table-column prop="workDate" label="异常日期" width="120" />
        <el-table-column prop="employeeName" label="员工" width="120" />
        <el-table-column prop="departmentName" label="部门" width="140" />
        <el-table-column label="异常" min-width="220">
          <template #default="{ row }">{{ formatAnomalyDetail(row.anomalyDetail) }}</template>
        </el-table-column>
        <el-table-column label="状态" width="150">
          <template #default="{ row }">
            <el-tag :type="noticeStatusTag(row.status)">{{ noticeStatusLabel(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="attempts" label="尝试" width="70" />
        <el-table-column label="发送时间" width="170">
          <template #default="{ row }">{{ formatDateTime(row.sentAt) }}</template>
        </el-table-column>
        <el-table-column prop="lastError" label="失败原因" min-width="180" show-overflow-tooltip />
      </el-table>

      <el-pagination
        v-model:current-page="noticePage"
        v-model:page-size="noticePageSize"
        :total="noticeTotal"
        :page-sizes="[20, 50, 100]"
        layout="total, sizes, prev, pager, next"
        class="mt16"
        @current-change="loadNotice"
        @size-change="searchNotice"
      />
    </div>
```

在 `<script setup lang="ts">` 的 import 中追加：

```ts
import {
  fetchAttendanceNoticeLogs,
  fetchAttendanceNoticeStatus,
  type AttendanceNoticeLogItem,
  type AttendanceNoticeStatus,
} from '@/api/attendance'
```

在 `const anomalyTypes = ...` 之后追加：

```ts
const noticeStatus = ref<AttendanceNoticeStatus | null>(null)
const noticeLogs = ref<AttendanceNoticeLogItem[]>([])
const noticeTotal = ref(0)
const noticePage = ref(1)
const noticePageSize = ref(20)
const noticeDate = ref('')
const noticeStatusFilter = ref('')
const noticeLoading = ref(false)
const noticeError = ref('')

const noticeStatusOptions = [
  { value: 'sent', label: '已发送' },
  { value: 'failed', label: '失败' },
  { value: 'skipped_no_open_id', label: '跳过（未绑定飞书）' },
  { value: 'skipped_corrected', label: '跳过（已补卡）' },
]

const NOTICE_STATUS_LABELS: Record<string, string> = {
  pending: '待发送',
  sending: '发送中',
  sent: '已发送',
  failed: '失败',
  skipped_no_open_id: '跳过（未绑定飞书）',
  skipped_corrected: '跳过（已补卡）',
}

const noticeScheduleText = computed(() => {
  const hour = String(noticeStatus.value?.hour ?? 10).padStart(2, '0')
  const minute = String(noticeStatus.value?.minute ?? 0).padStart(2, '0')
  return `${hour}:${minute}`
})

const noticeLastResultText = computed(() => {
  const value = noticeStatus.value?.lastResult
  if (!value) return '暂无'
  const labels: Record<string, string> = {
    sent: '已发送',
    skipped: '当天无异常',
    error: '失败',
    skipped_locked: '跳过（其他实例执行中）',
  }
  return labels[value] ?? value
})
```

在 `<script setup>` 的函数区追加：

```ts
async function loadNotice() {
  noticeLoading.value = true
  noticeError.value = ''
  try {
    const [statusData, logsData] = await Promise.all([
      fetchAttendanceNoticeStatus(),
      fetchAttendanceNoticeLogs({
        workDate: noticeDate.value || undefined,
        status: noticeStatusFilter.value || undefined,
        page: noticePage.value,
        pageSize: noticePageSize.value,
      }),
    ])
    noticeStatus.value = statusData
    noticeLogs.value = logsData.items
    noticeTotal.value = logsData.total
  } catch (err) {
    noticeError.value = err instanceof Error ? err.message : '异常提醒数据读取失败'
  } finally {
    noticeLoading.value = false
  }
}

function searchNotice() {
  noticePage.value = 1
  void loadNotice()
}

function noticeStatusLabel(status: string) {
  return NOTICE_STATUS_LABELS[status] ?? status
}

function noticeStatusTag(status: string): 'success' | 'warning' | 'danger' | 'info' {
  if (status === 'sent') return 'success'
  if (status === 'failed') return 'danger'
  if (status === 'pending' || status === 'sending') return 'warning'
  return 'info'
}

function formatAnomalyDetail(detail: AttendanceNoticeLogItem['anomalyDetail']) {
  if (!detail?.length) return '—'
  return detail
    .map((entry) => {
      const label = entry.taskShiftType === 1 ? '加班班段' : `班段 ${entry.shiftSeq + 1}`
      const shift = entry.shift ? `（${entry.shift}）` : ''
      const types = entry.types
        .map((type) => ATTENDANCE_ANOMALY_LABELS[type as keyof typeof ATTENDANCE_ANOMALY_LABELS] ?? type)
        .join('、')
      return `${label}${shift}：${types}`
    })
    .join('；')
}
```

把 `onMounted(loadStatus)` 改成：

```ts
onMounted(() => {
  loadStatus()
  loadNotice()
})
```

在 `<style scoped>` 追加：

```css
.notice-toolbar {
  align-items: center;
  flex-wrap: wrap;
}
```

- [ ] **Step 5: 运行前端测试与构建**

Run: `cd frontend && npm run test:ci`
Expected: PASS，包含新增断言。
Run: `cd frontend && npm run test:component`
Expected: PASS。
Run: `cd frontend && npm run build`
Expected: PASS，无 TypeScript 错误。

---

### Task 7: 全量回归与交付检查

**Files:**
- Modify: `framework/docs/28-考勤每日同步-20261204.md`（末尾加一句「异常提醒见 docs/33」）
- No production code.

**Interfaces:**
- Consumes: Task 1–6 的全部产物。
- Produces: 可交付的测试结果、迁移校验、观测证据清单。

- [ ] **Step 1: 跑新增后端测试**

Run:
```bash
python -m pytest \
  backend/app/tests/test_attendance_anomaly_notice_models.py \
  backend/app/tests/test_attendance_anomaly_notice_candidates.py \
  backend/app/tests/test_attendance_anomaly_notice_sending.py \
  backend/app/tests/test_attendance_anomaly_notice_scheduler.py \
  backend/app/tests/test_attendance_anomaly_notice_api.py \
  -q
```
Expected: PASS。

- [ ] **Step 2: 跑全量后端回归**

Run: `python -m pytest backend/app/tests -q`
Expected: PASS（与改动前相比，无新增失败）。

- [ ] **Step 3: 跑 lint**

Run: `python -m ruff check backend/app`
Expected: `All checks passed!`

- [ ] **Step 4: 跑迁移/ORM 一致性测试**

Run: `python -m pytest backend/app/tests/test_migration_orm_schema_parity.py backend/app/tests/test_schema_drift_guard.py -q`
Expected: PASS。

- [ ] **Step 5: 确认红线未被突破**

Run: `grep -R "MetricValue" backend/app/services/attendance_anomaly_notice.py backend/app/services/attendance_anomaly_notice_scheduler.py`
Expected: 无输出（这两个文件不写算分集）。

Run: `grep -R "feishu_open_id" backend/app/services/attendance_anomaly_notice.py backend/app/routes/v1/attendance.py`
Expected: 只出现在发送取值处；任何 `logger.*` / API 响应里都没有。

- [ ] **Step 6: 前端全量**

Run: `cd frontend && npm run test:all`
Expected: PASS。
Run: `cd frontend && npm run build`
Expected: PASS。

- [ ] **Step 7: 联调观测证据（需真实飞书凭证）**

在联调环境设置：

```bash
ATTENDANCE_ANOMALY_NOTICE_ENABLED=true
ATTENDANCE_ANOMALY_NOTICE_HOUR=10
ATTENDANCE_ANOMALY_NOTICE_MINUTE=0
ATTENDANCE_ANOMALY_NOTICE_WEB_BASE_URL=https://<前端域名>
```

等 10:00 或手动执行：

```bash
cd backend
python -c "from backend.app.services.attendance_anomaly_notice_scheduler import run_once; print(run_once())"
```

交付时必须贴出：

1. 一条 `job_run` 日志，含 `job=attendance-anomaly-notice`、`run_id`、`duration_ms`、`status`。
2. 一条 `outbound` 日志，含飞书发送 `status`、`duration_ms`、`attempt`。
3. 一条失败重试日志，含 `employee_id`、`work_date`、`attempt`（不含 open_id）。
4. `attendance_anomaly_notice_log` 的真实查询结果：至少包含 `sent`、`skipped_no_open_id`、`skipped_corrected` 各一条。

- [ ] **Step 8: 文档互链**

在 `framework/docs/28-考勤每日同步-20261204.md` 末尾加：

```markdown
> 考勤异常的次日飞书提醒见 `docs/33-考勤异常次日提醒-20261211.md`。
```

- [ ] **Step 9: 汇报并等待提交授权**

汇报：

- 新增/修改文件清单；
- 测试命令与结果；
- 未覆盖项（真实飞书联调、生产迁移）；
- 询问用户是否提交 git（**未获授权前不执行 `git commit`**）。

---

## Self-Review

**Spec coverage:**
- 判定范围 → Task 2 `collect_candidates` + `test_only_late_early_leave_missing_punch`。
- 推送时机 → Task 4 `_should_run` + `test_should_run_after_configured_time`。
- 推送对象 → Task 3 `_send_one` 使用 `feishu_open_id`。
- 飞书渠道 → Task 2 卡片 + Task 3 `send_card_message`。
- 只推一次 / 补卡不补发 → Task 1 唯一键 + Task 3 补卡/去重测试。
- 跨天稳定 → Task 4 目标日期与补跑测试。
- 推送日志 → Task 1 日志表 + Task 5 API + Task 6 页面。
- 主管不自动收到 → 发送对象只有员工本人，无主管分支。
- 开关/时间可配 → Task 1 配置 + Task 4 `start`/`_should_run`。

**类型一致性：**
- `process_date` 的返回键与 Task 4/5/6 使用的 `workDate` / `status` / `syncStatus` / `candidates` / `sent` / `failed` / `skipped` 一致。
- `build_attendance_anomaly_notice_card` 的 `entries` 字段与 `NoticeCandidate.card_entries()`、`anomaly_detail`、前端 `AttendanceNoticeAnomalyEntry` 一致。
- 状态字符串在模型、服务、API、前端四处完全一致。

**Review Focus 覆盖：**
- 补卡两个时点 → Task 3 两个测试。
- 跨天/宕机 → Task 4 两个目标日期测试。
- 多实例 → Task 4 锁测试。
- 发送中崩溃 → Task 3 stale sending 测试。
- 无 open_id / 无凭证 → Task 3 跳过测试 + Task 4 无凭证测试。
