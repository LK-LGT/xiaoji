"""飞书《员工在职花名册》→ 本地员工对账测试（2026-12-30）。

覆盖：离职/入职/调动/直属上级/试用期同步到本地 Employee（考勤与推送的数据源）、
幂等、dry_run、未匹配与歧义、文本日期容错、考勤提醒跳过离职员工、
LOCAL_ 员工考勤同步的飞书 user_id 映射、路由权限。
"""

from __future__ import annotations

from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.db import get_db
from backend.app.domain.attendance_period_models import AttendanceMonthReconcile
from backend.app.domain.models import (
    Base,
    Department,
    Employee,
    EmployeeDepartment,
    HrDepartmentConfig,
    SystemAdmin,
)
from backend.app.main import app
from backend.app.routes.auth import _generate_token
from backend.app.services import attendance_reconcile as ar
from backend.app.services.attendance_sync import AttendanceSyncService
from backend.app.services.hr_ledger_apply import OFFBOARD_TABLE_ID, ROSTER_TABLE_ID
from backend.app.services.hr_roster_sync import reconcile_local_employees

BASE = "/v1/hr-ledger"
NOW = datetime(2026, 12, 30, 10, 0)
MS_20261201 = 1796083200000  # 2026-12-01 00:00 CST
MS_20261026 = 1792944000000  # 2026-10-26 00:00 CST


class FakeReader:
    def __init__(self, tables: dict[str, list[dict]]):
        self.tables = tables

    def read_bitable_records(self, app_token: str, table_id: str):
        return [dict(r, fields=dict(r.get("fields") or {})) for r in self.tables.get(table_id, [])]


def _roster(record_id: str, name: str, open_id: str | None, status: str = "试用期", **extra):
    fields: dict = {"员工状态": status}
    if open_id:
        fields["人员"] = [{"id": open_id, "name": name}]
    else:
        fields["人员"] = name
    fields.update(extra)
    return {"record_id": record_id, "fields": fields}


def _headers(employee_id: str) -> dict:
    token, _ = _generate_token(employee_id, employee_id, 1)
    return {"Authorization": f"Bearer {token}"}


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


def _org(db):
    db.add_all(
        [
            Department(id="D_OLD", name="旧部门", active=True),
            Department(id="D_AI", name="AI技术部", active=True),
            Department(id="D_HR", name="人事行政部", active=True),
        ]
    )
    db.add_all(
        [
            Employee(id="E_HR", name="人事专员", department_id="D_HR"),
            Employee(id="E_ADMIN", name="系统管理员"),
            Employee(id="E_EMP", name="普通员工", department_id="D_AI"),
            Employee(id="E_MGR", name="直属领导", department_id="D_AI"),
        ]
    )
    db.flush()
    db.add(HrDepartmentConfig(department_id="D_HR", active=True))
    db.add(SystemAdmin(employee_id="E_ADMIN", active=True))
    db.commit()


# ── 离职 ─────────────────────────────────────────────────────


def test_resigned_roster_row_disables_local_employee(db):
    _org(db)
    emp = Employee(
        id="LOCAL_zhangsan",
        name="张三",
        feishu_open_id="ou_zs",
        mobile="13800000001",
        department_id="D_AI",
        employment_status="active",
        account_status="enabled",
        token_version=1,
    )
    db.add(emp)
    db.commit()
    reader = FakeReader(
        {
            ROSTER_TABLE_ID: [
                _roster(
                    "rec1",
                    "张三",
                    "ou_zs",
                    "已离职",
                    所属部门="AI技术部",
                    岗位="FDE",
                )
            ],
            OFFBOARD_TABLE_ID: [
                {
                    "record_id": "recOFF1",
                    "fields": {
                        "人员": [{"id": "ou_zs", "name": "张三"}],
                        "离职日期": MS_20261201,
                        "工作交接接收人": [{"id": "ou_mgr", "name": "直属领导"}],
                    },
                }
            ],
        }
    )

    result = reconcile_local_employees(db, app_token="app", reader=reader, now=NOW)

    db.refresh(emp)
    assert result["status"] == "ok"
    assert result["matched"] == 1
    assert result["updated"] == 1
    assert emp.employment_status == "exited"
    assert emp.account_status == "disabled"
    assert emp.token_version == 2
    assert emp.lifecycle_stage == "resigned"
    assert emp.resigned_at == date(2026, 12, 1)
    assert emp.handover_to_employee_id == "E_MGR"
    assert emp.handover_to_name == "直属领导"
    assert emp.roster_record_id == "rec1"


