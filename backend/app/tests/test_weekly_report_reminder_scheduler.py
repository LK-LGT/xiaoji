"""员工周报提醒调度器测试（2026-12-10）。

覆盖
----
1. ``due_reminder`` 到点触发、10 分钟窗口、窗口外不触发；
2. 星期口径 **ISO 1=周一 … 7=周日**（``isoweekday``，不是 ``weekday``）；
3. 补提醒（second）指向**上一周**；
4. 只催「有资格 + 未提交 + 有飞书 open_id」的员工，以及未交的部门主管；
5. 同一 ``(kind, week_key, employee_id)`` 只发一次（重复 tick 去重）；
6. 发送失败记 ``failed`` 但**不重试**，且不阻塞后面的人；
7. HR 汇总卡受 ``hr_digest_enabled`` 开关控制；
8. 提醒卡 / 汇总卡的结构（网页链接按钮 + 飞书 action 按钮）。

约定：测试用假 client，不 sleep、不起线程、不发真实飞书请求。
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.domain.models import (
    Base,
    Department,
    Employee,
    HrDepartmentConfig,
)
from backend.app.domain.weekly_report_models import (
    REPORT_TYPE_DEPARTMENT,
    REPORT_TYPE_EMPLOYEE,
    WeeklyReport,
    WeeklyReportReminderLog,
)
from backend.app.services import weekly_report_reminder as reminder
from backend.app.services.feishu_card import (
    ACTION_WEEKLY_REPORT_REMINDER_START,
    build_weekly_report_digest_card,
    build_weekly_report_reminder_card,
)
from backend.app.services.weekly_report_config import publish_dept_config, week_key_for

WEEK = "2026-W50"


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def org(db):
    db.add_all(
        [
            Department(id="D_KEFU", name="客服部", active=True),
            Department(id="D_ZHIBO", name="直播部", active=True),
            Department(id="D_HR", name="人事行政部", active=True),
        ]
    )
    db.add_all(
        [
            Employee(
                id="E_LEADER",
                name="客服主管",
                department_id="D_KEFU",
                feishu_open_id="ou_leader",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_STAFF_A",
                name="客服专员A",
                department_id="D_KEFU",
                feishu_open_id="ou_staff_a",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_STAFF_B",
                name="客服专员B",
                department_id="D_KEFU",
                feishu_open_id="ou_staff_b",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_NO_OPENID",
                name="没飞书号",
                department_id="D_KEFU",
                feishu_open_id=None,
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_INACTIVE",
                name="停用账号",
                department_id="D_KEFU",
                feishu_open_id="ou_inactive",
                employment_status="active",
                account_status="disabled",
            ),
            Employee(
                id="E_ZHIBO_LEADER",
                name="直播主管",
                department_id="D_ZHIBO",
                feishu_open_id="ou_zhibo_leader",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_HR",
                name="HR",
                department_id="D_HR",
                feishu_open_id="ou_hr",
                employment_status="active",
                account_status="enabled",
            ),
        ]
    )
    db.flush()
    db.get(Department, "D_KEFU").leader_id = "E_LEADER"
    db.get(Department, "D_ZHIBO").leader_id = "E_ZHIBO_LEADER"
    db.get(Department, "D_HR").leader_id = "E_HR"
    db.add(HrDepartmentConfig(department_id="D_HR", active=True))

    # 客服部员工模板 + 主管模板都发布；直播部保持未发布（不提醒）。
    for report_type in (REPORT_TYPE_EMPLOYEE, REPORT_TYPE_DEPARTMENT):
        publish_dept_config(
            db,
            db.get(Department, "D_KEFU"),
            publisher_id=None,
            report_type=report_type,
        )

    # 客服专员B 已提交员工周报 -> 不再催。
    db.add(
        WeeklyReport(
            id="R_STAFF_B",
            report_type=REPORT_TYPE_EMPLOYEE,
            department_id="D_KEFU",
            reporter_id="E_STAFF_B",
            week_key=WEEK,
            status="SUBMITTED",
        )
    )
    db.commit()


class FakeClient:
    def __init__(self, fail_open_ids: set[str] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail_open_ids = fail_open_ids or set()

    def send_card_message(self, receive_id: str, card: dict[str, Any], **kwargs: Any) -> None:
        self.calls.append((receive_id, card))
        if receive_id in self.fail_open_ids:
            raise RuntimeError(f"boom {receive_id}")


def _config(db, **overrides):
    config = reminder.get_or_create_config(db)
    for key, value in overrides.items():
        setattr(config, key, value)
    db.commit()
    return config


def _buttons(card: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("tag") == "button":
                found.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(card)
    return found


# ---------------------------------------------------------------------------
# due_reminder：窗口 / 星期口径 / 补提醒
# ---------------------------------------------------------------------------


def test_due_reminder_first_hits_inside_window_and_uses_iso_weekday(db):
    _config(db, enabled=True, first_weekday=5, first_time="17:00")

    assert reminder.due_reminder(
        reminder.get_or_create_config(db), datetime(2026, 12, 11, 17, 5)
    ) == ("first", WEEK)
    # 窗口左闭右开：[17:00, 17:10)
    assert reminder.due_reminder(
        reminder.get_or_create_config(db), datetime(2026, 12, 11, 16, 59)
    ) is None
    assert reminder.due_reminder(
        reminder.get_or_create_config(db), datetime(2026, 12, 11, 17, 10)
    ) is None


def test_due_reminder_weekday_is_iso_not_python_weekday(db):
    """周日必须用 7 表示；``datetime.weekday()`` 的 6 不能匹配。"""
    _config(db, enabled=True, first_weekday=7, first_time="10:00")
    sunday = date(2026, 12, 13)
    assert sunday.isoweekday() == 7
    assert sunday.weekday() == 6

    assert reminder.due_reminder(
        reminder.get_or_create_config(db), datetime(2026, 12, 13, 10, 0)
    ) == ("first", week_key_for(sunday))
    # 周一（isoweekday=1）不是配置的周日
    assert reminder.due_reminder(
        reminder.get_or_create_config(db), datetime(2026, 12, 14, 10, 0)
    ) is None


def test_due_reminder_uses_asia_shanghai_business_time(db):
    """配置时间是本地时间（UTC+8），UTC 时钟必须先换算。"""
    _config(db, enabled=True, first_weekday=5, first_time="17:00")

    # UTC 周五 09:00 == 本地周五 17:00 -> 触发
    assert reminder.due_reminder(
        reminder.get_or_create_config(db),
        datetime(2026, 12, 11, 9, 0, tzinfo=UTC),
    ) == ("first", WEEK)
    # UTC 周五 17:00 == 本地周六 01:00 -> 不触发
    assert reminder.due_reminder(
        reminder.get_or_create_config(db),
        datetime(2026, 12, 11, 17, 0, tzinfo=UTC),
    ) is None


def test_due_reminder_second_targets_previous_week_and_respects_switch(db):
    _config(
        db,
        enabled=True,
        second_enabled=True,
        second_weekday=1,
        second_time="10:00",
    )
    monday = datetime(2026, 12, 14, 10, 0)  # ISO 2026-W51 的周一
    previous = date(2026, 12, 7)  # 上一周周一
    assert reminder.due_reminder(
        reminder.get_or_create_config(db), monday
    ) == ("second", week_key_for(previous))

    _config(db, second_enabled=False)
    assert reminder.due_reminder(reminder.get_or_create_config(db), monday) is None

    _config(db, enabled=False)
    assert reminder.due_reminder(
        reminder.get_or_create_config(db), datetime(2026, 12, 11, 17, 5)
    ) is None


# ---------------------------------------------------------------------------
# collect_targets：只催该催的人
# ---------------------------------------------------------------------------


def test_collect_targets_only_unsubmitted_eligible_with_open_id(db, org):
    targets = reminder.collect_targets(db, WEEK)
    got = {(t.employee_id, t.target_type, t.department_id) for t in targets}

    assert got == {
        ("E_STAFF_A", "employee", "D_KEFU"),
        ("E_LEADER", "leader", "D_KEFU"),
    }
    # 已提交 / 无 open_id / 停用 / 模板未发布 / HR 都不在里面
    assert all(t.employee_id not in {"E_STAFF_B", "E_NO_OPENID", "E_INACTIVE"} for t in targets)
    assert all(t.employee_id != "E_ZHIBO_LEADER" for t in targets)
    assert all(t.employee_id != "E_HR" for t in targets)


# ---------------------------------------------------------------------------
# send_reminders：去重 / 失败不重试 / 不阻塞
# ---------------------------------------------------------------------------


def test_send_reminders_dedupes_same_kind_week_employee(db, org):
    client = FakeClient()
    first = reminder.send_reminders(db, client, kind="first", week_key=WEEK)
    assert first == {"sent": 2, "skipped": 0, "failed": 0}
    assert len(client.calls) == 2

    second = reminder.send_reminders(db, client, kind="first", week_key=WEEK)
    assert second == {"sent": 0, "skipped": 2, "failed": 0}
    assert len(client.calls) == 2

    logs = list(db.scalars(select(WeeklyReportReminderLog)).all())
    assert {(row.employee_id, row.status) for row in logs} == {
        ("E_STAFF_A", "sent"),
        ("E_LEADER", "sent"),
    }


def test_send_reminders_failure_logged_and_not_retried(db, org):
    client = FakeClient(fail_open_ids={"ou_staff_a"})
    first = reminder.send_reminders(db, client, kind="first", week_key=WEEK)
    assert first == {"sent": 1, "skipped": 0, "failed": 1}

    # 失败的那个人不会再试；同轮后面的主管照常收到。
    second = reminder.send_reminders(db, client, kind="first", week_key=WEEK)
    assert second == {"sent": 0, "skipped": 2, "failed": 0}
    assert len(client.calls) == 2
    assert [call[0] for call in client.calls].count("ou_staff_a") == 1

    failed = db.scalars(
        select(WeeklyReportReminderLog).where(
            WeeklyReportReminderLog.employee_id == "E_STAFF_A"
        )
    ).one()
    assert failed.status == "failed"
    assert "boom" in (failed.error or "")


# ---------------------------------------------------------------------------
# HR 汇总卡
# ---------------------------------------------------------------------------


def test_hr_digest_respects_switch_and_dedupes(db, org):
    client = FakeClient()
    _config(db, hr_digest_enabled=False)

    assert reminder.send_hr_digest(db, client, kind="first", week_key=WEEK) == {
        "sent": 0,
        "skipped": 0,
        "failed": 0,
    }
    assert client.calls == []

    _config(db, hr_digest_enabled=True)
    first = reminder.send_hr_digest(db, client, kind="first", week_key=WEEK)
    assert first == {"sent": 1, "skipped": 0, "failed": 0}
    assert client.calls[0][0] == "ou_hr"
    assert "客服部" in str(client.calls[0][1])

    second = reminder.send_hr_digest(db, client, kind="first", week_key=WEEK)
    assert second == {"sent": 0, "skipped": 1, "failed": 0}
    assert len(client.calls) == 1


def test_hr_who_is_leader_receives_leader_reminder_and_digest(db, org):
    """HR 同时是未交主管：主管提醒与 HR 汇总卡各占一行日志，互不吞掉。"""
    publish_dept_config(
        db,
        db.get(Department, "D_HR"),
        publisher_id=None,
        report_type=REPORT_TYPE_DEPARTMENT,
    )
    client = FakeClient()

    direct = reminder.send_reminders(db, client, kind="first", week_key=WEEK)
    assert direct["sent"] == 3  # 员工A + 客服主管 + HR 主管

    digest = reminder.send_hr_digest(db, client, kind="first", week_key=WEEK)
    assert digest == {"sent": 1, "skipped": 0, "failed": 0}

    hr_logs = {
        (row.reminder_kind, row.target_type)
        for row in db.scalars(
            select(WeeklyReportReminderLog).where(
                WeeklyReportReminderLog.employee_id == "E_HR"
            )
        ).all()
    }
    assert hr_logs == {("first", "leader"), ("hr_digest", "hr")}


# ---------------------------------------------------------------------------
# 卡片结构
# ---------------------------------------------------------------------------


def test_reminder_card_has_web_link_and_feishu_action_buttons():
    url = "https://perf.example.com/employee/weekly-reports?weekKey=2026-W50"
    card = build_weekly_report_reminder_card(week_key=WEEK, is_leader=False, url=url)
    buttons = _buttons(card)

    web = [b for b in buttons if b.get("url") == url]
    assert len(web) == 1
    assert web[0]["text"]["content"] == "去网页填写"

    in_feishu = [
        b
        for b in buttons
        if b.get("behaviors")
        and b["behaviors"][0]["value"].get("action") == ACTION_WEEKLY_REPORT_REMINDER_START
    ]
    assert len(in_feishu) == 1
    assert in_feishu[0]["text"]["content"] == "在飞书里填"
    assert in_feishu[0]["behaviors"][0]["value"].get("week_key") == WEEK


def test_digest_card_contains_department_stats_and_pending_names():
    card = build_weekly_report_digest_card(
        week_key=WEEK,
        departments=[
            {
                "departmentId": "D_KEFU",
                "departmentName": "客服部",
                "leaderSubmitted": False,
                "employeeSubmitted": 1,
                "employeeTotal": 3,
                "pendingNames": ["客服专员A", "没飞书号"],
            }
        ],
    )
    text = str(card)
    assert "客服部" in text
    assert "1/3" in text
    assert "未交" in text
    assert "客服专员A" in text


# ---------------------------------------------------------------------------
# run_weekly_reminder：假 client + 固定时钟（不起线程）
# ---------------------------------------------------------------------------


def test_run_weekly_reminder_outside_window_does_nothing(db, org, monkeypatch):
    from backend.app.services import weekly_report_reminder_scheduler as scheduler

    _config(db, enabled=True, first_weekday=5, first_time="17:00")
    client = FakeClient()
    monkeypatch.setattr(
        scheduler,
        "get_sessionmaker",
        lambda: sessionmaker(bind=db.get_bind(), expire_on_commit=False),
    )

    assert scheduler.run_weekly_reminder(
        now=datetime(2026, 12, 11, 16, 0), client=client
    ) is None
    assert client.calls == []


def test_run_weekly_reminder_sends_once_inside_window(db, org, monkeypatch):
    from backend.app.services import weekly_report_reminder_scheduler as scheduler

    _config(db, enabled=True, first_weekday=5, first_time="17:00")
    client = FakeClient()
    monkeypatch.setattr(
        scheduler,
        "get_sessionmaker",
        lambda: sessionmaker(bind=db.get_bind(), expire_on_commit=False),
    )

    result = scheduler.run_weekly_reminder(
        now=datetime(2026, 12, 11, 17, 5), client=client
    )
    assert result is not None
    assert result["kind"] == "first"
    assert result["weekKey"] == WEEK
    assert result["sent"] == 2
    assert result["digestSent"] == 1

    # 同一窗口内下一分钟再 tick：人员和 HR 卡都已被唯一键挡住。
    again = scheduler.run_weekly_reminder(
        now=datetime(2026, 12, 11, 17, 6), client=client
    )
    assert again is not None
    assert again["sent"] == 0
    assert again["skipped"] == 2
    assert again["digestSent"] == 0
    assert again["digestSkipped"] == 1
    assert len(client.calls) == 3


def test_start_respects_global_scheduler_switch(monkeypatch):
    """测试进程里根 conftest 关掉总开关，``start()`` 不能真起线程。"""
    from backend.app.core.config import settings
    from backend.app.services import weekly_report_reminder_scheduler as scheduler

    monkeypatch.setattr(settings, "weekly_report_reminder_scheduler_enabled", False)
    scheduler.start()
    assert scheduler.get_scheduler_status()["running"] is False
