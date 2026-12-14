"""月度考勤核对（2026-12-14）：确认、异议、催办、锁定、归属校验。"""
from __future__ import annotations

import logging
from datetime import date, datetime

from backend.app.domain.attendance_period_models import (
    AttendanceMonthDispute,
    AttendanceMonthReconcile,
)
from backend.app.services import attendance_reconcile as ar
from backend.app.tests.attendance_notice_test_utils import add_employee

PERIOD = "2026-11"
NOW = datetime(2026, 12, 2, 10, 0)


class FakeCardClient:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.sent: list[tuple[str, dict]] = []

    def send_card_message(self, receive_id: str, card: dict, **kwargs):
        if self.fail:
            raise RuntimeError("feishu send failed: token=secret")
        self.sent.append((receive_id, card))
        return {"message_id": f"m{len(self.sent)}"}


def _row(db, employee_id: str = "E1") -> AttendanceMonthReconcile:
    db.expire_all()
    return db.query(AttendanceMonthReconcile).filter_by(
        employee_id=employee_id, period_key=PERIOD
    ).one()


# ── 确认 ────────────────────────────────────────────────────


def test_confirm_marks_confirmed(db):
    add_employee(db, id="E1", open_id="ou_1")
    ar.get_or_create_reconcile(
        db, "E1", PERIOD, start=date(2026, 11, 1), end=date(2026, 11, 30)
    )

    assert ar.confirm(db, employee_id="E1", period_key_value=PERIOD, now=NOW) == "confirmed"
    row = _row(db)
    assert row.status == "confirmed"
    assert row.confirmed_at is not None


def test_confirm_is_idempotent(db):
    add_employee(db, id="E1", open_id="ou_1")
    ar.get_or_create_reconcile(db, "E1", PERIOD)

    ar.confirm(db, employee_id="E1", period_key_value=PERIOD, now=NOW)
    assert ar.confirm(db, employee_id="E1", period_key_value=PERIOD, now=NOW) == "already"


def test_confirm_unknown_period_not_found(db):
    add_employee(db, id="E1", open_id="ou_1")
    assert ar.confirm(db, employee_id="E1", period_key_value="2026-09", now=NOW) == "not_found"


def test_confirmed_employee_not_reminded_or_locked(db):
    add_employee(db, id="E1", open_id="ou_1")
    ar.get_or_create_reconcile(db, "E1", PERIOD)
    ar.confirm(db, employee_id="E1", period_key_value=PERIOD, now=NOW)

    assert ar.due_reminders(db, PERIOD) == []
    assert ar.due_locks(db, PERIOD, now=datetime(2026, 12, 20, 10, 0)) == []


# ── 异议 ────────────────────────────────────────────────────


def test_dispute_records_row_and_marks_disputed(db):
    add_employee(db, id="E1", open_id="ou_1")
    ar.get_or_create_reconcile(db, "E1", PERIOD)

    ar.open_dispute(
        db,
        employee_id="E1",
        period_key_value=PERIOD,
        work_date=date(2026, 11, 3),
        reason="rest",
        note="3 号我是休息",
    )

    db.expire_all()
    dispute = db.query(AttendanceMonthDispute).one()
    assert dispute.work_date == date(2026, 11, 3)
    assert dispute.reason == "rest"
    assert dispute.source == "card"
    row = _row(db)
    assert row.status == "disputed"
    assert row.dispute_count == 1


def test_dispute_does_not_revert_confirmed(db):
    add_employee(db, id="E1", open_id="ou_1")
    ar.get_or_create_reconcile(db, "E1", PERIOD)
    ar.confirm(db, employee_id="E1", period_key_value=PERIOD, now=NOW)

    ar.open_dispute(
        db,
        employee_id="E1",
        period_key_value=PERIOD,
        work_date=date(2026, 11, 7),
        reason="forgot",
    )

    assert _row(db).status == "confirmed"


# ── 催办 / 锁定 ─────────────────────────────────────────────


def test_deadline_and_lock_dates(db):
    assert ar.deadline_for("2026-11") == date(2026, 12, 5)
    assert ar.deadline_for("2026-12") == date(2027, 1, 5)


