"""四色性格测试（招聘版）并入测试：公网接口、幂等、outbox、H5/报告、管理台权限。"""

from __future__ import annotations

import csv
import io
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.config import settings
from backend.app.core.db import get_db
from backend.app.domain.models import Base, Employee, SystemAdmin
from backend.app.domain.personality_models import (
    PersonalityOutbox,
    PersonalityPosition,
    PersonalitySubmission,
)
from backend.app.main import app
from backend.app.routes.auth import _generate_token
from backend.app.services.personality import core

BASE = "/v1/personality"


def _answers(d: int = 15, i: int = 10, s: int = 10, c: int = 5) -> list[str]:
    return ["D"] * d + ["I"] * i + ["S"] * s + ["C"] * c


def _body(sid: str, *, code: str = "p_abc", answers=None, **kw) -> dict:
    payload = {
        "id": sid,
        "position_code": code,
        "name": "张三",
        "phone": "13800138000",
        "counts": {"D": 15, "I": 10, "S": 10, "C": 5},  # 客户端值会被忽略并重算
        "answers": answers or _answers(),
        "duration_ms": 65000,
    }
    payload.update(kw)
    return payload


def _sid() -> str:
    return uuid.uuid4().hex[:16]


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, future=True)
    db = TestingSession()
    db.add(
        PersonalityPosition(
            code="p_abc", name="剪辑", active=True, created_at=core.utc_now()
        )
    )
    db.add(PersonalityPosition(code="p_off", name="停用岗", active=False, created_at=core.utc_now()))
    db.add(Employee(id="E_HR", name="人事专员", department_id="D_HR"))
    db.add(Employee(id="E_EMP", name="普通员工", department_id="D_BIZ"))
    db.add(SystemAdmin(employee_id="E_HR", active=True))
    db.commit()

    def _override():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = _override
    monkeypatch.setattr(settings, "personality_public_base_url", "https://ssxg.example.com")
    monkeypatch.setattr(settings, "personality_feishu_webhook_url", "https://hook.example.com/x")
    monkeypatch.setattr(settings, "personality_feishu_webhook_secret", "sec")
    monkeypatch.setattr(settings, "personality_report_secret", "report-secret")
    sent: list[dict] = []
    state = {"fail": False}

    def fake_send(payload, attempt, submission_id):
        if state["fail"]:
            return False, "FEISHU_REJECTED"
        sent.append(payload)
        return True, ""

    monkeypatch.setattr(core, "send_card", fake_send)
    client = TestClient(app, raise_server_exceptions=True)
    yield client, db, sent, state
    app.dependency_overrides.pop(get_db, None)
    db.close()


def _headers(employee_id: str) -> dict:
    token, _ = _generate_token(employee_id, employee_id, 1)
    return {"Authorization": f"Bearer {token}"}


def test_get_position_and_inactive(env):
    client, *_ = env
    r = client.get(f"{BASE}/positions/p_abc")
    assert r.status_code == 200
    assert r.json() == {"code": "p_abc", "name": "剪辑", "general": False}
    assert client.get(f"{BASE}/positions/p_off").json()["error_code"] == "POSITION_NOT_FOUND"
    assert client.get(f"{BASE}/positions/nope").status_code == 404


def test_submission_validation(env):
    client, *_ = env
    sid = _sid()
    assert client.post(f"{BASE}/submissions", json=_body(sid)).json()["error_code"] == "INVALID_REQUEST_ID"
    h = {"X-Request-Id": sid}
    r = client.post(f"{BASE}/submissions", json=_body("other-1234"), headers=h)
    assert r.json()["error_code"] == "INVALID_ID"
    assert (
        client.post(f"{BASE}/submissions", json=_body(sid, name=" "), headers=h).json()["error_code"]
        == "INVALID_NAME"
    )
    assert (
        client.post(f"{BASE}/submissions", json=_body(sid, phone="12345"), headers=h).json()["error_code"]
        == "INVALID_PHONE"
    )
    assert (
        client.post(f"{BASE}/submissions", json=_body(sid, answers=["D"] * 39), headers=h).json()[
            "error_code"
        ]
        == "INVALID_ANSWERS"
    )
    assert (
        client.post(f"{BASE}/submissions", json=_body(sid, code="p_off"), headers=h).json()[
            "error_code"
        ]
        == "POSITION_NOT_FOUND"
    )