def test_offboard_only_employee_removed_from_roster_is_marked_resigned(db):
    """已从《在职花名册》移出、只保留在《离职表》里的员工也要同步为离职（2027-01-02 李夏冉）。"""
    _org(db)
    emp = Employee(
        id="LOCAL_lixr",
        name="李夏冉",
        feishu_open_id="ou_lxr",
        department_id="D_HR",
        employment_status="active",
        account_status="enabled",
        token_version=1,
    )
    db.add(emp)
    db.commit()
    reader = FakeReader(
        {
            ROSTER_TABLE_ID: [],
            OFFBOARD_TABLE_ID: [
                {
                    "record_id": "recOFF2",
                    "fields": {
                        "人员": "李夏冉",
                        "员工状态": "已离职",
                        "离职日期": MS_20261201,
                    },
                }
            ],
        }
    )

    dry = reconcile_local_employees(db, app_token="app", reader=reader, now=NOW, dry_run=True)
    db.refresh(emp)
    assert dry["matched"] == 1
    assert emp.employment_status == "active"

    result = reconcile_local_employees(db, app_token="app", reader=reader, now=NOW)
    db.refresh(emp)
    assert result["status"] == "ok"
    assert result["matched"] == 1
    assert result["updated"] == 1
    assert result["changes"][0]["matchedBy"].startswith("offboard:")
    assert emp.employment_status == "exited"
    assert emp.lifecycle_stage == "resigned"
    assert emp.resigned_at == date(2026, 12, 1)
    assert emp.account_status == "disabled"
    assert emp.token_version == 2

    again = reconcile_local_employees(db, app_token="app", reader=reader, now=NOW)
    assert again["updated"] == 0
    assert again["unchanged"] == 1


# ── 入职 / 调动 / 直属上级 / 试用期 ─────────────────────────────


def test_probation_row_updates_department_manager_and_probation(db):
    _org(db)
    emp = Employee(
        id="LOCAL_lisi",
        name="李四",
        feishu_open_id="ou_ls",
        department_id="D_OLD",
        employment_status="active",
        account_status="enabled",
        token_version=1,
        position="助理",
    )
    db.add(emp)
    db.add(EmployeeDepartment(employee_id=emp.id, department_id="D_OLD", is_primary=True))
    db.commit()
    reader = FakeReader(
        {
            ROSTER_TABLE_ID: [
                _roster(
                    "rec2",
                    "李四",
                    "ou_ls",
                    "试用期",
                    所属部门="AI技术部",
                    岗位="FDE",
                    入职日期=MS_20261026,
                    转正日期=MS_20261201,
                    直属上级=[{"id": "ou_mgr", "name": "直属领导"}],
                    **{"试用期（月）": 3},
                )
            ],
            OFFBOARD_TABLE_ID: [],
        }
    )

    result = reconcile_local_employees(db, app_token="app", reader=reader, now=NOW)

    db.refresh(emp)
    assert result["updated"] == 1
    assert emp.department_id == "D_AI"
    assert emp.manager_id == "E_MGR"
    assert emp.position == "FDE"
    assert emp.joined_at == date(2026, 10, 26)
    assert emp.lifecycle_stage == "probation"
    assert emp.probation_months == 3
    assert emp.probation_end_date == date(2026, 12, 1)
    memberships = db.execute(
        select(EmployeeDepartment).where(EmployeeDepartment.employee_id == emp.id)
    ).scalars().all()
    assert [(m.department_id, m.is_primary) for m in memberships] == [("D_AI", True)]

    # 幂等：再次对账无变化
    second = reconcile_local_employees(db, app_token="app", reader=reader, now=NOW)
    assert second["updated"] == 0
    assert second["unchanged"] == 1


