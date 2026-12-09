"""周报维度设置 API 测试（2026-12-09）。

覆盖
----
1. 读取 —— 部门列表 / 单部门配置 / 主管读自己部门（/my）
2. 写入 —— 新增指标、改名保留 metric_key、删指标、额外列、文字版段落
3. **发布才生效** —— 保存草稿不下发给主管；发布后才下发；版本递增；
   内容没变发布不堆版本
4. 权限 —— 只有 HR / 管理员能改；普通员工 403
5. 口径 —— 前端菜单权限串与后端判定一致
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

PREFIX = "/v1/weekly-report-settings"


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
    d_kefu = Department(id="D_KEFU", name="客服部", active=True)
    d_zhibo = Department(id="D_ZHIBO", name="直播部", active=True)
    d_hr = Department(id="D_HR", name="人事行政部", active=True)
    db.add_all([d_kefu, d_zhibo, d_hr])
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
                id="E_HR",
                name="HR",
                department_id="D_HR",
                employment_status="active",
                account_status="enabled",
            ),
        ]
    )
    db.flush()
    d_kefu.leader_id = "E_KEFU_LEADER"
    d_hr.leader_id = "E_HR"
    db.add(HrDepartmentConfig(department_id="D_HR", active=True))
    db.commit()


@pytest.fixture()
def client(db):
    from backend.app.main import app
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
def as_user(client, db):
    def _set(user_id: str):
        emp = db.get(Employee, user_id)
        assert emp is not None
        client.current["user"] = emp  # type: ignore[attr-defined]
        return emp

    return _set


def _payload(metrics, extra=(), enabled=True, sections=None, fields=None):
    payload = {"extraColumns": list(extra), "metrics": metrics, "enabled": enabled}
    if fields is not None:
        payload["fields"] = fields
    elif sections is not None:
        payload["textSections"] = sections
    return payload


class TestWeeklyReportSettings:
    def test_HR能保存并读回部门指标(self, client, org, as_user):
        as_user("E_HR")
        resp = client.put(
            f"{PREFIX}/departments/D_KEFU",
            json=_payload(
                [
                    {"name": "平均响应时长", "target": "≤60", "unit": "秒"},
                    {"name": "满意度", "target": "≥95", "unit": "%"},
                ]
            ),
        )
        assert resp.status_code == 200, resp.text
        assert [m["name"] for m in resp.json()["item"]["metrics"]] == [
            "平均响应时长",
            "满意度",
        ]

        got = client.get(f"{PREFIX}/departments/D_KEFU")
        assert got.status_code == 200, got.text
        assert len(got.json()["item"]["metrics"]) == 2

    def test_改名保留metric_key(self, client, org, as_user):
        """⚠️ 改名/调目标不换 key —— 否则历史趋势会断。"""
        as_user("E_HR")
        first = client.put(
            f"{PREFIX}/departments/D_KEFU",
            json=_payload([{"name": "满意度", "target": "≥95", "unit": "%"}]),
        ).json()["item"]["metrics"][0]
        key = first["metricKey"]
        assert key

        second = client.put(
            f"{PREFIX}/departments/D_KEFU",
            json=_payload(
                [{"metricKey": key, "name": "好评率", "target": "≥98", "unit": "%"}]
            ),
        ).json()["item"]["metrics"][0]
        assert second["metricKey"] == key
        assert second["name"] == "好评率"

    def test_删除指标后配置里消失(self, client, org, as_user):
        as_user("E_HR")
        client.put(
            f"{PREFIX}/departments/D_KEFU",
            json=_payload([{"name": "A"}, {"name": "B"}]),
        )
        resp = client.put(
            f"{PREFIX}/departments/D_KEFU",
            json=_payload([{"name": "A"}]),
        )
        assert [m["name"] for m in resp.json()["item"]["metrics"]] == ["A"]

    def test_额外列保存(self, client, org, as_user):
        as_user("E_HR")
        resp = client.put(
            f"{PREFIX}/departments/D_ZHIBO",
            json=_payload([{"name": "GMV", "unit": "元"}], extra=["场次", "主播"]),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["item"]["extraColumns"] == ["场次", "主播"]

    def test_普通员工不能读写(self, client, org, as_user):
        as_user("E_KEFU_LEADER")
        assert client.get(f"{PREFIX}/departments").status_code == 403
        assert (
            client.put(
                f"{PREFIX}/departments/D_KEFU", json=_payload([{"name": "A"}])
            ).status_code
            == 403
        )

    def test_不存在的部门404(self, client, org, as_user):
        as_user("E_HR")
        resp = client.put(
            f"{PREFIX}/departments/D_NOPE", json=_payload([{"name": "A"}])
        )
        assert resp.status_code == 404, resp.text

    def test_列表带指标数量(self, client, org, as_user):
        as_user("E_HR")
        client.put(
            f"{PREFIX}/departments/D_KEFU", json=_payload([{"name": "A"}])
        )
        resp = client.get(f"{PREFIX}/departments")
        assert resp.status_code == 200, resp.text
        rows = {r["departmentId"]: r for r in resp.json()["items"]}
        assert rows["D_KEFU"]["metricCount"] == 1
        assert rows["D_ZHIBO"]["metricCount"] == 0


class TestMyDepartmentConfig:
    def test_主管读的是已发布配置且隐藏停用指标(self, client, org, as_user):
        as_user("E_HR")
        client.put(
            f"{PREFIX}/departments/D_KEFU",
            json=_payload(
                [
                    {"name": "满意度", "target": "≥95", "unit": "%"},
                    {"name": "停用指标", "active": False},
                ]
            ),
        )
        assert (
            client.post(f"{PREFIX}/departments/D_KEFU/publish").status_code == 200
        )
        as_user("E_KEFU_LEADER")
        resp = client.get(f"{PREFIX}/my")
        assert resp.status_code == 200, resp.text
        item = resp.json()["item"]
        assert item["departmentId"] == "D_KEFU"
        assert item["published"] is True
        assert item["publishedVersion"] == 1
        # 停用指标不下发给主管端
        assert [m["name"] for m in item["metrics"]] == ["满意度"]


class TestPublishFlow:
    """草图 → 发布 两态（2026-12-09 用户口径：发布才生效）。"""

    def test_保存草稿不下发给主管(self, client, org, as_user):
        as_user("E_HR")
        saved = client.put(
            f"{PREFIX}/departments/D_KEFU",
            json=_payload([{"name": "满意度"}]),
        ).json()["item"]
        assert saved["publishedVersion"] is None
        assert saved["hasUnpublishedChanges"] is True

        as_user("E_KEFU_LEADER")
        item = client.get(f"{PREFIX}/my").json()["item"]
        assert item["published"] is False
        assert item["metrics"] == []

    def test_发布后主管端才看到(self, client, org, as_user):
        as_user("E_HR")
        client.put(f"{PREFIX}/departments/D_KEFU", json=_payload([{"name": "满意度"}]))
        published = client.post(f"{PREFIX}/departments/D_KEFU/publish")
        assert published.status_code == 200, published.text
        item = published.json()["item"]
        assert item["publishedVersion"] == 1
        assert item["publishedAt"]
        assert item["hasUnpublishedChanges"] is False

        as_user("E_KEFU_LEADER")
        assert [
            m["name"] for m in client.get(f"{PREFIX}/my").json()["item"]["metrics"]
        ] == ["满意度"]

    def test_改草稿不影响已发布内容(self, client, org, as_user):
        as_user("E_HR")
        client.put(f"{PREFIX}/departments/D_KEFU", json=_payload([{"name": "满意度"}]))
        client.post(f"{PREFIX}/departments/D_KEFU/publish")
        # 发布后再改：加一个指标，不发布
        edited = client.put(
            f"{PREFIX}/departments/D_KEFU",
            json=_payload([{"name": "满意度"}, {"name": "工单量"}]),
        ).json()["item"]
        assert edited["hasUnpublishedChanges"] is True
        assert edited["publishedVersion"] == 1

        as_user("E_KEFU_LEADER")
        # 主管端仍是上一版：看不到「工单量」
        assert [
            m["name"] for m in client.get(f"{PREFIX}/my").json()["item"]["metrics"]
        ] == ["满意度"]

    def test_内容没变重复发布不堆版本(self, client, db, org, as_user):
        from backend.app.domain.weekly_report_models import WeeklyReportConfigVersion

        as_user("E_HR")
        client.put(f"{PREFIX}/departments/D_KEFU", json=_payload([{"name": "满意度"}]))
        client.post(f"{PREFIX}/departments/D_KEFU/publish")
        again = client.post(f"{PREFIX}/departments/D_KEFU/publish").json()["item"]
        assert again["publishedVersion"] == 1
        assert db.query(WeeklyReportConfigVersion).count() == 1

    def test_再改再发布版本递增(self, client, db, org, as_user):
        from backend.app.domain.weekly_report_models import WeeklyReportConfigVersion

        as_user("E_HR")
        client.put(f"{PREFIX}/departments/D_KEFU", json=_payload([{"name": "满意度"}]))
        client.post(f"{PREFIX}/departments/D_KEFU/publish")
        client.put(
            f"{PREFIX}/departments/D_KEFU",
            json=_payload([{"name": "满意度"}, {"name": "工单量"}]),
        )
        second = client.post(f"{PREFIX}/departments/D_KEFU/publish").json()["item"]
        assert second["publishedVersion"] == 2
        assert db.query(WeeklyReportConfigVersion).count() == 2

    def test_文字版段落可配置并发布(self, client, org, as_user):
        """部门字段可增删改名；通用字段（关键数据/下周计划…）仍继承下来。"""
        as_user("E_HR")
        sections = [
            {"title": "本周完成", "placeholder": "做了什么", "required": True},
            {"title": "客户反馈", "placeholder": "客户怎么说", "required": False},
        ]
        first = client.put(
            f"{PREFIX}/departments/D_KEFU",
            json=_payload([{"name": "满意度"}], sections=sections),
        ).json()["item"]["textSections"]
        assert [s["title"] for s in first][:2] == ["本周完成", "客户反馈"]
        assert "下周计划" in [s["title"] for s in first]
        keys = [s["key"] for s in first][:2]
        assert all(keys)

        # 改标题不换 key（历史文字按 key 对齐）
        renamed = client.put(
            f"{PREFIX}/departments/D_KEFU",
            json=_payload(
                [{"name": "满意度"}],
                sections=[
                    {"key": keys[0], "title": "本期完成", "required": True},
                    {"key": keys[1], "title": "客户反馈"},
                ],
            ),
        ).json()["item"]["textSections"]
        assert [s["key"] for s in renamed][:2] == keys
        assert renamed[0]["title"] == "本期完成"

        client.post(f"{PREFIX}/departments/D_KEFU/publish")
        as_user("E_KEFU_LEADER")
        published = client.get(f"{PREFIX}/my").json()["item"]["textSections"]
        assert [s["title"] for s in published][:2] == ["本期完成", "客户反馈"]
        assert published[0]["required"] is True

    def test_普通员工不能发布(self, client, org, as_user):
        as_user("E_KEFU_LEADER")
        assert (
            client.post(f"{PREFIX}/departments/D_KEFU/publish").status_code == 403
        )


class TestGeneralFields:
    """通用字段模板：所有部门继承，部门可以改不能删。"""

    def _general(self, client):
        return client.get(f"{PREFIX}/general").json()["item"]

    def test_默认通用模板是内置四段(self, client, org, as_user):
        as_user("E_HR")
        item = self._general(client)
        assert [f["title"] for f in item["fields"]] == [
            "本周完成",
            "关键数据",
            "下周计划",
            "问题与需要支持",
        ]
        # 没有发布版本时后端按内置模板兜底，这里应已有 v1
        assert item["publishedVersion"] == 1

    def test_通用字段发布后才下发(self, client, org, as_user):
        as_user("E_HR")
        fields = self._general(client)["fields"] + [
            {"title": "客户投诉数", "type": "number", "required": True},
            {
                "title": "涉及渠道",
                "type": "multiselect",
                "options": ["抖音", "快手"],
            },
        ]
        saved = client.put(f"{PREFIX}/general", json={"fields": fields}).json()["item"]
        assert [f["title"] for f in saved["fields"]][-2] == "客户投诉数"
        assert saved["hasUnpublishedChanges"] is True

        # 部门自己也发一版，否则主管端还停在旧快照
        client.post(f"{PREFIX}/departments/D_KEFU/publish")

        # 通用字段只是草稿 ⇒ 主管端看不到
        as_user("E_KEFU_LEADER")
        before = client.get(f"{PREFIX}/my").json()["item"]["textSections"]
        assert "客户投诉数" not in [f["title"] for f in before]

        as_user("E_HR")
        client.post(f"{PREFIX}/general/publish")

        as_user("E_KEFU_LEADER")
        after = client.get(f"{PREFIX}/my").json()["item"]["textSections"]
        titles = [f["title"] for f in after]
        assert "客户投诉数" in titles
        metric_field = [f for f in after if f["title"] == "客户投诉数"][0]
        assert metric_field["type"] == "number"
        assert metric_field["required"] is True
        channel_field = [f for f in after if f["title"] == "涉及渠道"][0]
        assert channel_field["options"] == ["抖音", "快手"]

    def test_部门不能删掉通用字段(self, client, org, as_user):
        as_user("E_HR")
        # 部门把字段表清空并发布
        client.put(f"{PREFIX}/departments/D_KEFU", json=_payload([], fields=[]))
        client.post(f"{PREFIX}/departments/D_KEFU/publish")

        as_user("E_KEFU_LEADER")
        titles = [
            f["title"]
            for f in client.get(f"{PREFIX}/my").json()["item"]["textSections"]
        ]
        assert titles == ["本周完成", "关键数据", "下周计划", "问题与需要支持"]

    def test_部门可覆盖通用字段标题与必填(self, client, org, as_user):
        as_user("E_HR")
        general_key = self._general(client)["fields"][2]["key"]  # 下周计划
        client.put(
            f"{PREFIX}/departments/D_KEFU",
            json=_payload(
                [],
                fields=[
                    {
                        "key": general_key,
                        "title": "下周重点",
                        "required": False,
                    }
                ],
            ),
        )
        client.post(f"{PREFIX}/departments/D_KEFU/publish")

        as_user("E_KEFU_LEADER")
        fields = client.get(f"{PREFIX}/my").json()["item"]["textSections"]
        renamed = [f for f in fields if f["key"] == general_key][0]
        assert renamed["title"] == "下周重点"
        assert renamed["required"] is False
        # 其它通用字段还在
        assert "本周完成" in [f["title"] for f in fields]

    def test_部门额外列可用字段配置打通(self, client, org, as_user):
        """勾了「作表格额外列」的部门字段，主管端表格版额外列里就有它。"""
        as_user("E_HR")
        client.put(
            f"{PREFIX}/departments/D_KEFU",
            json=_payload(
                [],
                fields=[
                    {
                        "title": "场次",
                        "type": "number",
                        "sheetColumn": True,
                    }
                ],
            ),
        )
        client.post(f"{PREFIX}/departments/D_KEFU/publish")

        as_user("E_KEFU_LEADER")
        config = client.get(f"{PREFIX}/my").json()["item"]
        assert "场次" in config["extraColumns"]

    def test_普通员工不能改通用字段(self, client, org, as_user):
        as_user("E_KEFU_LEADER")
        assert client.get(f"{PREFIX}/general").status_code == 403
        assert (
            client.put(f"{PREFIX}/general", json={"fields": []}).status_code == 403
        )
        assert client.post(f"{PREFIX}/general/publish").status_code == 403


class TestPermissionWiring:
    def test_权限串挂在HR与管理员上(self):
        from backend.app.routes.auth import ROLE_UI_PERMISSIONS

        for role in ("hr", "admin"):
            assert "system:weekly-report:manage" in ROLE_UI_PERMISSIONS[role]
        for role, perms in ROLE_UI_PERMISSIONS.items():
            if role not in ("hr", "admin"):
                assert "system:weekly-report:manage" not in perms

    def test_周号格式(self):
        from datetime import date

        from backend.app.services.weekly_report_config import week_key_for

        assert week_key_for(date(2026, 12, 9)) == "2026-W50"
