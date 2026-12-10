"""员工周报提醒配置 API 测试（2026-12-10）。

覆盖
----
1. 默认值 —— 首次读取自动懒创建单行配置：启用、周五 17:00、
   补提醒关（周一 10:00）、HR 汇总卡开。
2. 读写往返 —— PUT 合法值落库，GET 读回一致；记录操作人。
3. 校验 —— 非法星期（<1 / >7）、非法时间（25:00 / 9:00 / 17:60）→ 422，
   且提示为中文。
4. 补提醒 —— 与首次提醒同一天时必须晚于首次时间，否则 400；
   不同天则不受先后约束。
5. 权限 —— 只有 HR / 系统管理员可读写；主管、普通员工一律 403。

约定：``firstWeekday`` 采用 **1=周一 … 7=周日**（ISO），默认 5 = 周五。
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.domain.models import (
    Base,
    Department,
    Employee,
    HrDepartmentConfig,
)
from backend.app.domain.weekly_report_models import WeeklyReportReminderConfig
from backend.app.routes.weekly_report_reminder_settings import (
    TIME_ERROR,
    WEEKDAY_ERROR,
)

PREFIX = "/v1/weekly-report-reminder"

DEFAULTS = {
    "enabled": True,
    "firstWeekday": 5,
    "firstTime": "17:00",
    "secondEnabled": False,
    "secondWeekday": 1,
    "secondTime": "10:00",
    "hrDigestEnabled": True,
}

VALID_PAYLOAD = {
    "enabled": True,
    "firstWeekday": 4,
    "firstTime": "18:30",
    "secondEnabled": True,
    "secondWeekday": 5,
    "secondTime": "10:00",
    "hrDigestEnabled": False,
}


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
            Department(id="D_HR", name="人事行政部", active=True),
            Department(id="D_KEFU", name="客服部", active=True),
        ]
    )
    db.add_all(
        [
            Employee(
                id="E_HR",
                name="HR",
                department_id="D_HR",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_KEFU_LEADER",
                name="客服主管",
                department_id="D_KEFU",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_KEFU_STAFF",
                name="客服专员",
                department_id="D_KEFU",
                employment_status="active",
                account_status="enabled",
            ),
        ]
    )
    db.flush()
    db.get(Department, "D_KEFU").leader_id = "E_KEFU_LEADER"
    db.get(Department, "D_HR").leader_id = "E_HR"
    db.add(HrDepartmentConfig(department_id="D_HR", active=True))
    db.commit()


@pytest.fixture()
def client(db):
    from backend.app.main import app

    # 复用已有路由模块的依赖对象（get_db / get_current_user 是同一批函数对象）
    from backend.app.routes import weekly_report_settings as routes

    current = {"user": None}

    def _override_user():
        return current["user"]

    def _override_db():
        yield db

    app.dependency_overrides[routes.get_current_user] = _override_user
    app.dependency_overrides[routes.get_db] = _override_db
    with TestClient(app) as c:
        c.current = current  # type: ignore[attr-defined]
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def as_user(client, db, org):
    def _set(employee_id: str) -> None:
        client.current["user"] = db.get(Employee, employee_id)  # type: ignore[attr-defined]

    return _set


@pytest.fixture()
def hr_token(client, org, as_user):
    as_user("E_HR")
    return "E_HR"


@pytest.fixture()
def leader_token(client, org, as_user):
    as_user("E_KEFU_LEADER")
    return "E_KEFU_LEADER"


def _count_configs(db) -> int:
    return len(db.scalars(select(WeeklyReportReminderConfig)).all())


def test_get_config_creates_defaults(client, hr_token, db):
    """首次 GET 懒创建默认配置（单行 id=1），重复读取不新增行。"""
    resp = client.get(f"{PREFIX}/config")
    assert resp.status_code == 200
    assert resp.json() == DEFAULTS
    assert _count_configs(db) == 1

    again = client.get(f"{PREFIX}/config")
    assert again.status_code == 200
    assert again.json() == DEFAULTS
    assert _count_configs(db) == 1

    cfg = db.get(WeeklyReportReminderConfig, 1)
    assert cfg is not None
    assert cfg.updated_by is None


def test_put_config_roundtrip(client, hr_token, db):
    """合法值落库并读回；记录 updated_by / updated_at。"""
    resp = client.put(f"{PREFIX}/config", json=VALID_PAYLOAD)
    assert resp.status_code == 200, resp.text
    assert resp.json() == VALID_PAYLOAD

    read = client.get(f"{PREFIX}/config")
    assert read.status_code == 200
    assert read.json() == VALID_PAYLOAD

    cfg = db.get(WeeklyReportReminderConfig, 1)
    assert cfg.first_weekday == 4
    assert cfg.first_time == "18:30"
    assert cfg.second_enabled is True
    assert cfg.hr_digest_enabled is False
    assert cfg.updated_by == "E_HR"
    assert cfg.updated_at is not None


@pytest.mark.parametrize(
    "patch",
    [
        {"firstTime": "25:00"},
        {"firstTime": "9:00"},
        {"firstTime": "17:60"},
        {"firstWeekday": 8},
        {"firstWeekday": 0},
        {"secondEnabled": True, "secondTime": "24:00"},
        {"secondEnabled": True, "secondWeekday": -1},
    ],
)
def test_put_config_validates_time_and_weekday(client, hr_token, patch):
    """非法星期 / 时间 → 422，提示为中文；不落库。"""
    payload = {**VALID_PAYLOAD, **patch}
    resp = client.put(f"{PREFIX}/config", json=payload)
    assert resp.status_code == 422, resp.text

    body = json.dumps(resp.json(), ensure_ascii=False)
    expected = (
        TIME_ERROR
        if any(key.endswith("Time") for key in patch)
        else WEEKDAY_ERROR
    )
    assert expected in body, body


def test_PUT空对象按整表替换重置为默认(client, hr_token):
    """PUT 是整体替换：空对象也会按模型默认值覆盖当前配置（非局部 patch）。"""
    assert client.put(f"{PREFIX}/config", json=VALID_PAYLOAD).status_code == 200
    resp = client.put(f"{PREFIX}/config", json={})
    assert resp.status_code == 200, resp.text
    assert resp.json() == DEFAULTS
    assert client.get(f"{PREFIX}/config").json() == DEFAULTS


def test_put_config_accepts_valid_values_after_rejection(client, hr_token):
    """被拒绝后不污染配置：再 PUT 合法值仍成功。"""
    bad = {**VALID_PAYLOAD, "firstTime": "25:00"}
    assert client.put(f"{PREFIX}/config", json=bad).status_code == 422
    assert client.put(f"{PREFIX}/config", json=VALID_PAYLOAD).status_code == 200
    assert client.get(f"{PREFIX}/config").json() == VALID_PAYLOAD


def test_second_reminder_must_be_later_on_same_day(client, hr_token):
    """同一天补提醒必须晚于首次；不同天不受先后约束。"""
    same_day_earlier = {
        **VALID_PAYLOAD,
        "firstWeekday": 5,
        "firstTime": "17:00",
        "secondEnabled": True,
        "secondWeekday": 5,
        "secondTime": "16:00",
    }
    resp = client.put(f"{PREFIX}/config", json=same_day_earlier)
    assert resp.status_code == 400, resp.text
    assert "补提醒" in resp.json()["detail"] and "晚于" in resp.json()["detail"]

    same_time = {**same_day_earlier, "secondTime": "17:00"}
    resp = client.put(f"{PREFIX}/config", json=same_time)
    assert resp.status_code == 400, resp.text

    later = {**same_day_earlier, "secondTime": "17:30"}
    assert client.put(f"{PREFIX}/config", json=later).status_code == 200

    other_day_earlier_time = {
        **same_day_earlier,
        "secondWeekday": 6,
        "secondTime": "09:00",
    }
    assert client.put(f"{PREFIX}/config", json=other_day_earlier_time).status_code == 200


def test_second_reminder_time_not_checked_when_disabled(client, hr_token):
    """补提醒关闭时，其时间不参与先后校验（允许保留旧值）。"""
    payload = {
        **VALID_PAYLOAD,
        "firstWeekday": 5,
        "firstTime": "17:00",
        "secondEnabled": False,
        "secondWeekday": 5,
        "secondTime": "16:00",
    }
    assert client.put(f"{PREFIX}/config", json=payload).status_code == 200


def test_leader_cannot_update_config(client, leader_token):
    """主管（部门负责人）没有 system:weekly-report:manage → 403。"""
    assert client.get(f"{PREFIX}/config").status_code == 403
    resp = client.put(f"{PREFIX}/config", json=VALID_PAYLOAD)
    assert resp.status_code == 403


def test_staff_cannot_read_or_update_config(client, as_user):
    """普通员工 → 403。"""
    as_user("E_KEFU_STAFF")
    assert client.get(f"{PREFIX}/config").status_code == 403
    assert client.put(f"{PREFIX}/config", json=VALID_PAYLOAD).status_code == 403


def test_get_or_create_config_is_idempotent(db):
    """服务层懒创建只产生一行；默认值序列化稳定。"""
    from backend.app.services.weekly_report_reminder import (
        get_or_create_config,
        serialize_config,
    )

    first = get_or_create_config(db)
    second = get_or_create_config(db)
    assert first.id == 1
    assert second.id == 1
    assert _count_configs(db) == 1
    assert serialize_config(first) == DEFAULTS
