"""人事台账同步与 API 测试：归一化脱敏、单表失败隔离、权限与分页搜索。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.db import get_db
from backend.app.domain.models import (
    Base,
    Department,
    Employee,
    HrDepartmentConfig,
    HrLedgerRecord,
    HrLedgerTable,
    SystemAdmin,
)
from backend.app.main import app
from backend.app.routes.auth import ROLE_UI_PERMISSIONS, _generate_token
from backend.app.routes.v1 import hr_ledger as hr_ledger_routes_module
from backend.app.services.hr_ledger_sync import (
    mask_sensitive,
    normalize_cell,
    normalize_record,
    sync_hr_ledger,
)

BASE = "/v1/hr-ledger"


def _headers(employee_id: str) -> dict:
    token, _ = _generate_token(employee_id, employee_id, 1)
    return {"Authorization": f"Bearer {token}"}


class FakeReader:
    def __init__(self, tables: dict[str, list[dict]], failing: set[str] | None = None):
        self.tables = tables
        self.failing = failing or set()
        self.field_calls: list[str] = []

    def list_bitable_fields(self, app_token: str, table_id: str):
        self.field_calls.append(table_id)
        if table_id in self.failing:
            raise RuntimeError("permission denied token=SECRET")
        return [
            {"field_name": "姓名", "type": 1},
            {"field_name": "入职日期", "type": 5},
            {"field_name": "身份证号码", "type": 1},
        ]

    def read_bitable_records(self, app_token: str, table_id: str):
        if table_id in self.failing:
            raise RuntimeError("permission denied token=SECRET")
        return self.tables.get(table_id, [])


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def client(db):
    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def org(db):
    db.add_all(
        [
            Department(id="D_HR", name="人事行政部", active=True),
            Department(id="D_BIZ", name="AI技术部", active=True, leader_id="E_LEADER"),
            Department(id="D_OTHER", name="其他部门", active=True),
        ]
    )
    db.add_all(
        [
            Employee(id="E_HR", name="人事专员", department_id="D_HR"),
            Employee(id="E_ADMIN", name="系统管理员"),
            Employee(id="E_LEADER", name="部门负责人", department_id="D_BIZ"),
            Employee(id="E_EMP", name="普通员工", department_id="D_BIZ"),
            Employee(id="E_MGR", name="主管", department_id="D_BIZ"),
        ]
    )
    db.flush()
    db.add(HrDepartmentConfig(department_id="D_HR", active=True))
    db.add(SystemAdmin(employee_id="E_ADMIN", active=True))
    db.commit()
    return db


def test_normalize_cell_and_sensitive_mask():
    assert normalize_cell([{"text": "a"}, {"text": "b"}]) == "a、b"
    assert normalize_cell([{"id": "ou_1", "name": "张三"}]) == "张三"
    assert normalize_cell(1704038400000, 5) == "2024-01-01"
    assert normalize_cell(["A", "B"]) == "A、B"
    assert normalize_cell(True) == "是"
    assert normalize_cell(3.0) == "3"
    assert mask_sensitive("110101199001011234") == "1101**********1234"
    assert mask_sensitive("1234") == "****"
    record = normalize_record(
        {"姓名": "张三", "身份证号码": "110101199001011234", "银行卡号": "6222021234567890123"}
    )
    assert record["姓名"] == "张三"
    assert record["身份证号码"] == "1101**********1234"
    assert "6222021234567890123" not in str(record)


def test_normalize_lookup_fields_for_onboarding_table():
    fields = {
        "入职编号": "1",
        "入职人员姓名": {"users": [{"id": "ou_1", "name": "张三"}]},
        "入职日期": [1704038400000],
        "入职部门": ["opt5mtvFM8"],
    }
    record = normalize_record(
        fields,
        {"入职人员姓名": 19, "入职日期": 19, "入职部门": 19},
        {"入职部门": {"opt5mtvFM8": "总经办"}},
    )
    assert record["入职编号"] == "1"
    assert record["入职人员姓名"] == "张三"
    assert record["入职日期"] == "2024-01-01"
    assert record["入职部门"] == "总经办"


def test_normalize_lookup_rich_text_tokens_are_joined_without_extra_separator():
    raw = [
        {"text": "别丽-尾部", "type": "text"},
        {"text": ",", "type": "text"},
        {"text": "段成英-跨境", "type": "text"},
    ]
    assert normalize_cell(raw, 19) == "别丽-尾部,段成英-跨境"


def test_sync_hr_ledger_resolves_lookup_options_from_target_table(db):
    class LookupReader(FakeReader):
        def list_bitable_fields(self, app_token: str, table_id: str):
            self.field_calls.append(table_id)
            if table_id == "tblOnboard":
                return [
                    {"field_id": "f_no", "field_name": "入职编号", "type": 1005},
                    {
                        "field_id": "f_person",
                        "field_name": "入职人员姓名",
                        "type": 19,
                        "property": {
                            "target_field": "f_roster_person",
                            "filter_info": {"target_table": "tblRoster"},
                        },
                    },
                    {
                        "field_id": "f_date",
                        "field_name": "入职日期",
                        "type": 19,
                        "property": {
                            "target_field": "f_roster_date",
                            "filter_info": {"target_table": "tblRoster"},
                        },
                    },
                    {
                        "field_id": "f_dept",
                        "field_name": "入职部门",
                        "type": 19,
                        "property": {
                            "target_field": "f_roster_dept",
                            "filter_info": {"target_table": "tblRoster"},
                        },
                    },
                ]
            if table_id == "tblRoster":
                return [
                    {"field_id": "f_roster_person", "field_name": "人员", "type": 11},
                    {"field_id": "f_roster_date", "field_name": "入职日期", "type": 5},
                    {
                        "field_id": "f_roster_dept",
                        "field_name": "所属部门",
                        "type": 3,
                        "property": {"options": [{"id": "opt5mtvFM8", "name": "总经办"}]},
                    },
                ]
            return []

    reader = LookupReader(
        {
            "tblOnboard": [
                {
                    "record_id": "rec1",
                    "fields": {
                        "入职编号": "1",
                        "入职人员姓名": {"users": [{"id": "ou_1", "name": "杨飞"}]},
                        "入职日期": [1704038400000],
                        "入职部门": ["opt5mtvFM8"],
                    },
                }
            ]
        }
    )
    summary = sync_hr_ledger(
        db, reader=reader, app_token="app", table_specs=[{"tableId": "tblOnboard", "name": "入职资料台账", "sortOrder": 1}]
    )
    assert summary["status"] == "ok"
    assert summary["okCount"] == 1
    row = db.scalars(select(HrLedgerRecord).where(HrLedgerRecord.table_id == "tblOnboard")).one()
    assert row.data["入职人员姓名"] == "杨飞"
    assert row.data["入职日期"] == "2024-01-01"
    assert row.data["入职部门"] == "总经办"


def test_sync_hr_ledger_isolates_table_failure_and_replaces_records(db):
    specs = [
        {"tableId": "tblA", "name": "表A", "sortOrder": 1},
        {"tableId": "tblB", "name": "表B", "sortOrder": 2},
    ]
    reader = FakeReader(
        {
            "tblA": [
                {
                    "record_id": "rec1",
                    "fields": {"姓名": "张三", "入职日期": 1704038400000, "身份证号码": "110101199001011234"},
                },
                {"record_id": "recEmpty", "fields": {"姓名": ""}},
            ],
            "tblB": [{"record_id": "rec2", "fields": {"姓名": "李四"}}],
        },
        failing={"tblB"},
    )
    summary = sync_hr_ledger(db, app_token="app", reader=reader, table_specs=specs)
    assert summary["status"] == "partial"
    assert summary["okCount"] == 1
    assert summary["failedCount"] == 1
    assert summary["totalRecords"] == 1

    table_a = db.get(HrLedgerTable, "tblA")
    assert table_a is not None and table_a.record_count == 1
    assert "姓名" in table_a.columns and "入职日期" in table_a.columns
    rows = db.execute(select(HrLedgerRecord).where(HrLedgerRecord.table_id == "tblA")).scalars().all()
    assert len(rows) == 1
    assert rows[0].data["入职日期"] == "2024-01-01"
    assert rows[0].data["身份证号码"] == "1101**********1234"
    assert "身份证号码" in table_a.columns

    table_b = db.get(HrLedgerTable, "tblB")
    assert table_b is not None and table_b.record_count == 0
    assert table_b.last_error
    assert "SECRET" not in (table_b.last_error or "")

    reader.failing.clear()
    reader.tables["tblA"] = [
        {"record_id": "rec9", "fields": {"姓名": "王五"}},
    ]
    summary2 = sync_hr_ledger(db, app_token="app", reader=reader, table_specs=specs)
    assert summary2["status"] == "ok"
    rows = db.execute(select(HrLedgerRecord).where(HrLedgerRecord.table_id == "tblA")).scalars().all()
    assert [row.record_id for row in rows] == ["rec9"]
    assert db.get(HrLedgerTable, "tblB").record_count == 1


def test_only_hr_and_admin_have_hr_ledger_access(client, org):
    assert "system:hr-ledger:view" in ROLE_UI_PERMISSIONS["hr"]
    assert "system:hr-ledger:view" in ROLE_UI_PERMISSIONS["admin"]
    for role in ("employee", "manager", "department_leader"):
        assert "system:hr-ledger:view" not in ROLE_UI_PERMISSIONS.get(role, [])
    for employee_id in ("E_EMP", "E_MGR", "E_LEADER"):
        headers = _headers(employee_id)
        assert client.get(f"{BASE}/tables", headers=headers).status_code == 403
        assert client.get(f"{BASE}/tables/tblA", headers=headers).status_code == 403
        assert client.post(f"{BASE}/sync", headers=headers).status_code == 403
        assert client.get(f"{BASE}/analytics", headers=headers).status_code == 403


def test_hr_ledger_tables_detail_search_pagination_and_sync(client, org, db, monkeypatch):
    reader = FakeReader(
        {
            "tbltFhKQCJMTnjQi": [
                {"record_id": f"rec{i}", "fields": {"姓名": f"员工{i}", "岗位": "剪辑" if i % 2 else "运营"}}
                for i in range(1, 4)
            ]
        }
    )
    sync_hr_ledger(
        db,
        app_token="app",
        reader=reader,
        table_specs=[{"tableId": "tbltFhKQCJMTnjQi", "name": "员工在职花名册", "sortOrder": 1}],
    )

    tables_resp = client.get(f"{BASE}/tables", headers=_headers("E_HR"))
    assert tables_resp.status_code == 200
    tables = tables_resp.json()["data"]["tables"]
    assert len(tables) >= 11
    roster = next(item for item in tables if item["tableId"] == "tbltFhKQCJMTnjQi")
    assert roster["recordCount"] == 3
    assert "姓名" in roster["columns"]

    detail = client.get(
        f"{BASE}/tables/tbltFhKQCJMTnjQi",
        params={"keyword": "运营", "pageNo": 1, "pageSize": 1},
        headers=_headers("E_HR"),
    )
    assert detail.status_code == 200
    body = detail.json()["data"]
    assert body["name"] == "员工在职花名册"
    assert body["total"] == 1
    assert body["records"][0]["fields"]["姓名"] == "员工2"

    missing = client.get(f"{BASE}/tables/not-exist", headers=_headers("E_HR"))
    assert missing.status_code == 404

    monkeypatch.setattr(
        hr_ledger_routes_module,
        "sync_from_settings",
        lambda session: {"status": "ok", "okCount": 1, "failedCount": 0, "totalRecords": 3},
    )
    sync_resp = client.post(f"{BASE}/sync", headers=_headers("E_ADMIN"))
    assert sync_resp.status_code == 200
    assert sync_resp.json()["data"]["status"] == "ok"


def test_hr_ledger_status_filter_for_approval_tables(client, org, db):
    table_id = "tblU0LEJtUNzx3Rz"
    db.add(
        HrLedgerTable(
            table_id=table_id,
            name="转正申请-自动数据",
            columns=["申请编号", "申请状态", "申请人"],
            record_count=3,
            sort_order=4,
        )
    )
    db.add_all(
        [
            HrLedgerRecord(
                table_id=table_id,
                record_id="rec1",
                sort_index=1,
                data={"申请编号": "A001", "申请状态": "审批中", "申请人": "张三"},
            ),
            HrLedgerRecord(
                table_id=table_id,
                record_id="rec2",
                sort_index=2,
                data={"申请编号": "A002", "申请状态": "审批中", "申请人": "李四"},
            ),
            HrLedgerRecord(
                table_id=table_id,
                record_id="rec3",
                sort_index=3,
                data={"申请编号": "A003", "申请状态": "已通过", "申请人": "王五"},
            ),
        ]
    )
    db.commit()

    resp = client.get(
        f"{BASE}/tables/{table_id}",
        params={"status": "审批中", "pageNo": 1, "pageSize": 1},
        headers=_headers("E_HR"),
    )
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert body["total"] == 2
    assert [item["recordId"] for item in body["records"]] == ["rec1"]
    assert body["statusOptions"] == [
        "审批中",
        "已通过",
        "已拒绝",
        "已撤销",
        "已删除",
        "已终止",
        "超时关闭",
    ]

    combined = client.get(
        f"{BASE}/tables/{table_id}",
        params={"status": "已通过", "keyword": "王五"},
        headers=_headers("E_HR"),
    )
    assert combined.json()["data"]["total"] == 1
    assert combined.json()["data"]["records"][0]["recordId"] == "rec3"

    no_status = client.get(f"{BASE}/tables/{table_id}", headers=_headers("E_HR"))
    assert no_status.json()["data"]["total"] == 3

    other = client.get(f"{BASE}/tables/tbltFhKQCJMTnjQi", headers=_headers("E_HR"))
    assert other.status_code == 200
    assert other.json()["data"]["statusOptions"] == []


def test_bitable_pagination_stops_when_has_more_false_even_with_page_token():
    from backend.app.services.feishu_table import FeishuTableReader

    class FakeClient:
        def __init__(self):
            self.calls = []

        def _request(self, method, path, params=None):
            self.calls.append(params)
            return {
                "items": [{"record_id": "rec1", "fields": {"姓名": "张三"}}],
                "has_more": False,
                "page_token": "SAME_TOKEN_SHOULD_NOT_LOOP",
            }

    client = FakeClient()
    reader = FeishuTableReader(client)
    records = reader.read_bitable_records("app", "tblA")
    fields = reader.list_bitable_fields("app", "tblA")
    assert len(records) == 1
    assert len(fields) == 1
    assert len(client.calls) == 2



def test_hr_analytics_aggregates_roster_distributions():
    from datetime import date

    from backend.app.services.hr_analytics import build_hr_analytics, constellation_of

    rows = [
        {
            "员工状态": "在职",
            "所属部门": "仓储部-广州分部-发货组",
            "性别": "女",
            "出生日期": "1990-01-15",
            "学历": "大专",
            "入职日期": "2020-01-01",
            "年龄": "36",
        },
        {
            "员工状态": "试用期",
            "所属部门": "仓储部-包装组",
            "性别": "男",
            "出生日期": "2000-02-19",
            "学历": "本科",
            "入职日期": "2026-12-01",
            "年龄": "26",
        },
        {
            "员工状态": "在职",
            "所属部门": "运营中心-直播部",
            "性别": "女",
            "出生日期": "1985-12-22",
            "学历": "",
            "入职日期": "2018-06-01",
        },
        {"员工状态": "", "所属部门": "", "性别": "", "出生日期": "", "学历": "", "入职日期": ""},
    ]
    data = build_hr_analytics(
        rows,
        table_name="员工在职花名册",
        last_synced_at=None,
        today=date(2026, 12, 21),
    )
    summary = data["summary"]
    assert summary["total"] == 4
    assert summary["active"] == 2
    assert summary["probation"] == 1
    assert summary["otherStatus"] == 1
    assert (summary["male"], summary["female"], summary["genderUnknown"]) == (1, 2, 1)
    assert (summary["knownBirthday"], summary["missingBirthday"]) == (3, 1)
    assert summary["averageAge"] == 34.0
    assert summary["joinedLast90Days"] == 1
    assert summary["joinedThisYear"] == 1
    assert summary["topDepartmentCount"] == 2
    assert summary["subDepartmentCount"] == 3
    assert summary["knownEducation"] == 2
    assert summary["missingEducation"] == 2

    departments = {item["name"]: item["count"] for item in data["departments"]}
    assert departments == {"仓储部": 2, "运营中心": 1, "未填写": 1}
    details = {item["name"]: item["count"] for item in data["departmentDetails"]}
    assert details["仓储部-广州分部-发货组"] == 1
    assert details["仓储部-包装组"] == 1

    constellations = {item["label"]: item["count"] for item in data["constellations"]}
    assert len(constellations) == 12
    assert constellations["摩羯座"] == 2
    assert constellations["双鱼座"] == 1
    assert sum(constellations.values()) == 3

    education = {item["label"]: item["count"] for item in data["educationDistribution"]}
    assert education == {"大专": 1, "本科": 1, "未填写": 2}
    statuses = {item["label"]: item["count"] for item in data["statusDistribution"]}
    assert statuses["在职"] == 2 and statuses["试用期"] == 1 and statuses["未填写"] == 1

    # 星座边界：12/22 起摩羯，1/19 摩羯，1/20 起水瓶，12/21 射手
    assert constellation_of(12, 22) == "摩羯座"
    assert constellation_of(1, 19) == "摩羯座"
    assert constellation_of(1, 20) == "水瓶座"
    assert constellation_of(12, 21) == "射手座"
    assert constellation_of(3, 21) == "白羊座"


def test_hr_analytics_api_returns_roster_statistics(client, org, db):
    table_id = "tbltFhKQCJMTnjQi"
    db.add(
        HrLedgerTable(
            table_id=table_id,
            name="员工在职花名册",
            columns=["员工状态", "所属部门", "性别", "出生日期", "学历", "入职日期"],
            record_count=2,
            sort_order=1,
        )
    )
    db.add_all(
        [
            HrLedgerRecord(
                table_id=table_id,
                record_id="rec1",
                sort_index=0,
                data={
                    "员工状态": "在职",
                    "所属部门": "商品中心-买手部",
                    "性别": "女",
                    "出生日期": "1992-04-03",
                    "学历": "本科",
                    "入职日期": "2024-01-01",
                },
            ),
            HrLedgerRecord(
                table_id=table_id,
                record_id="rec2",
                sort_index=1,
                data={
                    "员工状态": "试用期",
                    "所属部门": "商品中心-买手部",
                    "性别": "男",
                    "出生日期": "",
                    "学历": "大专",
                    "入职日期": "2026-12-01",
                },
            ),
        ]
    )
    db.commit()

    resp = client.get(f"{BASE}/analytics", headers=_headers("E_HR"))
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["source"]["tableName"] == "员工在职花名册"
    assert data["summary"]["total"] == 2
    assert data["summary"]["active"] == 1
    assert data["summary"]["probation"] == 1
    assert data["summary"]["missingBirthday"] == 1
    assert data["departments"][0] == {"name": "商品中心", "count": 2}


def test_hr_analytics_employee_drilldown_filters_and_permissions(client, org, db):
    table_id = "tbltFhKQCJMTnjQi"
    db.add(
        HrLedgerTable(
            table_id=table_id,
            name="员工在职花名册",
            columns=["人员", "岗位", "所属部门", "员工状态", "性别", "出生日期", "学历", "入职日期"],
            record_count=4,
            sort_order=1,
        )
    )
    db.add_all(
        [
            HrLedgerRecord(
                table_id=table_id,
                record_id="rec1",
                sort_index=0,
                data={
                    "人员": "张三",
                    "岗位": "运营专员",
                    "所属部门": "运营中心-直播部",
                    "员工状态": "在职",
                    "性别": "女",
                    "出生日期": "1990-01-15",
                    "学历": "大专",
                    "入职日期": "2020-01-01",
                    "联系方式": "13800000000",
                    "身份证号码": "4415**********0249",
                },
            ),
            HrLedgerRecord(
                table_id=table_id,
                record_id="rec2",
                sort_index=1,
                data={
                    "人员": "李四",
                    "岗位": "剪辑师",
                    "所属部门": "仓储部-发货组",
                    "员工状态": "试用期",
                    "性别": "男",
                    "出生日期": "2000-02-19",
                    "学历": "本科",
                    "入职日期": "2026-12-01",
                },
            ),
            HrLedgerRecord(
                table_id=table_id,
                record_id="rec3",
                sort_index=2,
                data={
                    "人员": "王五",
                    "岗位": "客服",
                    "所属部门": "运营中心-客服组",
                    "员工状态": "在职",
                    "性别": "男",
                    "出生日期": "1985-12-22",
                    "学历": "",
                    "入职日期": "2018-06-01",
                },
            ),
            HrLedgerRecord(
                table_id=table_id,
                record_id="rec4",
                sort_index=3,
                data={
                    "人员": "赵六",
                    "岗位": "",
                    "所属部门": "",
                    "员工状态": "",
                    "性别": "",
                    "出生日期": "",
                    "学历": "",
                    "入职日期": "",
                },
            ),
        ]
    )
    db.commit()
    headers = _headers("E_HR")

    resp = client.get(
        f"{BASE}/analytics/employees",
        params={"dimension": "status", "value": "在职", "pageNo": 1, "pageSize": 1},
        headers=headers,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] == 2
    assert data["pageSize"] == 1
    assert len(data["employees"]) == 1
    employee = data["employees"][0]
    assert employee["name"] == "张三"
    assert employee["position"] == "运营专员"
    assert employee["department"] == "运营中心-直播部"
    assert employee["status"] == "在职"
    assert employee["gender"] == "女"
    assert employee["education"] == "大专"
    for forbidden in ("联系方式", "身份证号码", "银行卡号"):
        assert forbidden not in employee

    page2 = client.get(
        f"{BASE}/analytics/employees",
        params={"dimension": "status", "value": "在职", "pageNo": 2, "pageSize": 1},
        headers=headers,
    ).json()["data"]
    assert page2["employees"][0]["name"] == "王五"

    cases = [
        ({"dimension": "active"}, ["张三", "王五"]),
        ({"dimension": "probation"}, ["李四"]),
        ({"dimension": "otherStatus"}, ["赵六"]),
        ({"dimension": "gender", "value": "女"}, ["张三"]),
        ({"dimension": "gender", "value": "未填写"}, ["赵六"]),
        ({"dimension": "department", "value": "运营中心"}, ["张三", "王五"]),
        ({"dimension": "departmentDetail", "value": "仓储部-发货组"}, ["李四"]),
        ({"dimension": "constellation", "value": "摩羯座"}, ["张三", "王五"]),
        ({"dimension": "birthdayKnown"}, ["张三", "李四", "王五"]),
        ({"dimension": "birthdayMissing"}, ["赵六"]),
        ({"dimension": "ageRange", "value": "25-30岁"}, ["李四"]),
        ({"dimension": "education", "value": "未填写"}, ["王五", "赵六"]),
        ({"dimension": "educationMissing"}, ["王五", "赵六"]),
        ({"dimension": "all", "keyword": "直播"}, ["张三"]),
    ]
    for params, expected_names in cases:
        response = client.get(f"{BASE}/analytics/employees", params=params, headers=headers)
        assert response.status_code == 200, params
        body = response.json()["data"]
        assert body["total"] == len(expected_names), params
        assert [item["name"] for item in body["employees"]] == expected_names, params

    invalid = client.get(
        f"{BASE}/analytics/employees",
        params={"dimension": "unknown"},
        headers=headers,
    )
    assert invalid.status_code == 400

    for employee_id in ("E_EMP", "E_MGR", "E_LEADER"):
        denied = client.get(
            f"{BASE}/analytics/employees",
            params={"dimension": "all"},
            headers=_headers(employee_id),
        )
        assert denied.status_code == 403