def test_remind_sent_once_then_status_reminded(db):
    add_employee(db, id="E1", open_id="ou_1")
    ar.get_or_create_reconcile(
        db, "E1", PERIOD, start=date(2026, 11, 1), end=date(2026, 11, 30)
    )
    client = FakeCardClient()

    first = ar.run_reconcile_stage(
        db, "remind", PERIOD, now=datetime(2026, 12, 5, 10, 0), client=client
    )
    second = ar.run_reconcile_stage(
        db, "remind", PERIOD, now=datetime(2026, 12, 5, 11, 0), client=client
    )

    assert first["sent"] == 1
    assert second["sent"] == 0
    assert len(client.sent) == 1
    assert _row(db).status == "reminded"
    assert _row(db).remind_sent_at is not None


def test_remind_failure_logs_without_sensitive_values(db, caplog):
    add_employee(db, id="E1", name="张三", open_id="ou_secret_openid")
    ar.get_or_create_reconcile(db, "E1", PERIOD)

    with caplog.at_level(logging.WARNING):
        result = ar.run_reconcile_stage(
            db, "remind", PERIOD, now=datetime(2026, 12, 5, 10, 0), client=FakeCardClient(fail=True)
        )

    assert result["failed"] == 1
    text = caplog.text
    assert "employee_id=E1" in text
    assert "ou_secret_openid" not in text
    assert "张三" not in text
    # 发送失败不标记已催，下一轮还能再试
    assert _row(db).status == "pending"


def test_lock_after_three_days(db):
    add_employee(db, id="E1", open_id="ou_1")
    add_employee(db, id="E2", name="李四", open_id="ou_2")
    ar.get_or_create_reconcile(db, "E1", PERIOD)
    ar.get_or_create_reconcile(db, "E2", PERIOD)
    ar.confirm(db, employee_id="E2", period_key_value=PERIOD, now=NOW)

    early = ar.run_reconcile_stage(
        db, "lock", PERIOD, now=datetime(2026, 12, 7, 10, 0), client=None
    )
    late = ar.run_reconcile_stage(
        db, "lock", PERIOD, now=datetime(2026, 12, 8, 10, 0), client=None
    )

    assert early["locked"] == 0
    assert late["locked"] == 1
    assert _row(db, "E1").status == "locked"
    assert _row(db, "E2").status == "confirmed"


def test_list_reconciles_and_summary(db):
    add_employee(db, id="E1", name="张三", open_id="ou_1")
    add_employee(db, id="E2", name="李四", open_id="ou_2")
    ar.get_or_create_reconcile(db, "E1", PERIOD)
    ar.get_or_create_reconcile(db, "E2", PERIOD)
    ar.confirm(db, employee_id="E2", period_key_value=PERIOD, now=NOW)

    rows = ar.list_reconciles(db, PERIOD)
    assert [row["employee_name"] for row in rows] == ["张三", "李四"]
    assert ar.summarize(db, PERIOD) == {
        "pending": 1,
        "confirmed": 1,
        "disputed": 0,
        "reminded": 0,
        "locked": 0,
    }


# ── 卡片交互（归属校验 + 落库）──────────────────────────────


def _action_body(action: str, *, open_id: str, **value) -> dict:
    return {
        "event": {
            "operator": {"open_id": open_id},
            "action": {"value": {"action": action, **value}, "form_value": {}},
        }
    }


def test_reconcile_confirm_from_other_person_rejected(db):
    import asyncio

    from backend.app.routes import feishu_bot as feishu_bot_routes

    add_employee(db, id="E1", name="张三", open_id="ou_1")
    add_employee(db, id="E2", name="李四", open_id="ou_2")
    ar.get_or_create_reconcile(db, "E1", PERIOD)
    client = FakeCardClient()

    result = asyncio.run(
        feishu_bot_routes._handle_card_action(
            db,
            client,
            _action_body(
                "attendance_reconcile_confirm",
                open_id="ou_2",
                employee_id="E1",
                period_key=PERIOD,
            ),
            event_id="e1",
        )
    )

    assert result["message"] == "卡片归属不匹配"
    assert _row(db, "E1").status == "pending"
    assert "不是发给你的" in str(client.sent[0][1])


def test_reconcile_confirm_by_owner_marks_confirmed(db):
    import asyncio

    from backend.app.routes import feishu_bot as feishu_bot_routes

    add_employee(db, id="E1", name="张三", open_id="ou_1")
    ar.get_or_create_reconcile(db, "E1", PERIOD)

    result = asyncio.run(
        feishu_bot_routes._handle_card_action(
            db,
            FakeCardClient(),
            _action_body(
                "attendance_reconcile_confirm",
                open_id="ou_1",
                employee_id="E1",
                period_key=PERIOD,
            ),
            event_id="e2",
        )
    )

    assert result["message"] == "考勤核对已确认"
    assert _row(db, "E1").status == "confirmed"