def test_regular_row_marks_regularized_and_rehire_keeps_account_disabled(db):
    _org(db)
    emp = Employee(
        id="OLD_wangwu",
        name="王五",
        feishu_open_id="ou_ww",
        department_id="D_AI",
        employment_status="exited",
        account_status="disabled",
        token_version=2,
    )
    db.add(emp)
    db.commit()
    reader = FakeReader(
        {
            ROSTER_TABLE_ID: [
                _roster(
                    "rec3",
                    "王五",
                    "ou_ww",
                    "在职",
                    所属部门="AI技术部",
                    入职日期="2026-10-26",
                    转正日期="2026-12-01",
                )
            ],
            OFFBOARD_TABLE_ID: [],
        }
    )

    result = reconcile_local_employees(db, app_token="app", reader=reader, now=NOW)

    db.refresh(emp)
    assert emp.employment_status == "active"
    assert emp.account_status == "disabled"  # 再入职账号保持停用，等 HR 启用
    assert emp.lifecycle_stage == "regular"
    assert emp.regularized_at == date(2026, 12, 1)
    assert emp.probation_end_date == date(2026, 12, 1)
    assert any("rehire_account_disabled" in w for w in result["warnings"])


def test_text_formula_dates_and_masked_mobile_still_match_by_open_id(db):
    _org(db)
    emp = Employee(
        id="LOCAL_ww",
        name="王五",
        feishu_open_id="ou_ww",
        department_id="D_AI",
        employment_status="active",
        account_status="enabled",
        token_version=1,
    )
    db.add(emp)
    db.commit()
    reader = FakeReader(
        {
            ROSTER_TABLE_ID: [
                _roster(
                    "rec4",
                    "王五",
                    "ou_ww",
                    "试用期",
                    所属部门="不存在的部门",
                    入职日期="2026-10-26 00:00:00",
                    联系方式="138****0000",
                    **{"试用期（月）": "3"},
                )
            ],
            OFFBOARD_TABLE_ID: [],
        }
    )

    result = reconcile_local_employees(db, app_token="app", reader=reader, now=NOW)

    db.refresh(emp)
    assert emp.joined_at == date(2026, 10, 26)
    assert emp.probation_months == 3
    assert emp.probation_end_date == date(2027, 1, 26)
    assert any("department_not_found" in w for w in result["warnings"])


# ── 未匹配 / 歧义 / dry_run ───────────────────────────────────


def test_unmatched_and_ambiguous_rows_are_reported_not_created(db):
    _org(db)
    db.add_all(
        [
            Employee(id="A1", name="同名", employment_status="active", account_status="enabled"),
            Employee(id="A2", name="同名", employment_status="active", account_status="enabled"),
        ]
    )
    db.commit()
    reader = FakeReader(
        {
            ROSTER_TABLE_ID: [
                _roster("rec5", "新人甲", None, "试用期"),
                _roster("rec6", "同名", None, "在职"),
            ],
            OFFBOARD_TABLE_ID: [],
        }
    )

    result = reconcile_local_employees(db, app_token="app", reader=reader, now=NOW)

    assert result["matched"] == 0
    assert result["updated"] == 0
    reasons = {item["name"]: item["reason"] for item in result["unmatched"]}
    assert reasons == {"新人甲": "not_found", "同名": "ambiguous_name"}
    assert db.query(Employee).count() == 6  # 不自动建档


def test_dry_run_reports_changes_without_writing(db):
    _org(db)
    emp = Employee(
        id="LOCAL_zs",
        name="张三",
        feishu_open_id="ou_zs",
        department_id="D_AI",
        employment_status="active",
        account_status="enabled",
        token_version=1,
    )
    db.add(emp)
    db.commit()
    reader = FakeReader(
        {
            ROSTER_TABLE_ID: [_roster("rec7", "张三", "ou_zs", "已离职")],
            OFFBOARD_TABLE_ID: [],
        }
    )

    result = reconcile_local_employees(
        db, app_token="app", reader=reader, now=NOW, dry_run=True
    )

    db.refresh(emp)
    assert result["dryRun"] is True
    assert result["updated"] == 1
    assert result["changes"][0]["changes"]["employment_status"] == "exited"
    assert emp.employment_status == "active"
    assert emp.account_status == "enabled"


