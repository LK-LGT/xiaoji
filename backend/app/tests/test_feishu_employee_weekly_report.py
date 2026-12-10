"""飞书端**员工**周报流程测试（2026-12-10，Task 9）。

覆盖
----
1. 聊天入口按角色分流：普通员工 / 非负责人主管 → 员工流程；部门负责人 → 主管流程；
   HR / 无资格者 → 明确提示卡
2. 员工文字周报表单 → 提交入库（report_type=employee）
3. 重复提交幂等（同一周同一人只有一份报告，不 500）
4. 员工表格版（卡片内表单 / 在线表格）提交入库
5. 未发布员工模板 → 中文错误卡，不落库
6. action 里的 department_id / employee_id 不可信：以点击者身份为准
7. 提醒卡「在飞书里填」按点击者角色打开选形式卡
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.domain.models import (
    Base,
    Department,
    Employee,
    FeishuIdentity,
    HrDepartmentConfig,
)
from backend.app.domain.weekly_report_models import (
    REPORT_TYPE_EMPLOYEE,
    WeeklyReport,
)
from backend.app.services import feishu_card, weekly_report_store
from backend.app.services import feishu_weekly_report as weekly
from backend.app.services.feishu_sheets import LINK_SHARE_TENANT_EDITABLE
from backend.app.services.weekly_report_config import (
    publish_dept_config,
    replace_dept_config,
)

# ===========================================================================
# 夹具
# ===========================================================================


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


def _employee_fields() -> list[dict]:
    return [
        {
            "key": "done",
            "title": "本周完成",
            "type": "text",
            "required": True,
            "options": [],
            "sortOrder": 0,
        },
        {
            "key": "next",
            "title": "下周计划",
            "type": "text",
            "required": True,
            "options": [],
            "sortOrder": 1,
        },
        {
            "key": "metrics",
            "title": "本周关键数据",
            "type": "metric_table",
            "required": False,
            "options": [],
            "sortOrder": 2,
        },
    ]


def _publish_employee_template(db, department_id: str = "D_ZHIBO") -> None:
    department = db.get(Department, department_id)
    replace_dept_config(
        db,
        department,
        extra_columns=["渠道"],
        metrics=[
            {
                "metricKey": "mk_gmv",
                "name": "GMV",
                "target": "100",
                "unit": "万",
                "active": True,
            }
        ],
        fields=_employee_fields(),
        report_type=REPORT_TYPE_EMPLOYEE,
    )
    publish_dept_config(
        db, department, publisher_id=None, report_type=REPORT_TYPE_EMPLOYEE
    )
    db.commit()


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
                name="直播主管",
                department_id="D_ZHIBO",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_MGR",
                name="直播组长",
                department_id="D_ZHIBO",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_STAFF",
                name="直播专员",
                department_id="D_ZHIBO",
                manager_id="E_MGR",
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
            Employee(
                id="E_HR",
                name="HR",
                department_id="D_HR",
                employment_status="active",
                account_status="enabled",
            ),
        ]
    )
    db.flush()
    db.get(Department, "D_ZHIBO").leader_id = "E_LEADER"
    # E_HR 只是 HR 角色（不兼部门负责人），用于验证 HR 不能走员工流程
    db.add(HrDepartmentConfig(department_id="D_HR", active=True))
    db.add_all(
        [
            FeishuIdentity(
                id="FID_LEADER",
                employee_id="E_LEADER",
                identity_type="open_id",
                identity_value="ou_leader",
                active=True,
            ),
            FeishuIdentity(
                id="FID_MGR",
                employee_id="E_MGR",
                identity_type="open_id",
                identity_value="ou_mgr",
                active=True,
            ),
            FeishuIdentity(
                id="FID_STAFF",
                employee_id="E_STAFF",
                identity_type="open_id",
                identity_value="ou_staff",
                active=True,
            ),
            FeishuIdentity(
                id="FID_KEFU",
                employee_id="E_KEFU_STAFF",
                identity_type="open_id",
                identity_value="ou_kefu",
                active=True,
            ),
            FeishuIdentity(
                id="FID_HR",
                employee_id="E_HR",
                identity_type="open_id",
                identity_value="ou_hr",
                active=True,
            ),
        ]
    )
    # 只发布直播部员工模板；客服部保持未发布
    _publish_employee_template(db, "D_ZHIBO")
    db.commit()
    return db


class FakeSheets:
    """飞书表格客户端替身 —— 只记调用，不联网。"""

    def __init__(self, *, values: list[list[str]] | None = None) -> None:
        self.values = values or []
        self.created: list[str] = []
        self.written: tuple[str, list[list[str]]] | None = None
        self.shared: list[str] = []

    def create_spreadsheet(self, title: str, *, folder_token: str | None = None) -> dict:
        self.created.append(title)
        return {
            "spreadsheet_token": "sht_employee",
            "url": "https://example.feishu.cn/sheets/sht_employee",
            "title": title,
        }

    def list_sheets(self, spreadsheet_token: str) -> list[dict]:
        return [{"sheet_id": "sheet1", "title": "Sheet1"}]

    def write_values(self, spreadsheet_token: str, range_: str, values) -> dict:
        self.written = (range_, values)
        return {}

    def set_link_share(self, spreadsheet_token: str, link_share_entity: str = "") -> dict:
        self.shared.append(link_share_entity)
        return {}

    def read_values(self, spreadsheet_token: str, range_: str) -> list[list[str]]:
        return self.values


class FakeClient:
    def __init__(self, *, sheets: FakeSheets | None = None) -> None:
        self.cards: list[dict] = []
        self.sheets = sheets or FakeSheets()

    def send_card_message(self, receive_id, card, receive_id_type="open_id"):
        self.cards.append({"receive_id": receive_id, "card": card})
        return {}

    # 在线表格版通过 FeishuSheetsClient(client) → client._request 调用
    def _request(self, method, path, *, json=None, params=None):
        json = json or {}
        if method == "POST" and path == "/sheets/v3/spreadsheets":
            return {"spreadsheet": self.sheets.create_spreadsheet(json["title"])}
        if method == "GET" and path.endswith("/sheets/query"):
            token = path.split("/")[4]
            return {"sheets": self.sheets.list_sheets(token)}
        if method == "PUT" and path.endswith("/values"):
            token = path.split("/")[4]
            value_range = json["valueRange"]
            self.sheets.write_values(
                token, value_range["range"], value_range["values"]
            )
            return {}
        if method == "GET" and "/values/" in path:
            token = path.split("/")[4]
            range_ = path.split("/values/", 1)[1]
            return {"valueRange": {"values": self.sheets.read_values(token, range_)}}
        if method == "PATCH" and "/permissions/" in path:
            token = path.split("/")[4]
            self.sheets.set_link_share(
                token, json.get("link_share_entity", "")
            )
            return {}
        raise AssertionError(f"unexpected sheets request: {method} {path}")


def _run(coro):
    return asyncio.run(coro)


def _action(
    action_name: str,
    *,
    open_id: str = "ou_staff",
    value: dict | None = None,
    form_value: dict | None = None,
) -> dict:
    return {
        "action": action_name,
        "value": value or {},
        "form_value": form_value or {},
        "open_id": open_id,
        "user_id": "",
    }


def _values(card: dict) -> list[dict]:
    """收集卡片里所有按钮的 value（递归，不依赖具体布局）。"""
    found: list[dict] = []

    def walk(node):
        if isinstance(node, dict):
            value = node.get("value")
            if isinstance(value, dict):
                found.append(value)
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(card)
    return found


def _card_text(card: dict) -> str:
    return str(card)


# ===========================================================================
# 1. 聊天入口按角色分流
# ===========================================================================


def test_chat_routes_plain_employee_to_employee_flow(org):
    from backend.app.routes.feishu_bot import _handle_weekly_report_chat

    client = FakeClient()
    result = _handle_weekly_report_chat(
        org, client, open_id="ou_staff", user_id="", week_key="2026-W50"
    )

    assert result["code"] == 0
    card = client.cards[-1]["card"]
    assert "员工周报" in _card_text(card)
    values = [v for v in _values(card) if "week_key" in v]
    assert values, "员工选形式卡必须带可点击按钮"
    assert {v.get("report_type") for v in values} == {"employee"}


def test_chat_routes_manager_who_is_not_leader_to_employee_flow(org):
    """有下属但不是部门负责人 → 仍走员工流程（资格服务唯一口径）。"""
    from backend.app.routes.feishu_bot import _handle_weekly_report_chat

    assert weekly.is_employee_reporter(org, org.get(Employee, "E_MGR")) is True
    client = FakeClient()
    _handle_weekly_report_chat(
        org, client, open_id="ou_mgr", user_id="", week_key="2026-W50"
    )

    card = client.cards[-1]["card"]
    assert "员工周报" in _card_text(card)
    assert {v.get("report_type") for v in _values(card) if "week_key" in v} == {
        "employee"
    }


def test_chat_routes_department_leader_to_leader_flow(org):
    from backend.app.routes.feishu_bot import _handle_weekly_report_chat

    client = FakeClient()
    _handle_weekly_report_chat(
        org, client, open_id="ou_leader", user_id="", week_key="2026-W50"
    )

    card = client.cards[-1]["card"]
    assert "员工周报" not in _card_text(card)
    assert {v.get("report_type") for v in _values(card) if "week_key" in v} == {
        "department"
    }


def test_chat_rejects_hr_with_explicit_card(org):
    from backend.app.routes.feishu_bot import _handle_weekly_report_chat

    client = FakeClient()
    result = _handle_weekly_report_chat(
        org, client, open_id="ou_hr", user_id="", week_key="2026-W50"
    )

    assert result["code"] == 0
    text = _card_text(client.cards[-1]["card"])
    assert "普通员工" in text
    assert "部门负责人" in text


# ===========================================================================
# 2. 文字周报表单 / 提交
# ===========================================================================


def test_employee_text_form_uses_employee_template(org):
    from backend.app.routes.feishu_bot import _handle_weekly_report_action

    client = FakeClient()
    _run(
        _handle_weekly_report_action(
            org,
            client,
            _action(
                feishu_card.ACTION_WEEKLY_REPORT_TEXT_FORM,
                value={"week_key": "2026-W50", "report_type": "employee"},
            ),
        )
    )

    card = client.cards[-1]["card"]
    assert "文字周报" in _card_text(card)
    assert "本周完成" in _card_text(card)
    assert "下周计划" in _card_text(card)
    submit_values = [
        v
        for v in _values(card)
        if v.get("action") == feishu_card.ACTION_WEEKLY_REPORT_TEXT_SUBMIT
    ]
    assert submit_values and submit_values[0]["report_type"] == "employee"


def test_employee_text_submit_saves_employee_report(org):
    from backend.app.routes.feishu_bot import _handle_weekly_report_action

    client = FakeClient()
    result = _run(
        _handle_weekly_report_action(
            org,
            client,
            _action(
                feishu_card.ACTION_WEEKLY_REPORT_TEXT_SUBMIT,
                value={"week_key": "2026-W50", "report_type": "employee"},
                form_value={
                    "done": "完成了 6 场直播",
                    "next": "下周复盘转化",
                },
            ),
        )
    )

    assert result == {"code": 0, "message": "周报已处理"}
    report = weekly_report_store.find_report(
        org, "D_ZHIBO", "2026-W50", "E_STAFF", report_type=REPORT_TYPE_EMPLOYEE
    )
    assert report is not None
    assert report.status == weekly_report_store.STATUS_SUBMITTED
    assert report.form_type == weekly_report_store.FORM_TEXT
    assert report.text_content["done"] == "完成了 6 场直播"
    assert report.submitted_at is not None
    assert org.query(WeeklyReport).count() == 1


def test_employee_repeat_submit_is_idempotent(org):
    from backend.app.routes.feishu_bot import _handle_weekly_report_action

    first = _run(
        _handle_weekly_report_action(
            org,
            FakeClient(),
            _action(
                feishu_card.ACTION_WEEKLY_REPORT_TEXT_SUBMIT,
                value={"week_key": "2026-W50", "report_type": "employee"},
                form_value={"done": "第一次", "next": "继续"},
            ),
        )
    )
    second = _run(
        _handle_weekly_report_action(
            org,
            FakeClient(),
            _action(
                feishu_card.ACTION_WEEKLY_REPORT_TEXT_SUBMIT,
                value={"week_key": "2026-W50", "report_type": "employee"},
                form_value={"done": "改一下", "next": "继续"},
            ),
        )
    )

    assert first["code"] == 0 and second["code"] == 0
    assert second["message"] == "周报已处理"
    reports = org.query(WeeklyReport).all()
    assert len(reports) == 1
    assert reports[0].status == weekly_report_store.STATUS_SUBMITTED
    assert reports[0].text_content["done"] == "改一下"


def test_employee_cannot_submit_for_other_department_or_person(org):
    """卡片里的 department_id / employee_id 一律不可信，以点击者为准。"""
    from backend.app.routes.feishu_bot import _handle_weekly_report_action

    _run(
        _handle_weekly_report_action(
            org,
            FakeClient(),
            _action(
                feishu_card.ACTION_WEEKLY_REPORT_TEXT_SUBMIT,
                open_id="ou_staff",
                value={
                    "week_key": "2026-W50",
                    "report_type": "employee",
                    "department_id": "D_KEFU",
                    "employee_id": "E_MGR",
                },
                form_value={"done": "伪造部门", "next": "继续"},
            ),
        )
    )

    report = weekly_report_store.find_report(
        org, "D_ZHIBO", "2026-W50", "E_STAFF", report_type=REPORT_TYPE_EMPLOYEE
    )
    assert report is not None
    assert report.reporter_id == "E_STAFF"
    assert report.department_id == "D_ZHIBO"
    assert (
        weekly_report_store.find_report(
            org, "D_KEFU", "2026-W50", "E_MGR", report_type=REPORT_TYPE_EMPLOYEE
        )
        is None
    )


def test_leader_clicking_employee_entry_gets_explicit_hint(org):
    from backend.app.routes.feishu_bot import _handle_weekly_report_action

    client = FakeClient()
    result = _run(
        _handle_weekly_report_action(
            org,
            client,
            _action(
                feishu_card.ACTION_WEEKLY_REPORT_TEXT_FORM,
                open_id="ou_leader",
                value={"week_key": "2026-W50", "report_type": "employee"},
            ),
        )
    )

    assert result["code"] == 0
    text = _card_text(client.cards[-1]["card"])
    assert "部门负责人" in text or "主管端" in text
    assert org.query(WeeklyReport).count() == 0


# ===========================================================================
# 3. 未发布模板
# ===========================================================================


def test_unpublished_employee_template_returns_error_card(org):
    from backend.app.routes.feishu_bot import _handle_weekly_report_action

    client = FakeClient()
    result = _run(
        _handle_weekly_report_action(
            org,
            client,
            _action(
                feishu_card.ACTION_WEEKLY_REPORT_TEXT_SUBMIT,
                open_id="ou_kefu",
                value={"week_key": "2026-W50", "report_type": "employee"},
                form_value={"done": "客服排班", "next": "继续"},
            ),
        )
    )

    assert result == {"code": 0, "message": "周报未提交"}
    text = _card_text(client.cards[-1]["card"])
    assert "发布" in text
    assert org.query(WeeklyReport).count() == 0


def test_unpublished_employee_template_text_form_falls_back_to_default_sections(org):
    from backend.app.routes.feishu_bot import _handle_weekly_report_action

    client = FakeClient()
    _run(
        _handle_weekly_report_action(
            org,
            client,
            _action(
                feishu_card.ACTION_WEEKLY_REPORT_TEXT_FORM,
                open_id="ou_kefu",
                value={"week_key": "2026-W50", "report_type": "employee"},
            ),
        )
    )

    text = _card_text(client.cards[-1]["card"])
    for title in ("本周完成", "关键数据", "下周计划", "问题与需要支持"):
        assert title in text


# ===========================================================================
# 4. 表格版（卡片内表单 / 在线表格）
# ===========================================================================


def test_employee_table_form_submit_saves_employee_report(org):
    from backend.app.routes.feishu_bot import _handle_weekly_report_action

    result = _run(
        _handle_weekly_report_action(
            org,
            FakeClient(),
            _action(
                feishu_card.ACTION_WEEKLY_REPORT_SHEET_FORM_SUBMIT,
                value={"week_key": "2026-W50", "report_type": "employee"},
                form_value={
                    "m__mk_gmv": "92",
                    "r1_title": "双十二预热",
                    "r1_progress": "开了 6 场",
                    "r1_completion": "80%",
                    "r1_ex0": "抖音",
                },
            ),
        )
    )

    assert result["code"] == 0
    report = weekly_report_store.find_report(
        org, "D_ZHIBO", "2026-W50", "E_STAFF", report_type=REPORT_TYPE_EMPLOYEE
    )
    assert report is not None
    assert report.form_type == weekly_report_store.FORM_SHEET
    assert report.status == weekly_report_store.STATUS_SUBMITTED
    values = weekly_report_store.load_metric_values(org, report.id)
    assert values[0]["actual"] == "92"
    items = weekly_report_store.load_items(org, report.id)
    assert items[0]["title"] == "双十二预热"
    assert items[0]["completion"] == "80"
    assert items[0]["extra"] == {"渠道": "抖音"}


def test_employee_sheet_report_creates_employee_sheet_and_submits(org):
    from backend.app.routes.feishu_bot import _handle_weekly_report_action

    sheets = FakeSheets(
        values=[
            [
                "工作事项",
                "负责人",
                "计划完成日",
                "本周进展/结果",
                "完成度",
                "交付物/证据",
                "下周计划",
                "风险/需协调",
                "渠道",
            ],
            ["直播复盘", "直播专员", "12-12", "完成", "100", "", "", "", "抖音"],
            ["本周关键数据"],
            ["指标", "周目标", "单位", "本周实际", "环比", "说明"],
            ["GMV", "100", "万", "95", "", ""],
        ]
    )
    client = FakeClient(sheets=sheets)
    start = _run(
        _handle_weekly_report_action(
            org,
            client,
            _action(
                feishu_card.ACTION_WEEKLY_REPORT_SHEET_START,
                value={"week_key": "2026-W50", "report_type": "employee"},
            ),
        )
    )
    assert start["code"] == 0
    assert sheets.created == ["直播专员-员工周报-2026-W50"]
    assert sheets.shared == [LINK_SHARE_TENANT_EDITABLE]

    done = _run(
        _handle_weekly_report_action(
            org,
            client,
            _action(
                feishu_card.ACTION_WEEKLY_REPORT_SHEET_DONE,
                value={"week_key": "2026-W50", "report_type": "employee"},
            ),
        )
    )
    assert done["code"] == 0
    report = weekly_report_store.find_report(
        org, "D_ZHIBO", "2026-W50", "E_STAFF", report_type=REPORT_TYPE_EMPLOYEE
    )
    assert report is not None
    assert report.status == weekly_report_store.STATUS_SUBMITTED
    assert weekly_report_store.load_metric_values(org, report.id)[0]["actual"] == "95"


# ===========================================================================
# 5. 提醒卡入口
# ===========================================================================


def test_reminder_start_action_opens_employee_choice_card(org):
    from backend.app.routes.feishu_bot import _handle_weekly_report_action

    client = FakeClient()
    result = _run(
        _handle_weekly_report_action(
            org,
            client,
            _action(
                feishu_card.ACTION_WEEKLY_REPORT_REMINDER_START,
                open_id="ou_staff",
                value={"week_key": "2026-W50"},
            ),
        )
    )

    assert result["code"] == 0
    card = client.cards[-1]["card"]
    assert "员工周报" in _card_text(card)
    assert {v.get("report_type") for v in _values(card) if "week_key" in v} == {
        "employee"
    }


def test_reminder_start_action_for_leader_opens_department_card(org):
    from backend.app.routes.feishu_bot import _handle_weekly_report_action

    client = FakeClient()
    _run(
        _handle_weekly_report_action(
            org,
            client,
            _action(
                feishu_card.ACTION_WEEKLY_REPORT_REMINDER_START,
                open_id="ou_leader",
                value={"week_key": "2026-W50"},
            ),
        )
    )

    card = client.cards[-1]["card"]
    assert "员工周报" not in _card_text(card)
    assert {v.get("report_type") for v in _values(card) if "week_key" in v} == {
        "department"
    }


# ===========================================================================
# 6. 服务层资格 / 模板
# ===========================================================================


def test_employee_config_uses_published_employee_template(org):
    config = weekly.employee_config(org, org.get(Employee, "E_STAFF"))

    assert config["published"] is True
    assert config["departmentName"] == "直播部"
    keys = [f["key"] for f in config["fields"]]
    # 通用四段会被合并进来；部门模板的三段必须都在
    assert {"done", "next", "metrics"} <= set(keys)
    assert [m["metricKey"] for m in config["metrics"]] == ["mk_gmv"]


def test_is_employee_reporter_matches_eligibility_service(org):
    assert weekly.is_employee_reporter(org, org.get(Employee, "E_STAFF")) is True
    assert weekly.is_employee_reporter(org, org.get(Employee, "E_MGR")) is True
    for employee_id in ("E_LEADER", "E_HR"):
        assert (
            weekly.is_employee_reporter(org, org.get(Employee, employee_id)) is False
        )


def test_employee_sheet_title_includes_name_and_week(org):
    sheets = FakeSheets()
    weekly.create_employee_sheet_report(
        org,
        employee=org.get(Employee, "E_STAFF"),
        week_key="2026-W50",
        sheets=sheets,
    )

    assert sheets.created == ["直播专员-员工周报-2026-W50"]
    report = weekly_report_store.find_report(
        org, "D_ZHIBO", "2026-W50", "E_STAFF", report_type=REPORT_TYPE_EMPLOYEE
    )
    assert report is not None
    assert report.status == weekly_report_store.STATUS_DRAFT
    assert report.sheet_token == "sht_employee"
    assert isinstance(report.created_at, datetime)


# ===========================================================================
# 6. 日志脱敏（sheet 创建 / 读取失败）
# ===========================================================================


class _NoTokenSheets(FakeSheets):
    """飞书建表成功却没回 spreadsheet_token。"""

    def create_spreadsheet(self, title: str, *, folder_token: str | None = None) -> dict:
        self.created.append(title)
        return {"url": "https://example.feishu.cn/sheets/sht_should_not_leak"}


class _BrokenReadSheets(FakeSheets):
    def read_values(self, spreadsheet_token: str, range_: str) -> list[list[str]]:
        raise RuntimeError("read boom")


def test_sheet_create_failure_logs_week_and_error_without_pii(org, caplog):
    employee = org.get(Employee, "E_STAFF")
    sheets = _NoTokenSheets()

    with caplog.at_level(
        logging.WARNING, logger="backend.app.services.feishu_weekly_report"
    ):
        with pytest.raises(weekly.WeeklyReportFeishuError):
            weekly.create_employee_sheet_report(
                org,
                employee=employee,
                week_key="2026-W50",
                sheets=sheets,
            )

    text = caplog.text
    assert "week=2026-W50" in text
    assert "error=missing_spreadsheet_token" in text
    assert "sht_should_not_leak" not in text
    assert "直播专员" not in text
    assert "ou_staff" not in text
    assert "本周完成了直播复盘" not in text


def test_sheet_read_failure_logs_week_and_error_without_token_or_pii(org, caplog):
    employee = org.get(Employee, "E_STAFF")
    weekly.create_employee_sheet_report(
        org,
        employee=employee,
        week_key="2026-W50",
        sheets=FakeSheets(),
    )
    # 换成可识别的哨兵 token，确保日志里绝不会出现它
    report = weekly_report_store.find_report(
        org, "D_ZHIBO", "2026-W50", "E_STAFF", report_type=REPORT_TYPE_EMPLOYEE
    )
    assert report is not None
    report.sheet_token = "sht_secret_test_token"
    org.commit()

    with caplog.at_level(
        logging.WARNING, logger="backend.app.services.feishu_weekly_report"
    ):
        with pytest.raises(weekly.WeeklyReportFeishuError):
            weekly.submit_employee_sheet_report(
                org,
                employee=employee,
                week_key="2026-W50",
                form_value={},
                sheets=_BrokenReadSheets(),
            )

    text = caplog.text
    assert "week=2026-W50" in text
    assert "error=RuntimeError" in text
    assert "sht_secret_test_token" not in text
    assert "直播专员" not in text
    assert "ou_staff" not in text
    assert "本周完成了直播复盘" not in text


# ===========================================================================
# 7. 提交入口的资格纵深防御
# ===========================================================================


def test_employee_submit_entries_reject_ineligible_at_entry(org):
    """资格变更后的旧卡片回调：三个提交入口都在入口处拒绝，不落库。"""
    leader = org.get(Employee, "E_LEADER")
    with pytest.raises(weekly.WeeklyReportFeishuError):
        weekly.submit_employee_text_report(
            org,
            employee=leader,
            week_key="2026-W50",
            form_value={"done": "越权", "next": "越权"},
        )
    with pytest.raises(weekly.WeeklyReportFeishuError):
        weekly.submit_employee_sheet_report(
            org,
            employee=leader,
            week_key="2026-W50",
            form_value={},
            sheets=FakeSheets(),
        )
    with pytest.raises(weekly.WeeklyReportFeishuError):
        weekly.submit_employee_table_form(
            org,
            employee=leader,
            week_key="2026-W50",
            form_value={},
        )

    assert org.query(WeeklyReport).count() == 0