def test_submission_recomputes_counts_enqueues_and_is_idempotent(env):
    client, db, sent, state = env
    sid = _sid()
    r = client.post(f"{BASE}/submissions", json=_body(sid, answers=_answers(d=30, i=5, s=4, c=1)), headers={"X-Request-Id": sid})
    assert r.status_code == 200
    assert r.json() == {"id": sid, "duplicate": False, "synced": True}
    sub = db.get(PersonalitySubmission, sid)
    assert (sub.d, sub.i, sub.s, sub.c, sub.dominant) == (30, 5, 4, 1, "D")
    assert sub.position_name == "剪辑"
    assert len(sent) == 1
    card = sent[0]["card"]
    text = json.dumps(card, ensure_ascii=False)
    assert "张三" in text and "剪辑" in text and "D 30 / I 5 / S 4 / C 1" in text
    assert f"/r/{sid}?token=" in text
    assert db.scalar(select(PersonalityOutbox)).status == "sent"

    again = client.post(f"{BASE}/submissions", json=_body(sid), headers={"X-Request-Id": sid})
    assert again.json() == {"id": sid, "duplicate": True, "synced": True}
    assert len(sent) == 1


def test_general_submission_and_failed_push_retry_flow(env):
    client, db, sent, state = env
    state["fail"] = True
    sid = _sid()
    r = client.post(
        f"{BASE}/submissions",
        json=_body(sid, code="__general__"),
        headers={"X-Request-Id": sid},
    )
    assert r.json()["synced"] is False
    sub = db.get(PersonalitySubmission, sid)
    assert sub.position_name == "通用测评"
    ev = db.scalar(select(PersonalityOutbox))
    assert ev.status == "pending" and ev.last_error == "FEISHU_REJECTED"
    assert ev.next_attempt_at is not None

    # 到期后 process_due 重试成功
    ev.next_attempt_at = core.utc_now()
    db.commit()
    state["fail"] = False
    assert core.process_due(db) == 1
    db.refresh(ev)
    assert ev.status == "sent" and ev.attempts == 2
    assert len(sent) == 1


def test_h5_pages_and_report_token(env):
    client, db, *_ = env
    r = client.get(f"{BASE}/t/p_abc")
    assert r.status_code == 200 and "剪辑" in r.text
    assert r.headers["cache-control"] == "no-store"
    assert client.get(f"{BASE}/t/p_off").status_code == 200
    assert client.get(f"{BASE}/t/nope").status_code == 404
    assert client.get(f"{BASE}/t").status_code == 200

    sid = _sid()
    client.post(f"{BASE}/submissions", json=_body(sid), headers={"X-Request-Id": sid})
    token = core.report_token(sid, "report-secret")
    ok = client.get(f"{BASE}/r/{sid}", params={"token": token})
    assert ok.status_code == 200 and "张三" in ok.text
    assert client.get(f"{BASE}/r/{sid}", params={"token": "bad"}).status_code == 403
    assert client.get(f"{BASE}/r/nope", params={"token": "x"}).status_code == 403


def test_admin_permissions_and_management_actions(env):
    client, db, sent, state = env
    # 未登录 / 普通员工 403
    assert client.get(f"{BASE}/admin/positions").status_code == 401
    denied = client.get(f"{BASE}/admin/positions", headers=_headers("E_EMP"))
    assert denied.status_code == 403
    h = _headers("E_HR")

    created = client.post(f"{BASE}/admin/positions", json={"name": "主播"}, headers=h)
    assert created.status_code == 200
    pos = created.json()["data"]["position"]
    assert pos["code"].startswith("p_") and pos["entry_url"].endswith(f"/t/{pos['code']}")
    listed = client.get(f"{BASE}/admin/positions", headers=h).json()["data"]
    assert listed["general"]["code"] == "__general__"
    assert len(listed["positions"]) == 3
    toggled = client.post(f"{BASE}/admin/positions/{pos['code']}/toggle", headers=h).json()
    assert toggled["data"]["position"]["active"] is False

    # 二维码 PNG
    qr = client.get(f"{BASE}/admin/positions/p_abc/qrcode.png", headers=h)
    assert qr.status_code == 200 and qr.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert client.get(f"{BASE}/admin/qrcode.png", headers=h).status_code == 200

    # 造两条提交
    ids = []
    for name in ("张三", "=SUM(A1)"):
        sid = _sid()
        ids.append(sid)
        client.post(
            f"{BASE}/submissions",
            json=_body(sid, name=name, code="p_abc"),
            headers={"X-Request-Id": sid},
        )
    data = client.get(f"{BASE}/admin/submissions", params={"position": "p_abc"}, headers=h).json()["data"]
    assert data["total"] == 2 and data["page_size"] == 50
    row = next(r for r in data["rows"] if r["id"] == ids[0])
    assert row["feishu_status"] == "sent" and row["feishu_status_text"] == "已推送"
    assert row["report_url"].startswith("https://ssxg.example.com/r/")

    # CSV 导出带 BOM 且防注入
    csv_res = client.get(f"{BASE}/admin/submissions/export", headers=h)
    assert csv_res.status_code == 200
    text = csv_res.content.decode("utf-8")
    assert text.startswith("\ufeff")
    rows = list(csv.reader(io.StringIO(text[1:])))
    assert rows[0][0] == "提交时间(北京时间)"
    assert any(r[1] == "'=SUM(A1)" for r in rows[1:])

    # 失败事件重试
    state["fail"] = True
    sid = _sid()
    client.post(f"{BASE}/submissions", json=_body(sid, code="p_abc"), headers={"X-Request-Id": sid})
    ev = db.scalar(select(PersonalityOutbox).where(PersonalityOutbox.submission_id == sid))
    state["fail"] = False
    retry = client.post(f"{BASE}/admin/outbox/{ev.event_id}/retry", headers=h).json()["data"]
    assert retry["status"] == "sent"

    # 删除提交后 pending outbox 置 dead
    state["fail"] = True
    sid2 = _sid()
    client.post(f"{BASE}/submissions", json=_body(sid2, code="p_abc"), headers={"X-Request-Id": sid2})
    ev2 = db.scalar(select(PersonalityOutbox).where(PersonalityOutbox.submission_id == sid2))
    assert client.delete(f"{BASE}/admin/submissions/{sid2}", headers=h).status_code == 200
    db.refresh(ev2)
    assert ev2.status == "dead" and ev2.last_error == "submission_deleted"
    assert db.get(PersonalitySubmission, sid2) is None
    remaining = client.get(f"{BASE}/admin/submissions", headers=h).json()["data"]["total"]
    assert remaining == 3


