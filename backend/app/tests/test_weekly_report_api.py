"""周报填报 API 测试（2026-12-09）。

覆盖
----
1. 主管端首屏 —— 部门配置（只下发启用指标）+ 本周已有周报
2. 草稿 —— 不校验、可反复保存；指标口径快照
3. 提交 —— 文字版至少一条「本周完成」；表格版至少一个指标 + 一行事项
4. 权限 —— 非主管 403；汇总 HR 看全部、主管只看本部门
5. 汇总 —— 已交/未交、需协调事项聚合
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.domain.models import (
    Base,
    Department,
    Employee,
    HrDepartmentConfig,
)
from backend.app.domain.weekly_report_models import (
    WeeklyReport,
    WeeklyReportItem,
    WeeklyReportMetric,
)

PREFIX = "/v1/weekly-reports"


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
                id="E_KEFU_LEADER",
                name="客服主管",
                department_id="D_KEFU",
                employment_status="active",
                account_status="enabled",
            ),
            Employee(
                id="E_ZHIBO_LEADER",
                name="直播主管",
                department_id="D_ZHIBO",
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
    db.get(Department, "D_KEFU").leader_id = "E_KEFU_LEADER"
    db.get(Department, "D_ZHIBO").leader_id = "E_ZHIBO_LEADER"
    db.get(Department, "D_HR").leader_id = "E_HR"
    db.add(HrDepartmentConfig(department_id="D_HR", active=True))
    db.add_all(
        [
            WeeklyReportMetric(
                department_id="D_KEFU",
                metric_key="mk_response",
                name="平均响应时长",
                target="80",
                unit="秒",
                sort_order=0,
                active=True,
            ),
            WeeklyReportMetric(
                department_id="D_KEFU",
                metric_key="mk_satisfaction",
                name="满意度",
                target="95",
                unit="%",
                sort_order=1,
                active=True,
            ),
        ]
    )
    # 主管端只认**已发布**配置 ⇒ 夹具把当前维度发布成 v1
    from backend.app.services.weekly_report_config import publish_dept_config

    for department_id in ("D_KEFU", "D_ZHIBO", "D_HR"):
        publish_dept_config(db, db.get(Department, department_id), publisher_id=None)
    db.commit()


@pytest.fixture()
def client(db):
    from backend.app.main import app
    from backend.app.routes import weekly_report as routes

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


def _as(client, db, employee_id):
    client.current["user"] = db.get(Employee, employee_id)


def _text_payload(**overrides):
    payload = {
        "weekKey": "2026-W50",
        "formType": "text",
        "textContent": {
            "done": "完成双十二客服排班",
            "data": "",
            "next": "下周做培训",
            "help": "需要新增 2 个接线名额",
        },
        "metrics": [],
        "items": [],
        "submit": True,
    }
    payload.update(overrides)
    return payload


def _sheet_payload(**overrides):
    payload = {
        "weekKey": "2026-W50",
        "formType": "sheet",
        "textContent": {"done": "", "data": "", "next": "", "help": ""},
        "metrics": [
            {"metricKey": "mk_response", "actual": "75", "mom": "-5", "note": "高峰期"}
        ],
        "items": [
            {
                "title": "双十二大促接线",
                "owner": "客服主管",
                "plannedDate": "2026-12-11",
                "progress": "已完成两轮排班演练",
                "completion": "100",
                "deliverable": "排班表",
                "nextPlan": "复盘话术",
                "risk": "人手不足",
                "extra": {"渠道": "抖音"},
            }
        ],
        "submit": True,
    }
    payload.update(overrides)
    return payload


# ── 首屏 ──────────────────────────────────────────────────────────────


def test_my_week_returns_config_and_empty_report(client, db, org):
    _as(client, db, "E_KEFU_LEADER")
    resp = client.get(f"{PREFIX}/my", params={"weekKey": "2026-W50"})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["weekKey"] == "2026-W50"
    assert data["report"] is None
    names = [m["name"] for m in data["config"]["metrics"]]
    assert names == ["平均响应时长", "满意度"]
    assert data["config"]["departmentId"] == "D_KEFU"


def test_my_week_hides_inactive_metrics(client, db, org):
    from backend.app.services.weekly_report_config import publish_dept_config

    metric = db.query(WeeklyReportMetric).filter_by(metric_key="mk_satisfaction").one()
    metric.active = False
    # 停用指标也要重新发布才下发（主管端只认发布快照）
    publish_dept_config(db, db.get(Department, "D_KEFU"), publisher_id=None)
    db.commit()
    _as(client, db, "E_KEFU_LEADER")
    names = [
        m["name"]
        for m in client.get(f"{PREFIX}/my", params={"weekKey": "2026-W50"}).json()[
            "config"
        ]["metrics"]
    ]
    assert names == ["平均响应时长"]


def test_my_week_rejects_non_leader(client, db, org):
    _as(client, db, "E_KEFU_STAFF")
    assert client.get(f"{PREFIX}/my").status_code == 403


# ── 保存草稿 / 提交 ───────────────────────────────────────────────────


def test_draft_save_is_lenient_and_snapshots_metric(client, db, org):
    _as(client, db, "E_KEFU_LEADER")
    payload = _sheet_payload(submit=False)
    payload["items"] = []
    resp = client.put(f"{PREFIX}/my", json=payload)
    assert resp.status_code == 200, resp.text
    item = resp.json()["item"]
    assert item["status"] == "DRAFT"
    assert item["submittedAt"] is None
    assert item["metrics"][0]["name"] == "平均响应时长"
    assert item["metrics"][0]["target"] == "80"
    assert item["metrics"][0]["unit"] == "秒"
    assert item["metrics"][0]["actual"] == "75"


def test_submit_text_requires_done_section(client, db, org):
    _as(client, db, "E_KEFU_LEADER")
    payload = _text_payload()
    payload["textContent"]["done"] = "   "
    resp = client.put(f"{PREFIX}/my", json=payload)
    assert resp.status_code == 400


def test_submit_text_success(client, db, org):
    _as(client, db, "E_KEFU_LEADER")
    resp = client.put(f"{PREFIX}/my", json=_text_payload())
    assert resp.status_code == 200, resp.text
    item = resp.json()["item"]
    assert item["status"] == "SUBMITTED"
    assert item["submittedAt"]
    assert item["textContent"]["done"] == "完成双十二客服排班"


def test_submit_blocked_until_config_published(client, db, org):
    """草稿能存，但模板没发布不让提交（避免拿半成品模板收数据）。"""
    from backend.app.domain.weekly_report_models import WeeklyReportConfigVersion

    db.query(WeeklyReportConfigVersion).delete()
    db.commit()
    _as(client, db, "E_KEFU_LEADER")

    draft = client.put(f"{PREFIX}/my", json=_sheet_payload(submit=False))
    assert draft.status_code == 200, draft.text
    assert draft.json()["item"]["status"] == "DRAFT"

    blocked = client.put(f"{PREFIX}/my", json=_sheet_payload())
    assert blocked.status_code == 400
    assert "尚未发布" in blocked.json()["detail"]


def test_submit_validates_custom_text_sections(client, db, org):
    """字段来自发布模板：管理员加的必填字段，主管不写就提交不了。

    同时验证「通用字段继承」——部门配置里没写「下周计划」，
    它仍会从通用模板继承下来并保持必填。
    """
    from backend.app.services.weekly_report_config import (
        publish_dept_config,
        replace_dept_config,
    )

    department = db.get(Department, "D_KEFU")
    replace_dept_config(
        db,
        department,
        extra_columns=[],
        metrics=[],
        fields=[
            {"title": "本周完成", "required": True},
            {"title": "客户反馈", "required": True},
        ],
    )
    publish_dept_config(db, department, publisher_id=None)
    db.commit()

    _as(client, db, "E_KEFU_LEADER")
    sections = client.get(f"{PREFIX}/my", params={"weekKey": "2026-W50"}).json()[
        "config"
    ]["textSections"]
    titles = [s["title"] for s in sections]
    assert titles[:2] == ["本周完成", "客户反馈"]
    assert "下周计划" in titles  # 通用字段继承下来，部门删不掉
    by_title = {s["title"]: s["key"] for s in sections}

    missing = _text_payload(textContent={by_title["本周完成"]: "排班完成"})
    resp = client.put(f"{PREFIX}/my", json=missing)
    assert resp.status_code == 400
    assert "客户反馈" in resp.json()["detail"]

    ok = _text_payload(
        textContent={
            by_title["本周完成"]: "排班完成",
            by_title["客户反馈"]: "客户反馈良好",
            by_title["下周计划"]: "下周做质检复盘",
        }
    )
    assert client.put(f"{PREFIX}/my", json=ok).status_code == 200


def test_field_types_are_validated(client, db, org):
    """数字 / 单选 / 多选字段提交时按类型校验。"""
    from backend.app.services.weekly_report_config import (
        publish_dept_config,
        replace_dept_config,
    )

    department = db.get(Department, "D_KEFU")
    replace_dept_config(
        db,
        department,
        extra_columns=[],
        metrics=[],
        fields=[
            {"title": "本周完成", "required": True, "type": "text"},
            {"title": "下周计划", "required": True, "type": "text"},
            {"title": "缺料次数", "type": "number"},
            {
                "title": "整体评级",
                "type": "select",
                "options": ["优", "良", "差"],
            },
            {
                "title": "涉及渠道",
                "type": "multiselect",
                "options": ["抖音", "快手", "视频号"],
            },
        ],
    )
    publish_dept_config(db, department, publisher_id=None)
    db.commit()

    _as(client, db, "E_KEFU_LEADER")
    sections = client.get(f"{PREFIX}/my", params={"weekKey": "2026-W50"}).json()[
        "config"
    ]["textSections"]
    by_title = {s["title"]: s["key"] for s in sections}
    base = {
        by_title["本周完成"]: "排班完成",
        by_title["下周计划"]: "下周做质检复盘",
    }

    bad_number = dict(base)
    bad_number[by_title["缺料次数"]] = "三次"
    resp = client.put(f"{PREFIX}/my", json=_text_payload(textContent=bad_number))
    assert resp.status_code == 400
    assert "请填数字" in resp.json()["detail"]

    bad_select = dict(base)
    bad_select[by_title["整体评级"]] = "特优"
    resp = client.put(f"{PREFIX}/my", json=_text_payload(textContent=bad_select))
    assert resp.status_code == 400
    assert "选项" in resp.json()["detail"]

    bad_multi = dict(base)
    bad_multi[by_title["涉及渠道"]] = ["抖音", "小红书"]
    resp = client.put(f"{PREFIX}/my", json=_text_payload(textContent=bad_multi))
    assert resp.status_code == 400

    good = dict(base)
    good[by_title["缺料次数"]] = "3"
    good[by_title["整体评级"]] = "良"
    good[by_title["涉及渠道"]] = ["抖音", "快手"]
    resp = client.put(f"{PREFIX}/my", json=_text_payload(textContent=good))
    assert resp.status_code == 200, resp.text
    stored = resp.json()["item"]["textContent"]
    assert stored[by_title["涉及渠道"]] == ["抖音", "快手"]


def test_template_snapshot_survives_config_change(client, db, org):
    """改模板不影响已提交的历史周报：快照按提交当时那一版回读。"""
    from backend.app.services.weekly_report_config import (
        publish_dept_config,
        replace_dept_config,
    )

    _as(client, db, "E_KEFU_LEADER")
    sections = client.get(f"{PREFIX}/my", params={"weekKey": "2026-W50"}).json()[
        "config"
    ]["textSections"]
    by_title = {s["title"]: s["key"] for s in sections}
    created = client.put(
        f"{PREFIX}/my",
        json=_text_payload(
            textContent={
                by_title["本周完成"]: "排班完成",
                by_title["下周计划"]: "下周做质检复盘",
            }
        ),
    ).json()["item"]
    assert [s["title"] for s in created["templateSnapshot"]][:1] == ["本周完成"]

    # 管理员把「本周完成」改名成「本期完成」并发布
    department = db.get(Department, "D_KEFU")
    replace_dept_config(
        db,
        department,
        extra_columns=[],
        metrics=[],
        fields=[{"key": by_title["本周完成"], "title": "本期完成", "required": True}],
    )
    publish_dept_config(db, department, publisher_id=None)
    db.commit()

    detail = client.get(f"{PREFIX}/{created['id']}").json()["item"]
    # 历史周报仍按当时的标题展示
    assert detail["templateSnapshot"][0]["title"] == "本周完成"
    # 下一屏读的是新模板
    fresh = client.get(f"{PREFIX}/my", params={"weekKey": "2026-W51"}).json()
    assert fresh["config"]["textSections"][0]["title"] == "本期完成"


def test_text_form_metric_table_field_is_enough(client, db, org):
    """文字版里的「指标表格」字段：内容落在 metrics，只填它也算写了内容。"""
    from backend.app.services.weekly_report_config import (
        publish_dept_config,
        replace_dept_config,
    )

    department = db.get(Department, "D_KEFU")
    replace_dept_config(
        db,
        department,
        extra_columns=[],
        metrics=[{"name": "满意度", "target": "≥95", "unit": "%"}],
        fields=[
            # 默认四段里两段必填，这里先全放开，专测「只填指标」
            {"title": "本周完成", "type": "text", "required": False},
            {"title": "关键数据", "type": "metric_table"},
            {"title": "下周计划", "type": "text", "required": False},
            {"title": "问题与需要支持", "type": "text", "required": False},
        ],
    )
    publish_dept_config(db, department, publisher_id=None)
    db.commit()

    _as(client, db, "E_KEFU_LEADER")
    config = client.get(f"{PREFIX}/my", params={"weekKey": "2026-W50"}).json()["config"]
    metric_key = config["metrics"][0]["metricKey"]

    # 文字全空、只填了指标 → 允许提交
    payload = _text_payload(
        textContent={},
        metrics=[{"metricKey": metric_key, "actual": "96.2", "mom": "+1%", "note": ""}],
    )
    resp = client.put(f"{PREFIX}/my", json=payload)
    assert resp.status_code == 200, resp.text
    item = resp.json()["item"]
    assert item["status"] == "SUBMITTED"
    assert item["metrics"][0]["actual"] == "96.2"

    # 文字和指标都空 → 仍然拦
    empty = _text_payload(textContent={}, metrics=[])
    assert client.put(f"{PREFIX}/my", json=empty).status_code == 400


def test_submit_sheet_requires_metric_and_item(client, db, org):
    _as(client, db, "E_KEFU_LEADER")
    no_metric = _sheet_payload()
    no_metric["metrics"] = []
    assert client.put(f"{PREFIX}/my", json=no_metric).status_code == 400

    no_item = _sheet_payload()
    no_item["items"] = []
    assert client.put(f"{PREFIX}/my", json=no_item).status_code == 400

    resp = client.put(f"{PREFIX}/my", json=_sheet_payload())
    assert resp.status_code == 200, resp.text
    item = resp.json()["item"]
    assert item["status"] == "SUBMITTED"
    assert item["items"][0]["extra"] == {"渠道": "抖音"}
    assert item["items"][0]["completion"] == "100"


def test_completion_out_of_range_rejected(client, db, org):
    _as(client, db, "E_KEFU_LEADER")
    payload = _sheet_payload()
    payload["items"][0]["completion"] = "150"
    assert client.put(f"{PREFIX}/my", json=payload).status_code == 422


def test_resubmit_updates_same_report(client, db, org):
    _as(client, db, "E_KEFU_LEADER")
    first = client.put(f"{PREFIX}/my", json=_text_payload()).json()["item"]
    # 提交后修正重交
    resp = client.put(f"{PREFIX}/my", json=_text_payload())
    second = resp.json()["item"]
    assert second["id"] == first["id"]
    assert db.query(WeeklyReport).count() == 1


def test_blank_rows_are_dropped(client, db, org):
    _as(client, db, "E_KEFU_LEADER")
    payload = _sheet_payload()
    payload["items"] = [
        {"title": "", "progress": ""},
        {"title": "有效事项", "progress": "进行中", "completion": "50"},
    ]
    item = client.put(f"{PREFIX}/my", json=payload).json()["item"]
    assert len(item["items"]) == 1
    assert item["items"][0]["seq"] == 1
    assert db.query(WeeklyReportItem).count() == 1


def test_departments_are_isolated(client, db, org):
    _as(client, db, "E_KEFU_LEADER")
    client.put(f"{PREFIX}/my", json=_text_payload())
    _as(client, db, "E_ZHIBO_LEADER")
    data = client.get(f"{PREFIX}/my", params={"weekKey": "2026-W50"}).json()
    assert data["report"] is None
    assert data["config"]["departmentId"] == "D_ZHIBO"


# ── 汇总 ──────────────────────────────────────────────────────────────


def test_summary_hr_sees_all_departments(client, db, org):
    _as(client, db, "E_KEFU_LEADER")
    client.put(f"{PREFIX}/my", json=_sheet_payload())

    _as(client, db, "E_HR")
    data = client.get(f"{PREFIX}/summary", params={"weekKey": "2026-W50"}).json()
    assert data["totalCount"] == 3
    assert data["submittedCount"] == 1
    kefu = next(i for i in data["items"] if i["departmentId"] == "D_KEFU")
    assert kefu["submitted"] is True
    assert kefu["reporterName"] == "客服主管"
    assert kefu["formType"] == "sheet"
    assert kefu["risks"] == ["客服部：人手不足"]


def test_summary_leader_sees_only_own_department(client, db, org):
    _as(client, db, "E_KEFU_LEADER")
    data = client.get(f"{PREFIX}/summary", params={"weekKey": "2026-W50"}).json()
    assert [i["departmentId"] for i in data["items"]] == ["D_KEFU"]


def test_summary_rejects_staff(client, db, org):
    _as(client, db, "E_KEFU_STAFF")
    assert client.get(f"{PREFIX}/summary").status_code == 403


# ── 详情 ──────────────────────────────────────────────────────────────


def test_report_detail_permissions(client, db, org):
    _as(client, db, "E_KEFU_LEADER")
    report_id = client.put(f"{PREFIX}/my", json=_text_payload()).json()["item"]["id"]

    _as(client, db, "E_ZHIBO_LEADER")
    assert client.get(f"{PREFIX}/{report_id}").status_code == 403

    _as(client, db, "E_HR")
    detail = client.get(f"{PREFIX}/{report_id}")
    assert detail.status_code == 200
    assert detail.json()["item"]["weekKey"] == "2026-W50"


def test_report_detail_404(client, db, org):
    _as(client, db, "E_HR")
    assert client.get(f"{PREFIX}/no-such-id").status_code == 404


def test_multi_department_leader_scoped_by_led_departments(client, db, org):
    """一人管多个部门：汇总与详情都按 ``leader_id``，不看主部门。"""
    from backend.app.domain.weekly_report_models import REPORT_TYPE_DEPARTMENT

    db.add(
        Employee(
            id="E_MULTI_LEADER",
            name="跨部门主管",
            department_id="D_KEFU",  # 主部门是客服部，但只管直播部
            employment_status="active",
            account_status="enabled",
        )
    )
    db.flush()
    db.get(Department, "D_ZHIBO").leader_id = "E_MULTI_LEADER"
    kefu_report = WeeklyReport(
        department_id="D_KEFU",
        reporter_id="E_KEFU_LEADER",
        week_key="2026-W50",
        report_type=REPORT_TYPE_DEPARTMENT,
        form_type="text",
        status="SUBMITTED",
        text_content={"done": "客服部周报"},
    )
    zhibo_report = WeeklyReport(
        department_id="D_ZHIBO",
        reporter_id="E_ZHIBO_LEADER",
        week_key="2026-W50",
        report_type=REPORT_TYPE_DEPARTMENT,
        form_type="text",
        status="SUBMITTED",
        text_content={"done": "直播部周报"},
    )
    db.add_all([kefu_report, zhibo_report])
    db.commit()

    _as(client, db, "E_MULTI_LEADER")
    summary = client.get(f"{PREFIX}/summary", params={"weekKey": "2026-W50"})
    assert summary.status_code == 200, summary.text
    items = summary.json()["items"]
    assert [item["departmentId"] for item in items] == ["D_ZHIBO"]
    assert items[0]["reportId"] == zhibo_report.id

    # 管辖部门的详情可读，主部门（非管辖）的详情仍 403
    assert client.get(f"{PREFIX}/{zhibo_report.id}").status_code == 200
    assert client.get(f"{PREFIX}/{kefu_report.id}").status_code == 403

    # HR 不受影响
    _as(client, db, "E_HR")
    assert client.get(f"{PREFIX}/{kefu_report.id}").status_code == 200
    assert client.get(f"{PREFIX}/{zhibo_report.id}").status_code == 200


# ── 按 report_type 隔离（2026-12-10，任务 3） ─────────────────────────


def test_my_week_ignores_employee_report_of_same_person(client, db, org):
    """同一人同周有 employee 报告时，主管端 /my 不能把它当主管周报读出来。"""
    from backend.app.domain.weekly_report_models import REPORT_TYPE_EMPLOYEE

    db.add(
        WeeklyReport(
            department_id="D_KEFU",
            reporter_id="E_KEFU_LEADER",
            week_key="2026-W50",
            report_type=REPORT_TYPE_EMPLOYEE,
            form_type="text",
            status="SUBMITTED",
            text_content={"done": "员工版"},
        )
    )
    db.commit()

    _as(client, db, "E_KEFU_LEADER")
    data = client.get(f"{PREFIX}/my", params={"weekKey": "2026-W50"}).json()
    assert data["report"] is None


def test_summary_ignores_employee_reports(client, db, org):
    """部门只有员工提交、主管未提交时，汇总里的 submitted 仍为 False。"""
    from backend.app.domain.weekly_report_models import REPORT_TYPE_EMPLOYEE

    db.add(
        WeeklyReport(
            department_id="D_KEFU",
            reporter_id="E_KEFU_STAFF",
            week_key="2026-W50",
            report_type=REPORT_TYPE_EMPLOYEE,
            form_type="text",
            status="SUBMITTED",
            text_content={"done": "员工周报"},
        )
    )
    db.commit()

    _as(client, db, "E_HR")
    data = client.get(f"{PREFIX}/summary", params={"weekKey": "2026-W50"}).json()
    kefu = next(i for i in data["items"] if i["departmentId"] == "D_KEFU")
    assert kefu["submitted"] is False
    assert kefu["reportId"] is None
    assert data["submittedCount"] == 0


def test_employee_report_detail_not_exposed_cross_department(client, db, org):
    """员工报告不能因为拿到 report_id 就跨部门 / 跨人读到。"""
    from backend.app.domain.weekly_report_models import REPORT_TYPE_EMPLOYEE

    report = WeeklyReport(
        department_id="D_KEFU",
        reporter_id="E_KEFU_STAFF",
        week_key="2026-W50",
        report_type=REPORT_TYPE_EMPLOYEE,
        form_type="text",
        status="SUBMITTED",
        text_content={"done": "员工周报"},
    )
    db.add(report)
    db.add(
        Employee(
            id="E_KEFU_STAFF2",
            name="客服专员二",
            department_id="D_KEFU",
            employment_status="active",
            account_status="enabled",
        )
    )
    db.commit()

    # 本人 reporter 可读自己
    _as(client, db, "E_KEFU_STAFF")
    assert client.get(f"{PREFIX}/{report.id}").status_code == 200

    # 同部门普通同事不可读
    _as(client, db, "E_KEFU_STAFF2")
    assert client.get(f"{PREFIX}/{report.id}").status_code == 403

    # 其他部门主管不可读
    _as(client, db, "E_ZHIBO_LEADER")
    assert client.get(f"{PREFIX}/{report.id}").status_code == 403

    # HR（manage）可读
    _as(client, db, "E_HR")
    assert client.get(f"{PREFIX}/{report.id}").status_code == 200