# ── 考勤：不再给离职员工催办 ─────────────────────────────────


class _FakeCardClient:
    def __init__(self):
        self.sent: list[tuple[str, dict]] = []

    def send_card_message(self, receive_id: str, card: dict, **kwargs):
        self.sent.append((receive_id, card))
        return {"message_id": f"m{len(self.sent)}"}


def test_reconcile_remind_skips_resigned_and_disabled_employee(db):
    from backend.app.tests.attendance_notice_test_utils import add_employee

    add_employee(db, id="E1", name="在职员工", open_id="ou_1")
    resigned = add_employee(db, id="E2", name="离职员工", open_id="ou_2")
    resigned.employment_status = "exited"
    resigned.account_status = "disabled"
    db.commit()
    ar.get_or_create_reconcile(db, "E1", "2026-11")
    ar.get_or_create_reconcile(db, "E2", "2026-11")
    client = _FakeCardClient()

    result = ar.run_reconcile_stage(
        db, "remind", "2026-11", now=datetime(2026, 12, 5, 10, 0), client=client
    )

    assert result["sent"] == 1
    assert result["skipped"] == 1
    assert [receive_id for receive_id, _ in client.sent] == ["ou_1"]
    db.expire_all()
    rows = {
        row.employee_id: row
        for row in db.query(AttendanceMonthReconcile).filter_by(period_key="2026-11").all()
    }
    assert rows["E1"].status == "reminded"
    assert rows["E2"].status == "pending"


# ── 考勤同步：LOCAL_ 员工用飞书 user_id 拉取并映射回本地 id ───────


def test_attendance_sync_maps_feishu_user_id_back_to_local_employee(db):
    _org(db)
    local = Employee(
        id="LOCAL_newbie",
        name="新人乙",
        feishu_user_id="u_feishu_1",
        feishu_open_id="ou_newbie",
        department_id="D_AI",
        employment_status="active",
        account_status="enabled",
        token_version=1,
    )
    db.add(local)
    db.commit()

    class _SyncClient:
        def __init__(self):
            self.requested: list[list[str]] = []

        def fetch_attendance_tasks(self, user_ids, start_date, end_date, need_overtime_result=True):
            self.requested.append(list(user_ids))
            return [
                {
                    "user_id": "u_feishu_1",
                    "day": "20261229",
                    "records": [
                        {
                            "check_in_result": "Normal",
                            "check_out_result": "Normal",
                        }
                    ],
                }
            ]

    sync_client = _SyncClient()
    service = AttendanceSyncService(db, sync_client)  # type: ignore[arg-type]
    report = service.sync(
        date(2026, 12, 29),
        date(2026, 12, 29),
        employee_ids=[local.id],
        generate_evidence=False,
    )

    assert "u_feishu_1" in sync_client.requested[0]
    assert "LOCAL_newbie" not in sync_client.requested[0]
    assert report.inserted == 1
    from backend.app.domain.models import AttendanceRecord

    record = db.execute(select(AttendanceRecord)).scalars().one()
    assert record.employee_id == "LOCAL_newbie"


# ── 路由权限 ─────────────────────────────────────────────────


def test_roster_sync_route_requires_employee_admin(client, db):
    _org(db)
    resp = client.post(f"{BASE}/lifecycle/roster-sync", headers=_headers("E_EMP"))
    assert resp.status_code == 403

    resp = client.post(f"{BASE}/lifecycle/roster-sync", headers=_headers("E_HR"))
    assert resp.status_code == 400
    assert "HR_LEDGER_APP_TOKEN" in resp.json()["detail"]


# ── 调度轮次自动对账 ──────────────────────────────────────────