def test_reconcile_dispute_asks_for_days_without_writing(db):
    import asyncio

    from backend.app.routes import feishu_bot as feishu_bot_routes

    add_employee(db, id="E1", name="张三", open_id="ou_1")
    ar.get_or_create_reconcile(db, "E1", PERIOD)
    client = FakeCardClient()

    result = asyncio.run(
        feishu_bot_routes._handle_card_action(
            db,
            client,
            _action_body(
                "attendance_reconcile_dispute",
                open_id="ou_1",
                employee_id="E1",
                period_key=PERIOD,
            ),
            event_id="e3",
        )
    )

    assert result["message"] == "已转入对话说明"
    assert db.query(AttendanceMonthDispute).count() == 0
    assert "哪几天有问题" in str(client.sent[0][1])


def test_chat_dispute_confirm_writes_rows(db):
    import asyncio

    from backend.app.domain.bot_models import BotSession
    from backend.app.routes import feishu_bot as feishu_bot_routes

    add_employee(db, id="E1", name="张三", open_id="ou_1")
    session = BotSession(
        open_id="ou_1",
        app_id="cli_test",
        user_id="u_1",
        employee_id="E1",
        state=feishu_bot_routes.feishu_bot.STATE_COLLECTING,
        intent=feishu_bot_routes.feishu_bot.INTENT_ATTENDANCE,
        collected={
            "period": "2026-11",
            "days": [3, 7],
            "reason": "rest",
            "raw_text": "11 月 3 号和 7 号我是休息",
        },
    )
    db.add(session)
    db.commit()

    asyncio.run(
        feishu_bot_routes._handle_card_action(
            db,
            FakeCardClient(),
            _action_body(
                "attendance_dispute_confirm", open_id="ou_1", session_id=session.id
            ),
            event_id="e4",
        )
    )

    db.expire_all()
    disputes = db.query(AttendanceMonthDispute).order_by(AttendanceMonthDispute.work_date).all()
    assert [row.work_date for row in disputes] == [date(2026, 11, 3), date(2026, 11, 7)]
    assert {row.source for row in disputes} == {"chat"}
    assert disputes[0].period_key == PERIOD


def test_confirm_does_not_override_locked(db):
    add_employee(db, id="E1", open_id="ou_1")
    db.add(
        AttendanceMonthReconcile(employee_id="E1", period_key=PERIOD, status="locked")
    )
    db.commit()

    assert ar.confirm(db, employee_id="E1", period_key_value=PERIOD, now=NOW) == "locked"
    row = _row(db)
    assert row.status == "locked"
    assert row.confirmed_at is None


def test_dispute_does_not_reopen_locked(db):
    add_employee(db, id="E1", open_id="ou_1")
    db.add(
        AttendanceMonthReconcile(employee_id="E1", period_key=PERIOD, status="locked")
    )
    db.commit()

    ar.open_dispute(
        db,
        employee_id="E1",
        period_key_value=PERIOD,
        work_date=date(2026, 11, 7),
        reason="rest",
    )

    assert _row(db).status == "locked"
    db.expire_all()
    disputes = db.query(AttendanceMonthDispute).all()
    assert len(disputes) == 1


def test_reconcile_confirm_on_locked_keeps_locked_and_replies(db):
    import asyncio

    from backend.app.routes import feishu_bot as feishu_bot_routes

    add_employee(db, id="E1", name="张三", open_id="ou_1")
    db.add(
        AttendanceMonthReconcile(employee_id="E1", period_key=PERIOD, status="locked")
    )
    db.commit()
    client = FakeCardClient()

    result = asyncio.run(
        feishu_bot_routes._handle_card_action(
            db,
            client,
            _action_body(
                "attendance_reconcile_confirm",
                open_id="ou_1",
                employee_id="E1",
                period_key=PERIOD,
            ),
            event_id="e5",
        )
    )

    assert result["message"] == "核对已锁定"
    assert _row(db, "E1").status == "locked"
    assert "已按系统结果锁定" in str(client.sent[0][1])