def test_unconfigured_webhook_and_signing(monkeypatch):
    monkeypatch.setattr(settings, "personality_feishu_webhook_url", "")
    ok, err = core.send_card({"msg_type": "text"}, 1, "sub1")
    assert (ok, err) == (False, "FEISHU_NOT_CONFIGURED")
    sig = core.feishu_sign("secret", "1700000000")
    assert isinstance(sig, str) and len(sig) > 0


def test_migration_script_is_idempotent(tmp_path, monkeypatch):
    import importlib.util
    import sqlite3
    from pathlib import Path

    script = Path(__file__).resolve().parents[2] / "scripts" / "migrate_recruit_personality.py"
    spec = importlib.util.spec_from_file_location("migrate_recruit_personality", script)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)

    src_path = tmp_path / "recruit.db"
    conn = sqlite3.connect(str(src_path))
    conn.execute(
        "CREATE TABLE positions (id INTEGER PRIMARY KEY, code VARCHAR(32), name VARCHAR(60), active INTEGER, created_at VARCHAR(32))"
    )
    conn.execute(
        "CREATE TABLE submissions (id VARCHAR(64) PRIMARY KEY, position_code VARCHAR(32), position_name VARCHAR(60), name VARCHAR(60), phone VARCHAR(11), d INTEGER, i INTEGER, s INTEGER, c INTEGER, dominant VARCHAR(16), answers TEXT, duration_ms INTEGER, created_at VARCHAR(32))"
    )
    conn.execute(
        "CREATE TABLE outbox (id INTEGER PRIMARY KEY, event_id VARCHAR(40), submission_id VARCHAR(64), event_type VARCHAR(32), payload TEXT, status VARCHAR(16), attempts INTEGER, last_error VARCHAR(200), next_attempt_at VARCHAR(32), created_at VARCHAR(32), sent_at VARCHAR(32))"
    )
    conn.execute(
        "INSERT INTO positions VALUES (1,'p_old','旧岗位',1,'2026-12-30T04:32:25.600Z')"
    )
    conn.execute(
        "INSERT INTO submissions VALUES ('s1','p_old','旧岗位','李四','13900139000',15,10,10,5,'D','[]',1000,'2026-12-30T04:32:37.310Z')"
    )
    conn.execute(
        "INSERT INTO outbox VALUES (1,'evt_old','s1','feishu_card','{}','pending',4,'FEISHU_TIMEOUT','2026-12-30T04:41:40.406Z','2026-12-30T04:32:37.310Z',NULL)"
    )
    conn.commit()
    conn.close()

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, future=True)
    monkeypatch.setattr(mig, "get_sessionmaker", lambda: TestingSession)

    dry = mig.migrate(src_path, apply=False)
    assert dry["positions"]["inserted"] == 1 and dry["submissions"]["inserted"] == 1
    db = TestingSession()
    assert db.get(PersonalitySubmission, "s1") is None
    db.close()

    applied = mig.migrate(src_path, apply=True)
    assert applied["outbox"]["inserted"] == 1
    db = TestingSession()
    sub = db.get(PersonalitySubmission, "s1")
    assert sub.name == "李四" and sub.created_at.strftime("%Y-%m-%d") == "2026-12-30"
    ev = db.scalar(select(PersonalityOutbox))
    # 历史 pending 事件迁移后不自动补推
    assert ev.status == "pending" and ev.next_attempt_at is None and ev.attempts == 4
    db.close()

    again = mig.migrate(src_path, apply=True)
    assert again["positions"]["existing"] == 1 and again["outbox"]["existing"] == 1
    assert again["submissions"]["inserted"] == 0