def test_scheduler_run_once_reconciles_roster(db, monkeypatch):
    from backend.app.services import hr_ledger_scheduler as sched

    monkeypatch.setattr(sched.settings, "hr_ledger_apply_enabled", False)
    _org(db)
    emp = Employee(
        id="LOCAL_zs",
        name="张三",
        feishu_open_id="ou_zs",
        department_id="D_AI",
        employment_status="active",
        account_status="enabled",
        token_version=1,
    )
    db.add(emp)
    db.commit()

    class SchedulerReader(FakeReader):
        def list_bitable_fields(self, app_token: str, table_id: str):
            return [{"field_name": "姓名", "type": 1}]

    reader = SchedulerReader(
        {
            ROSTER_TABLE_ID: [
                _roster("rec1", "张三", "ou_zs", "已离职", 岗位="FDE"),
            ],
            OFFBOARD_TABLE_ID: [
                {
                    "record_id": "recOFF1",
                    "fields": {
                        "人员": [{"id": "ou_zs", "name": "张三"}],
                        "离职日期": MS_20261201,
                    },
                },
            ],
        }
    )

    result = sched.run_once(db=db, reader=reader, app_token="app", now=NOW)

    db.refresh(emp)
    assert result["rosterSync"]["status"] == "ok"
    assert result["rosterSync"]["updated"] == 1
    assert emp.employment_status == "exited"
    assert emp.account_status == "disabled"


def test_department_full_path_matches_local_leaf_name(db):
    """花名册所属部门是完整路径（运营中心-运营部-抖店小组），本地只有末级部门名。"""
    db.add_all(
        [
            Department(id="D_YYZX", name="运营中心", active=True),
            Department(id="D_YY", name="运营部", active=True, parent_id="D_YYZX"),
            Department(id="D_DD", name="抖店小组", active=True, parent_id="D_YY"),
            Department(id="D_CS", name="商品中心", active=True),
            Department(id="D_BF", name="版房", active=True, parent_id="D_CS"),
            Department(id="D_ZY", name="纸样组", active=True, parent_id="D_BF"),
        ]
    )
    db.commit()
    emp = Employee(
        id="LOCAL_lisi",
        name="李四",
        feishu_open_id="ou_ls",
        employment_status="active",
        account_status="enabled",
        token_version=1,
    )
    db.add(emp)
    db.commit()
    reader = FakeReader(
        {
            ROSTER_TABLE_ID: [
                _roster("rec1", "李四", "ou_ls", "在职", 所属部门="运营中心-运营部-抖店小组", 岗位="运营"),
                _roster("rec2", "李四", "ou_ls", "在职", 所属部门="商品中心-版房-纸样组", 岗位="纸样师"),
            ],
            OFFBOARD_TABLE_ID: [],
        }
    )

    result = reconcile_local_employees(db, app_token="app", reader=reader, now=NOW)

    db.refresh(emp)
    assert result["status"] == "ok"
    assert not any("department_not_found" in w for w in result["warnings"])
    assert emp.department_id == "D_ZY"


def test_department_suffix_path_matches_when_local_hierarchy_shorter(db):
    db.add_all(
        [
            Department(id="D_YY", name="运营部", active=True),
            Department(id="D_DD", name="抖店小组", active=True, parent_id="D_YY"),
        ]
    )
    db.commit()
    emp = Employee(
        id="LOCAL_wangwu",
        name="王五",
        feishu_open_id="ou_ww",
        employment_status="active",
        account_status="enabled",
        token_version=1,
    )
    db.add(emp)
    db.commit()
    reader = FakeReader(
        {
            ROSTER_TABLE_ID: [
                _roster("rec1", "王五", "ou_ww", "在职", 所属部门="运营中心-运营部-抖店小组"),
            ],
            OFFBOARD_TABLE_ID: [],
        }
    )

    result = reconcile_local_employees(db, app_token="app", reader=reader, now=NOW)

    db.refresh(emp)
    assert emp.department_id == "D_DD"
    assert not any("department_not_found" in w for w in result["warnings"])
