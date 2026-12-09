"""飞书端周报测试（2026-12-09）。

覆盖
----
1. 卡片 —— 选形式卡（文字/表格两个按钮）、文字表单卡（字段来自配置）、表格卡
2. 意图 —— 「周报」识别为写操作，不被绩效问答抢走
3. 表格 —— 按模板铺表；解析按表头定位列、认不出的指标不猜
4. 服务 —— 文字汇报提交存档；表格汇报读表存档；非主管 / 未发布模板被拦
5. 回调 —— 点击者身份决定归属（转发的卡点了也写不到别人部门）
"""

from __future__ import annotations

import asyncio
from datetime import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.domain.models import Base, Department, Employee, FeishuIdentity
from backend.app.domain.weekly_report_models import (
    WeeklyReport,
    WeeklyReportConfigVersion,
    WeeklyReportItem,
    WeeklyReportMetricValue,
)
from backend.app.services import feishu_card, feishu_intent, weekly_report_store
from backend.app.services import feishu_weekly_report as weekly
from backend.app.services.feishu_sheets import LINK_SHARE_TENANT_EDITABLE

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


def _published_payload() -> dict:
    return {
        "enabled": True,
        "textSections": [
            {
                "key": "done",
                "title": "本周完成",
                "placeholder": "一行一件",
                "required": True,
            },
            {"key": "next", "title": "下周计划", "placeholder": "", "required": False},
        ],
        "fields": [
            {
                "key": "done",
                "title": "本周完成",
                "type": "text",
                "required": True,
                "options": [],
                "sortOrder": 0,
            },
            {
                "key": "level",
                "title": "本周复盘等级",
                "type": "select",
                "required": True,
                "options": ["优秀", "良好", "一般"],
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
        ],
        "metrics": [
            {
                "metricKey": "mk_gmv",
                "name": "GMV",
                "target": "100",
                "unit": "万",
                "sortOrder": 0,
                "active": True,
            },
            {
                "metricKey": "mk_online",
                "name": "场均在线",
                "target": "500",
                "unit": "人",
                "sortOrder": 1,
                "active": True,
            },
        ],
        "extraColumns": ["渠道"],
    }


@pytest.fixture()
def org(db):
    db.add(Department(id="D_KEFU", name="客服部", active=True))
    db.add(Department(id="D_ZHIBO", name="直播部", active=True))
    db.add_all(
        [
            Employee(
                id="E_LEADER",
                name="邓时林",
                department_id="D_ZHIBO",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_STAFF",
                name="普通员工",
                department_id="D_ZHIBO",
                employment_status="active",
                account_status="enabled",
            ),
        ]
    )
    db.flush()
    db.get(Department, "D_ZHIBO").leader_id = "E_LEADER"
    db.add(
        FeishuIdentity(
            id="FID_1",
            employee_id="E_LEADER",
            identity_type="open_id",
            identity_value="ou_leader",
            active=True,
        )
    )
    db.add(
        FeishuIdentity(
            id="FID_2",
            employee_id="E_STAFF",
            identity_type="open_id",
            identity_value="ou_staff",
            active=True,
        )
    )
    db.commit()
    return db


def _publish(db, department_id: str = "D_ZHIBO", version: int = 1) -> None:
    db.add(
        WeeklyReportConfigVersion(
            department_id=department_id,
            version=version,
            payload=_published_payload(),
            published_at=datetime.now(),
        )
    )
    db.commit()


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
            "spreadsheet_token": "sht_test",
            "url": "https://example.feishu.cn/sheets/sht_test",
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
    def __init__(self) -> None:
        self.cards: list[dict] = []

    def send_card_message(self, receive_id, card, receive_id_type="open_id"):
        self.cards.append({"receive_id": receive_id, "card": card})
        return {}


# ===========================================================================
# 1. 卡片
# ===========================================================================


def test_choice_card_offers_both_forms():
    """选形式卡必须**两种形式都给**（用户 2026-12-09 关键口径）。"""
    card = feishu_card.build_weekly_report_choice_card(
        week_key="2026-W50", department_name="直播部"
    )
    text = str(card)
    assert "文字汇报" in text
    assert "表格汇报" in text
    assert feishu_card.ACTION_WEEKLY_REPORT_TEXT_FORM in text
    # 表格汇报是**卡片内表单**（用户 2026-12-09：主管不用点链接，直接在聊天里填）
    assert feishu_card.ACTION_WEEKLY_REPORT_SHEET_FORM in text
    assert "不用跳出去" in text


def test_text_form_card_built_from_config_fields():
    """文字表单卡按**后台配置的字段**生成，指标表格字段不在表单里。"""
    card = feishu_card.build_weekly_report_text_form_card(
        week_key="2026-W50",
        department_name="直播部",
        fields=_published_payload()["fields"],
    )
    inputs = [
        element
        for element in card["body"]["elements"][1]["elements"]
        if element.get("tag") == "input"
    ]
    names = [item["name"] for item in inputs]
    assert names == ["done", "level"]  # metric_table 被排除
    assert inputs[0]["required"] is True
    assert inputs[0]["input_type"] == "multiline_text"
    # 单选没有下拉控件 —— 候选值写进 placeholder
    assert "优秀" in inputs[1]["placeholder"]["content"]
    submit = card["body"]["elements"][1]["elements"][-1]
    assert submit["form_action_type"] == "submit"
    assert submit["value"]["action"] == feishu_card.ACTION_WEEKLY_REPORT_TEXT_SUBMIT


def test_sheet_card_has_link_and_done_button():
    card = feishu_card.build_weekly_report_sheet_card(
        week_key="2026-W50",
        department_name="直播部",
        sheet_url="https://example.feishu.cn/sheets/sht_test",
    )
    text = str(card)
    assert "https://example.feishu.cn/sheets/sht_test" in text
    assert "我填完了" in text
    assert feishu_card.ACTION_WEEKLY_REPORT_SHEET_DONE in text


# ===========================================================================
# 2. 意图
# ===========================================================================


@pytest.mark.parametrize("text", ["周报", "我要交周报", "填周报", "写周报"])
def test_weekly_report_intent(text):
    assert feishu_intent.detect_intent(text) == feishu_intent.INTENT_WEEKLY_REPORT


def test_weekly_report_intent_does_not_hijack_plan():
    assert feishu_intent.detect_intent("填月计划") == feishu_intent.INTENT_MONTH_PLAN


# ===========================================================================
# 3. 表格铺表与解析
# ===========================================================================


def _config() -> dict:
    payload = _published_payload()
    cfg = dict(payload)
    cfg["published"] = True
    return cfg


def test_build_sheet_rows_uses_department_template():
    config = _config()
    rows = weekly.build_sheet_rows(
        config,
        department_name="直播部",
        reporter_name="邓时林",
        week_key="2026-W50",
    )
    header = rows[2]
    assert header[0] == "工作事项"
    assert header[-1] == "渠道"  # 部门额外列
    assert all(len(row) == len(header) for row in rows)  # 矩形（飞书写入要求）
    assert any(row[0] == "本周关键数据" for row in rows)
    metric_names = [row[0] for row in rows if row and row[0] in ("GMV", "场均在线")]
    assert metric_names == ["GMV", "场均在线"]


def test_parse_sheet_values_by_header_text():
    """按表头文字定位列 —— 主管插行挪行也能解析。"""
    values = [
        ["部门", "直播部", "汇报人", "邓时林", "周期", "2026-W50"],
        [],
        ["工作事项", "负责人", "计划完成日", "本周进展/结果", "完成度", "交付物/证据", "下周计划", "风险/需协调", "渠道"],
        ["双十二预热", "邓时林", "12-12", "开了 6 场", "80", "链接", "3 场专场", "缺主播", "抖音"],
        [],
        ["本周关键数据"],
        ["指标", "周目标", "单位", "本周实际", "环比", "说明"],
        ["GMV", "100", "万", "92", "+8%", ""],
        ["场均在线", "500", "人", "", "", ""],
        ["未配置指标", "", "", "123", "", ""],
    ]
    metrics, items = weekly.parse_sheet_values(values, _config())
    assert len(items) == 1
    assert items[0]["title"] == "双十二预热"
    assert items[0]["progress"] == "开了 6 场"
    assert items[0]["risk"] == "缺主播"
    assert items[0]["extra"] == {"渠道": "抖音"}
    # 认不出的指标名直接跳过，不猜
    assert [m["metricKey"] for m in metrics] == ["mk_gmv", "mk_online"]
    assert metrics[0]["actual"] == "92"
    assert metrics[1]["actual"] == ""


# ===========================================================================
# 4. 服务
# ===========================================================================


def test_leader_department_only_for_leader(org):
    assert weekly.leader_department(org, org.get(Employee, "E_LEADER")).id == "D_ZHIBO"
    with pytest.raises(weekly.WeeklyReportFeishuError):
        weekly.require_leader_department(org, org.get(Employee, "E_STAFF"))


def test_text_submit_saves_report(org):
    _publish(org)
    leader = org.get(Employee, "E_LEADER")
    report = weekly.submit_text_report(
        org,
        employee=leader,
        week_key="2026-W50",
        form_value={"done": "双十二预热 6 场全部开播", "next": "3 场品牌专场", "level": "优秀"},
    )
    assert report.status == "SUBMITTED"
    assert report.form_type == "text"
    assert report.text_content["done"] == "双十二预热 6 场全部开播"
    assert report.submitted_at is not None


def test_text_submit_rejects_missing_required(org):
    _publish(org)
    leader = org.get(Employee, "E_LEADER")
    with pytest.raises(weekly.WeeklyReportFeishuError) as exc:
        weekly.submit_text_report(
            org,
            employee=leader,
            week_key="2026-W50",
            form_value={"level": "优秀"},
        )
    assert "本周完成" in str(exc.value)


def test_text_submit_rejects_value_outside_options(org):
    _publish(org)
    leader = org.get(Employee, "E_LEADER")
    with pytest.raises(weekly.WeeklyReportFeishuError) as exc:
        weekly.submit_text_report(
            org,
            employee=leader,
            week_key="2026-W50",
            form_value={"done": "做了点事", "next": "继续", "level": "超级棒"},
        )
    assert "选项" in str(exc.value)


def test_submit_blocked_until_config_published(org):
    leader = org.get(Employee, "E_LEADER")
    with pytest.raises(weekly.WeeklyReportFeishuError) as exc:
        weekly.submit_text_report(
            org,
            employee=leader,
            week_key="2026-W50",
            form_value={"done": "内容"},
        )
    assert "发布" in str(exc.value)


def test_create_sheet_report_writes_template_and_shares(org):
    _publish(org)
    leader = org.get(Employee, "E_LEADER")
    sheets = FakeSheets()
    info = weekly.create_sheet_report(
        org, employee=leader, week_key="2026-W50", sheets=sheets
    )
    assert info["spreadsheet_token"] == "sht_test"
    assert sheets.created == ["直播部-周报-2026-W50"]
    assert sheets.shared == [LINK_SHARE_TENANT_EDITABLE]
    assert sheets.written is not None
    range_, rows = sheets.written
    assert range_.startswith("sheet1!A1:")
    assert rows[2][0] == "工作事项"
    report = org.query(WeeklyReport).first()
    assert report.sheet_token == "sht_test"
    assert report.status == "DRAFT"

    # 再点一次复用同一张表，不再新建
    again = weekly.create_sheet_report(
        org, employee=leader, week_key="2026-W50", sheets=sheets
    )
    assert again["reused"] is True
    assert len(sheets.created) == 1


def test_submit_sheet_report_reads_and_saves(org):
    _publish(org)
    leader = org.get(Employee, "E_LEADER")
    weekly.create_sheet_report(
        org, employee=leader, week_key="2026-W50", sheets=FakeSheets()
    )
    values = [
        ["工作事项", "负责人", "计划完成日", "本周进展/结果", "完成度", "交付物/证据", "下周计划", "风险/需协调", "渠道"],
        ["双十二预热", "邓时林", "12-12", "开了 6 场", "80", "", "3 场专场", "", "抖音"],
        ["本周关键数据"],
        ["指标", "周目标", "单位", "本周实际", "环比", "说明"],
        ["GMV", "100", "万", "92", "+8%", ""],
    ]
    report = weekly.submit_sheet_report(
        org,
        employee=leader,
        week_key="2026-W50",
        sheets=FakeSheets(values=values),
    )
    assert report.status == "SUBMITTED"
    assert report.form_type == "sheet"
    metric = org.query(WeeklyReportMetricValue).first()
    assert metric.metric_name == "GMV"
    assert metric.actual == "92"
    assert metric.target == "100"
    item = org.query(WeeklyReportItem).first()
    assert item.title == "双十二预热"
    assert item.extra == {"渠道": "抖音"}


def test_submit_sheet_report_requires_metric_and_item(org):
    _publish(org)
    leader = org.get(Employee, "E_LEADER")
    weekly.create_sheet_report(
        org, employee=leader, week_key="2026-W50", sheets=FakeSheets()
    )
    with pytest.raises(weekly.WeeklyReportFeishuError) as exc:
        weekly.submit_sheet_report(
            org,
            employee=leader,
            week_key="2026-W50",
            sheets=FakeSheets(values=[["本周关键数据"], ["指标", "本周实际"]]),
        )
    assert "表格版至少" in str(exc.value)


def test_switching_form_keeps_sheet_data(org):
    """先表格后文字：文字提交后表格版填过的指标值还在（不互相覆盖）。"""
    _publish(org)
    leader = org.get(Employee, "E_LEADER")
    weekly.create_sheet_report(
        org, employee=leader, week_key="2026-W50", sheets=FakeSheets()
    )
    values = [
        ["工作事项", "负责人", "计划完成日", "本周进展/结果", "完成度", "交付物/证据", "下周计划", "风险/需协调", "渠道"],
        ["双十二预热", "", "", "开了 6 场", "", "", "", "", ""],
        ["本周关键数据"],
        ["指标", "周目标", "单位", "本周实际", "环比", "说明"],
        ["GMV", "100", "万", "92", "", ""],
    ]
    weekly.submit_sheet_report(
        org, employee=leader, week_key="2026-W50", sheets=FakeSheets(values=values)
    )
    report = weekly.submit_text_report(
        org,
        employee=leader,
        week_key="2026-W50",
        form_value={"done": "改成文字交", "next": "继续", "level": "良好"},
    )
    assert report.form_type == "text"
    assert org.query(WeeklyReportMetricValue).count() == 1
    assert org.query(WeeklyReportItem).count() == 1


# ===========================================================================
# 5. 卡片回调（归属校验 = 点击者身份）
# ===========================================================================


def _run(coro):
    return asyncio.run(coro)


def test_card_action_uses_clicker_identity(org):
    """转发给别人点了 → 用点击者的身份判定，普通员工被拦。"""
    from backend.app.routes.feishu_bot import _handle_weekly_report_action

    _publish(org)
    client = FakeClient()
    result = _run(
        _handle_weekly_report_action(
            org,
            client,
            {
                "action": feishu_card.ACTION_WEEKLY_REPORT_TEXT_FORM,
                "value": {"week_key": "2026-W50"},
                "form_value": {},
                "open_id": "ou_staff",
                "user_id": "",
            },
        )
    )
    assert result["code"] == 0
    assert "只给" in str(client.cards[-1]["card"]) or "部门主管" in str(
        client.cards[-1]["card"]
    )


def test_card_action_text_form_for_leader(org):
    from backend.app.routes.feishu_bot import _handle_weekly_report_action

    _publish(org)
    client = FakeClient()
    _run(
        _handle_weekly_report_action(
            org,
            client,
            {
                "action": feishu_card.ACTION_WEEKLY_REPORT_TEXT_FORM,
                "value": {"week_key": "2026-W50"},
                "form_value": {},
                "open_id": "ou_leader",
                "user_id": "",
            },
        )
    )
    card = client.cards[-1]["card"]
    assert "文字周报" in str(card["header"]["title"]["content"])
    assert "本周完成" in str(card)


def test_card_action_text_submit_saves(org):
    from backend.app.routes.feishu_bot import _handle_weekly_report_action

    _publish(org)
    client = FakeClient()
    result = _run(
        _handle_weekly_report_action(
            org,
            client,
            {
                "action": feishu_card.ACTION_WEEKLY_REPORT_TEXT_SUBMIT,
                "value": {"week_key": "2026-W50"},
                "form_value": {"done": "开了 6 场", "next": "3 场专场", "level": "优秀"},
                "open_id": "ou_leader",
                "user_id": "",
            },
        )
    )
    assert result["message"] == "周报已处理"
    assert "周报已提交" in str(client.cards[-1]["card"])
    report = org.query(WeeklyReport).one()
    assert report.status == "SUBMITTED"


# ===========================================================================
# 6. 一人负责多个部门 —— 必须先选部门，不许猜
# ===========================================================================


def _add_second_department(db) -> None:
    db.add(Department(id="D_AFTERSALE", name="售后小组", active=True))
    db.flush()
    db.get(Department, "D_AFTERSALE").leader_id = "E_LEADER"
    db.commit()


def test_multi_department_leader_gets_department_card(org):
    from backend.app.routes import feishu_bot

    _add_second_department(org)
    client = FakeClient()
    feishu_bot._handle_weekly_report_chat(
        org, client, open_id="ou_leader", user_id="", week_key="2026-W50"
    )
    card = str(client.cards[-1]["card"])
    assert "售后小组" in card
    assert "直播部" in card
    assert feishu_card.ACTION_WEEKLY_REPORT_PICK_DEPT in card


def test_require_department_refuses_to_guess(org):
    _add_second_department(org)
    leader = org.get(Employee, "E_LEADER")
    with pytest.raises(weekly.WeeklyReportFeishuError) as exc:
        weekly.require_leader_department(org, leader)
    assert "售后小组" in str(exc.value) and "直播部" in str(exc.value)

    picked = weekly.require_leader_department(org, leader, "D_AFTERSALE")
    assert picked.id == "D_AFTERSALE"


def test_require_department_rejects_foreign_department(org):
    _add_second_department(org)
    leader = org.get(Employee, "E_LEADER")
    with pytest.raises(weekly.WeeklyReportFeishuError):
        weekly.require_leader_department(org, leader, "D_KEFU")


def test_pick_department_returns_choice_card(org):
    from backend.app.routes.feishu_bot import _handle_weekly_report_action

    _add_second_department(org)
    _publish(org, department_id="D_AFTERSALE")
    client = FakeClient()
    _run(
        _handle_weekly_report_action(
            org,
            client,
            {
                "action": feishu_card.ACTION_WEEKLY_REPORT_PICK_DEPT,
                "value": {"week_key": "2026-W50", "department_id": "D_AFTERSALE"},
                "form_value": {},
                "open_id": "ou_leader",
                "user_id": "",
            },
        )
    )
    card = str(client.cards[-1]["card"])
    assert "售后小组" in card
    assert feishu_card.ACTION_WEEKLY_REPORT_SHEET_FORM in card



# ===========================================================================
# 7. 表格汇报「卡片内表单」—— 主管不用点链接，聊天里直接填
#     （用户 2026-12-09：「希望主管不用点链接，在卡片或聊天里就能填」）
# ===========================================================================


@pytest.fixture()
def table_config(org):
    """已发布配置（直播部）—— 表格表单的输入源。"""
    _publish(org)
    return weekly.load_config(org, org.get(Department, "D_ZHIBO"))


def test_table_form_card_builds_inputs_from_config(table_config):
    """指标行来自已发布配置；事项行 = 5 件 × (事项/进展/完成度/风险 + 额外列)。"""
    config = table_config
    card = feishu_card.build_weekly_report_table_form_card(
        week_key="2026-W50", department_name="直播部", config=config
    )
    text = str(card)
    form = [
        element
        for element in card["body"]["elements"]
        if element.get("tag") == "form"
    ][0]
    names = [element.get("name") for element in form["elements"] if element.get("name")]
    assert "m__mk_gmv" in names and "m__mk_online" in names
    assert "r1_title" in names and "r1_progress" in names
    assert "r1_completion" in names and "r1_risk" in names
    # 部门额外列「渠道」进第 1 行
    assert "r1_ex0" in names
    rows = feishu_card.WEEKLY_TABLE_FORM_ROWS
    assert f"r{rows}_title" in names and f"r{rows + 1}_title" not in names
    # 提交按钮在 form 里，且是表单提交类型
    submit = [element for element in form["elements"] if element.get("name") == "weekly_table_submit_btn"][0]
    assert submit["form_action_type"] == "submit"
    assert feishu_card.ACTION_WEEKLY_REPORT_SHEET_FORM_SUBMIT in str(submit)
    # 「指标表格」字段（属于文字版）不能混进表格表单
    assert "metric_table" not in text


def test_table_form_payload_maps_rows_and_extra_columns(table_config):
    config = table_config
    form_value = {
        "m__mk_gmv": "120",
        "m__mk_online": "",
        "r1_title": "双十二预热",
        "r1_progress": "开了 6 场，全部按时",
        "r1_completion": "90%",
        "r1_risk": "缺主播",
        "r1_ex0": "抖音",
        "r2_title": "",
        "r2_progress": "",
        "r2_completion": "",
        "r2_risk": "",
    }
    metrics, items = weekly.table_form_payload(config, form_value)
    assert metrics == [{"metric_key": "mk_gmv", "actual": "120"}]
    assert len(items) == 1
    assert items[0]["title"] == "双十二预热"
    assert items[0]["completion"] == "90%"
    assert items[0]["extra"] == {"渠道": "抖音"}


def test_table_form_payload_rejects_empty_submission(table_config):
    config = table_config
    metrics, items = weekly.table_form_payload(config, {"r1_title": ""})
    with pytest.raises(weekly_report_store.WeeklyReportValidationError) as exc:
        weekly_report_store.validate_sheet_submission(metrics, items)
    assert "指标" in str(exc.value)


def test_card_action_sheet_form_returns_table_card(org):
    from backend.app.routes.feishu_bot import _handle_weekly_report_action

    _publish(org)
    client = FakeClient()
    _run(
        _handle_weekly_report_action(
            org,
            client,
            {
                "action": feishu_card.ACTION_WEEKLY_REPORT_SHEET_FORM,
                "value": {"week_key": "2026-W50"},
                "form_value": {},
                "open_id": "ou_leader",
                "user_id": "",
            },
        )
    )
    card = str(client.cards[-1]["card"])
    assert "表格周报" in card
    assert "r1_title" in card


def test_card_action_sheet_form_submit_saves(org):
    from backend.app.routes.feishu_bot import _handle_weekly_report_action

    _publish(org)
    client = FakeClient()
    result = _run(
        _handle_weekly_report_action(
            org,
            client,
            {
                "action": feishu_card.ACTION_WEEKLY_REPORT_SHEET_FORM_SUBMIT,
                "value": {"week_key": "2026-W50"},
                "form_value": {
                    "m__mk_gmv": "120",
                    "r1_title": "双十二预热",
                    "r1_progress": "开了 6 场",
                    "r1_completion": "90%",
                    "r1_ex0": "抖音",
                },
                "open_id": "ou_leader",
                "user_id": "",
            },
        )
    )
    assert result["message"] == "周报已处理"
    assert "周报已提交" in str(client.cards[-1]["card"])
    report = org.query(WeeklyReport).one()
    assert report.form_type == "sheet"
    assert report.status == "SUBMITTED"
    values = org.query(WeeklyReportMetricValue).all()
    assert [(row.metric_key, row.actual) for row in values] == [("mk_gmv", "120")]
    item = org.query(WeeklyReportItem).one()
    assert item.title == "双十二预热"
    assert item.completion == "90"
    assert item.extra == {"渠道": "抖音"}


def test_card_action_sheet_form_submit_rejects_incomplete(org):
    from backend.app.routes.feishu_bot import _handle_weekly_report_action

    _publish(org)
    client = FakeClient()
    _run(
        _handle_weekly_report_action(
            org,
            client,
            {
                "action": feishu_card.ACTION_WEEKLY_REPORT_SHEET_FORM_SUBMIT,
                "value": {"week_key": "2026-W50"},
                "form_value": {"r1_title": "只有事项没有指标"},
                "open_id": "ou_leader",
                "user_id": "",
            },
        )
    )
    assert "指标" in str(client.cards[-1]["card"])
    assert org.query(WeeklyReport).count() == 0
