"""员工全生命周期（入职办理 / 试用提醒 / 转正离职本地联动）测试，2026-12-30。"""

from __future__ import annotations

from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.config import settings
from backend.app.core.db import get_db
from backend.app.domain.models import (
    Base,
    Department,
    Employee,
    HrDepartmentConfig,
    HrLedgerApplyLog,
    HrLedgerRecord,
    ProbationReminderLog,
    SystemAdmin,
)
from backend.app.exceptions import BaseAppError
from backend.app.main import app
from backend.app.routes.auth import _generate_token
from backend.app.routes.v1 import hr_ledger as hr_ledger_routes_module
from backend.app.services.employee_lifecycle import (
    PENDING_TABLE_ID,
    add_months,
    date_to_ms,
    extract_pending_profile,
    list_probations,
    parse_reminder_days,
    sync_local_regularized,
    sync_local_resigned,
)
from backend.app.services.feishu_card import build_probation_reminder_card
from backend.app.services.hr_ledger_apply import (
    PROBATION_TABLE_ID,
    RESIGNATION_TABLE_ID,
    ROSTER_TABLE_ID,
    apply_hr_ledger_changes,
)
from backend.app.services.hr_onboarding import complete_onboarding
from backend.app.services.hr_probation_reminder import run_probation_reminders

BASE = "/v1/hr-ledger"
NOW = datetime(2026, 12, 30, 10, 0, 0)
TS_20261201 = 1796083200000  # 2026-12-01 00:00:00 UTC+8


# ───────────────────────────── helpers ─────────────────────────────


def _headers(employee_id: str) -> dict:
    token, _ = _generate_token(employee_id, employee_id, 1)
    return {"Authorization": f"Bearer {token}"}


class FakeReader:
    def __init__(self, tables: dict[str, list[dict]] | None = None):
        self.tables = {k: [dict(r) for r in v] for k, v in (tables or {}).items()}
        self.updates: list[tuple[str, str, dict]] = []
        self.creates: list[tuple[str, str, dict]] = []
        self.fail_create_with_optional = False
        self.fail_create_always = False
        self.fail_read = False

    def read_bitable_records(self, app_token: str, table_id: str):
        if self.fail_read:
            raise RuntimeError("read failed token=SECRET")
        return [dict(r, fields=dict(r.get("fields") or {})) for r in self.tables.get(table_id, [])]

    def update_bitable_record(self, app_token: str, table_id: str, record_id: str, fields: dict):
        self.updates.append((table_id, record_id, fields))
        for record in self.tables.get(table_id, []):
            if record.get("record_id") == record_id:
                record["fields"].update(fields)
        return {"record_id": record_id, "fields": fields}

    def create_bitable_record(self, app_token: str, table_id: str, fields: dict):
        if self.fail_create_always:
            raise RuntimeError("create failed")
        if self.fail_create_with_optional and "岗位" in fields:
            raise RuntimeError("field 岗位 not writable")
        record_id = f"recNEW{len(self.creates) + 1}"
        self.creates.append((table_id, record_id, fields))
        self.tables.setdefault(table_id, []).append({"record_id": record_id, "fields": dict(fields)})
        return {"record_id": record_id, "fields": fields}


class FakeCardClient:
    def __init__(self):
        self.sent: list[tuple[str, dict]] = []
        self.fail_open_ids: set[str] = set()
        self.closed = False

    def send_card_message(self, receive_id: str, card: dict, *, receive_id_type="open_id", msg_type="interactive"):
        if receive_id in self.fail_open_ids:
            raise RuntimeError("send failed")
        self.sent.append((receive_id, card))
        return {"message_id": f"om_{len(self.sent)}"}

    def close(self):
        self.closed = True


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
            Department(id="D_BIZ", name="AI技术部", active=True),
        ]
    )
    db.add_all(
        [
            Employee(id="E_HR", name="人事专员", department_id="D_HR", feishu_open_id="ou_hr"),
            Employee(id="E_ADMIN", name="系统管理员", feishu_open_id="ou_admin"),
            Employee(id="E_EMP", name="普通员工", department_id="D_BIZ"),
            Employee(id="E_MGR", name="直属上级", department_id="D_BIZ", feishu_open_id="ou_mgr"),
        ]
    )
    db.flush()
    db.add(HrDepartmentConfig(department_id="D_HR", active=True))
    db.add(SystemAdmin(employee_id="E_ADMIN", active=True))
    db.commit()
    return db


def _pending_record(db, record_id="recPENDING1", **data):
    fields = {
        "姓名": "张三",
        "手机号码": "13800138001",
        "岗位": "FDE",
        "入职部门": "AI技术部",
        "预计入职日期": "2026-12-30",
        "试用期（月）": 3,
        "人员": [{"id": "ou_zhangsan", "name": "张三"}],
    }
    fields.update(data)
    db.add(
        HrLedgerRecord(
            table_id=PENDING_TABLE_ID,
            record_id=record_id,
            sort_index=0,
            data=fields,
        )
    )
    db.commit()
    return record_id


def _roster_row(record_id: str, name: str, open_id: str, **extra):
    fields = {
        "人员": [{"id": open_id, "name": name}],
        "员工状态": "在职",
        "岗位": "旧岗位",
        "入职日期": 1704067200000,
        "转正日期": 1711900800000,
        "试用期（月）": 3,
    }
    fields.update(extra)
    return {"record_id": record_id, "fields": fields}


# ───────────────────────── 纯函数 ─────────────────────────


def test_add_months_month_end_clamp():
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2026, 12, 30), 3) == date(2027, 3, 30)
    assert add_months(date(2027, 11, 30), 3) == date(2028, 2, 29)  # 闰年
    assert add_months(date(2026, 10, 31), 3) == date(2027, 1, 31)


def test_parse_reminder_days_default_and_invalid():
    assert parse_reminder_days("15,7,1") == [15, 7, 1]
    assert parse_reminder_days("abc") == [15, 7, 1]
    assert parse_reminder_days("7, 7, 30") == [30, 7]
    assert parse_reminder_days("0,-3") == [15, 7, 1]


def test_extract_pending_profile_masks_masked_mobile():
    profile = extract_pending_profile(
        {
            "待入职姓名": "李四",
            "拟入职岗位": "后端",
            "拟入职部门": "AI技术部",
            "预计到岗日期": "2027-01-05",
            "试用期月数": "6个月",
            "联系方式": "138****8001",
        }
    )
    assert profile["realName"] == "李四"
    assert profile["positionName"] == "后端"
    assert profile["departmentName"] == "AI技术部"
    assert profile["hireDate"] == "2027-01-05"
    assert profile["probationMonths"] == 6
    assert profile["mobile"] == ""  # 脱敏手机号不能用于建号


def test_reminder_card_structure_and_overdue_wording():
    card_due = build_probation_reminder_card(
        name="张三", department_name="AI技术部", position_name="FDE",
        joined_at="2026-12-30", probation_months=3, probation_end_date="2027-03-30",
        days_remaining=15, manager_name="直属上级", url="https://x/system/employee-transfers",
    )
    assert card_due["schema"] == "2.0"
    assert "剩余 15 天" in card_due["header"]["title"]["content"]
    assert "https://x/system/employee-transfers" in str(card_due)
    card_over = build_probation_reminder_card(name="张三", days_remaining=-3, probation_end_date="2026-12-27")
    assert "超期 3 天" in str(card_over)


# ───────────────────────── 入职办理 ─────────────────────────


def test_onboarding_happy_path_creates_account_and_roster_row(db, org, monkeypatch):
    monkeypatch.setattr(settings, "hr_ledger_app_token", "app_token", raising=False)
    pending_id = _pending_record(db)
    reader = FakeReader({ROSTER_TABLE_ID: []})
    result = complete_onboarding(
        db,
        {"pendingRecordId": pending_id, "deptId": "D_BIZ", "directLeaderId": "E_MGR"},
        reader=reader,
        operator_id="E_HR",
        now=NOW,
    )
    assert result["accountCreated"] is True
    assert result["initialPassword"]
    assert result["username"]
    assert result["probationMonths"] == 3
    assert result["hireDate"] == "2026-12-30"
    assert result["probationEndDate"] == "2027-03-30"
    assert result["lifecycleStage"] == "probation"
    assert result["roster"]["status"] == "created"
    assert result["roster"]["match"] == "not_found"

    table_id, record_id, fields = reader.creates[0]
    assert table_id == ROSTER_TABLE_ID
    assert fields["员工状态"] == "试用期"
    assert fields["试用期（月）"] == 3
    assert fields["人员"] == [{"id": "ou_zhangsan"}]
    assert fields["岗位"] == "FDE"
    assert fields["联系方式"] == "13800138001"
    assert fields["所属部门"] == "AI技术部"
    # 真实花名册没有「直属上级」列，不应写入
    assert "直属上级" not in fields

    employee = db.get(Employee, result["employeeId"])
    assert employee.lifecycle_stage == "probation"
    assert employee.probation_months == 3
    assert employee.probation_end_date == date(2027, 3, 30)
    assert employee.joined_at == date(2026, 12, 30)
    assert employee.roster_record_id == record_id
    assert employee.onboarding_record_id == pending_id
    assert employee.force_change_password is True

    log = db.execute(select(HrLedgerApplyLog)).scalar_one()
    assert log.flow == "onboarding"
    assert log.status == "applied"
    assert log.record_id == pending_id
    assert log.target_record_id == record_id

    # 再提交同一待入职记录 → 409
    with pytest.raises(BaseAppError) as exc:
        complete_onboarding(
            db,
            {"pendingRecordId": pending_id, "deptId": "D_BIZ"},
            reader=reader,
            now=NOW,
        )
    assert exc.value.code == "pending_record_already_onboarded"
    assert exc.value.status_code == 409


def test_onboarding_updates_existing_roster_row_only_diff(db, org, monkeypatch):
    monkeypatch.setattr(settings, "hr_ledger_app_token", "app_token", raising=False)
    pending_id = _pending_record(db)
    reader = FakeReader(
        {
            ROSTER_TABLE_ID: [
                _roster_row(
                    "recR1",
                    "张三",
                    "ou_zhangsan",
                    员工状态="试用期",
                    入职日期=date_to_ms(date(2026, 12, 1)),
                    **{"试用期（月）": 3},
                )
            ]
        }
    )
    result = complete_onboarding(
        db,
        {"pendingRecordId": pending_id, "deptId": "D_BIZ", "hireDate": "2026-12-01", "probationMonths": 3},
        reader=reader,
        now=NOW,
    )
    assert result["roster"]["status"] == "updated"
    assert result["roster"]["action"] == "update"
    assert result["roster"]["match"] == "open_id"
    assert len(reader.creates) == 0
    table_id, record_id, diff = reader.updates[0]
    assert (table_id, record_id) == (ROSTER_TABLE_ID, "recR1")
    assert diff == {"转正日期": date_to_ms(date(2027, 3, 1))}
    assert "岗位" not in diff  # 已有行不覆盖岗位等非核心字段

    # 已一致时再办（无 pending 关联同一花名册行的情况）→ skipped already_in_sync
    db.delete(
        db.execute(select(HrLedgerApplyLog)).scalar_one()
    )
    db.commit()
    employee = db.get(Employee, result["employeeId"])
    employee.lifecycle_stage = None
    db.commit()
    again = complete_onboarding(
        db,
        {"deptId": "D_BIZ", "realName": "张三", "mobile": "13800138001", "hireDate": "2026-12-01", "probationMonths": 3},
        reader=reader,
        now=NOW,
    )
    assert again["roster"]["status"] == "skipped"
    assert again["roster"]["error"] == "already_in_sync"
    assert again["accountCreated"] is False
    assert len(reader.updates) == 1


def test_onboarding_roster_failure_keeps_account_and_retry_reuses_it(db, org, monkeypatch):
    monkeypatch.setattr(settings, "hr_ledger_app_token", "app_token", raising=False)
    pending_id = _pending_record(db)
    reader = FakeReader({ROSTER_TABLE_ID: []})
    reader.fail_read = True
    failed = complete_onboarding(
        db, {"pendingRecordId": pending_id, "deptId": "D_BIZ"}, reader=reader, now=NOW
    )
    assert failed["roster"]["status"] == "failed"
    assert failed["accountCreated"] is True
    employee = db.get(Employee, failed["employeeId"])
    assert employee.lifecycle_stage == "probation"
    log = db.execute(select(HrLedgerApplyLog)).scalar_one()
    assert log.status == "failed"
    assert "SECRET" not in (log.last_error or "")

    reader.fail_read = False
    retry = complete_onboarding(
        db, {"pendingRecordId": pending_id, "deptId": "D_BIZ"}, reader=reader, now=NOW
    )
    assert retry["roster"]["status"] == "created"
    assert retry["accountCreated"] is False
    assert retry["initialPassword"] is None
    assert retry["employeeId"] == failed["employeeId"]
    db.refresh(log)
    assert log.status == "applied"
    assert log.attempts == 2
    assert db.get(Employee, retry["employeeId"]).roster_record_id == retry["roster"]["recordId"]


def test_onboarding_optional_field_failure_falls_back_to_core_only(db, org, monkeypatch):
    monkeypatch.setattr(settings, "hr_ledger_app_token", "app_token", raising=False)
    pending_id = _pending_record(db)
    reader = FakeReader({ROSTER_TABLE_ID: []})
    reader.fail_create_with_optional = True
    result = complete_onboarding(
        db, {"pendingRecordId": pending_id, "deptId": "D_BIZ"}, reader=reader, now=NOW
    )
    assert result["roster"]["status"] == "created"
    assert result["roster"]["warnings"]
    assert len(reader.creates) == 1  # 第一次带可选字段被拒，降级为仅核心字段后成功
    core_only = reader.creates[-1][2]
    assert "岗位" not in core_only
    assert core_only["员工状态"] == "试用期"


def test_onboarding_rejects_exited_employee_and_missing_token(db, org, monkeypatch):
    pending_id = _pending_record(db)
    reader = FakeReader({ROSTER_TABLE_ID: []})
    monkeypatch.setattr(settings, "hr_ledger_app_token", "", raising=False)
    with pytest.raises(BaseAppError) as exc:
        complete_onboarding(db, {"pendingRecordId": pending_id, "deptId": "D_BIZ"}, reader=reader, now=NOW)
    assert exc.value.code == "hr_ledger_not_configured"
    assert exc.value.status_code == 400

    monkeypatch.setattr(settings, "hr_ledger_app_token", "app_token", raising=False)
    db.add(
        Employee(
            id="E_OLD", name="张三", mobile="13800138001", employment_status="exited",
            lifecycle_stage="resigned",
        )
    )
    db.commit()
    with pytest.raises(BaseAppError) as exc2:
        complete_onboarding(db, {"pendingRecordId": pending_id, "deptId": "D_BIZ"}, reader=reader, now=NOW)
    assert exc2.value.code == "employee_previously_exited"
    assert exc2.value.status_code == 409
    assert len(reader.creates) == 0


def test_onboarding_matches_existing_local_employee_by_mobile(db, org, monkeypatch):
    monkeypatch.setattr(settings, "hr_ledger_app_token", "app_token", raising=False)
    db.add(Employee(id="E_EXIST", name="张三", mobile="13800138001", department_id="D_BIZ"))
    db.commit()
    pending_id = _pending_record(db)
    reader = FakeReader({ROSTER_TABLE_ID: []})
    result = complete_onboarding(
        db, {"pendingRecordId": pending_id, "deptId": "D_BIZ"}, reader=reader, now=NOW
    )
    assert result["employeeId"] == "E_EXIST"
    assert result["accountCreated"] is False


def test_onboarding_ambiguous_roster_row_returns_409(db, org, monkeypatch):
    monkeypatch.setattr(settings, "hr_ledger_app_token", "app_token", raising=False)
    pending_id = _pending_record(db, 人员=[])
    reader = FakeReader(
        {
            ROSTER_TABLE_ID: [
                {"record_id": "recA", "fields": {"人员": "张三", "员工状态": "在职"}},
                {"record_id": "recB", "fields": {"人员": "张三", "员工状态": "在职"}},
            ]
        }
    )
    with pytest.raises(BaseAppError) as exc:
        complete_onboarding(db, {"pendingRecordId": pending_id, "deptId": "D_BIZ"}, reader=reader, now=NOW)
    assert exc.value.code == "roster_match_ambiguous"
    assert exc.value.status_code == 409
    assert db.execute(select(Employee).where(Employee.name == "张三")).first() is None


# ───────────────────────── 试用期提醒 ─────────────────────────


def _probation_employee(db, *, end: date, name="张三", open_id="ou_zs", manager_id=None, joined=date(2026, 10, 1)):
    emp = Employee(
        id=f"E_{name}",
        name=name,
        feishu_open_id=open_id,
        department_id="D_BIZ",
        manager_id=manager_id,
        employment_status="active",
        account_status="enabled",
        lifecycle_stage="probation",
        probation_months=3,
        joined_at=joined,
        probation_end_date=end,
    )
    db.add(emp)
    db.commit()
    return emp


def test_reminder_milestones_sent_once_with_dedupe(db, org):
    # 2026-12-30 到期：days_left=0 → overdue 里程碑；再验证 15/7/1
    emp15 = _probation_employee(db, end=date(2027, 1, 14), name="甲", open_id="ou_jia", manager_id="E_MGR")
    _probation_employee(db, end=date(2027, 1, 5), name="乙", open_id="ou_yi")  # 6 天，不命中
    client = FakeCardClient()
    result = run_probation_reminders(db, today=date(2026, 12, 30), client=client)
    assert result["status"] == "ok"
    assert result["candidates"] == 2
    assert result["sent"] == 3  # HR(ou_hr) + 人事配置(ou_admin?) + 直属上级(ou_mgr)
    targets = sorted(rid for rid, _ in client.sent)
    assert targets == ["ou_admin", "ou_hr", "ou_mgr"]
    assert len(result["reminders"]) == 1
    assert result["reminders"][0]["milestone"] == "15"

    # 同日再跑 → 幂等不再发
    again = run_probation_reminders(db, today=date(2026, 12, 30), client=client)
    assert again["sent"] == 0
    assert again["reminders"] == []

    # 7 天节点（2027-01-06 到期，today=2026-12-30）
    emp7 = _probation_employee(db, end=date(2027, 1, 6), name="丙", open_id="ou_bing", manager_id="E_MGR")
    r7 = run_probation_reminders(db, today=date(2026, 12, 30), client=client)
    assert [r["employeeId"] for r in r7["reminders"]] == [emp7.id]
    assert r7["reminders"][0]["milestone"] == "7"

    # 1 天节点
    emp1 = _probation_employee(db, end=date(2026, 12, 31), name="丁", open_id="ou_ding")
    r1 = run_probation_reminders(db, today=date(2026, 12, 30), client=client)
    assert r1["reminders"][0]["milestone"] == "1"
    assert emp1.id in [r["employeeId"] for r in r1["reminders"]]

    # overdue 只提醒一次，即使重试失败也不重复发
    emp_over = _probation_employee(db, end=date(2026, 12, 27), name="戊", open_id="ou_wu")
    ro = run_probation_reminders(db, today=date(2026, 12, 30), client=client)
    assert [r["employeeId"] for r in ro["reminders"]] == [emp_over.id]
    assert ro["reminders"][0]["milestone"] == "overdue"
    # 戊已 overdue 提醒过，不再催；但 丁（原 1 天节点已提醒）此时变为 overdue → 首次 overdue 提醒
    ro2 = run_probation_reminders(db, today=date(2027, 1, 3), client=client)
    assert [r["employeeId"] for r in ro2["reminders"]] == ["E_丁"]
    assert ro2["reminders"][0]["milestone"] == "overdue"
    # 次日：只有此前 6 天的「乙」走到 1 天节点
    ro3 = run_probation_reminders(db, today=date(2027, 1, 4), client=client)
    assert [(r["employeeId"], r["milestone"]) for r in ro3["reminders"]] == [("E_乙", "1")]

    # 列表接口字段
    listing = list_probations(db, today=date(2026, 12, 30))
    by_id = {r["id"]: r for r in listing["records"]}
    assert by_id[emp15.id]["daysLeft"] == 15
    assert by_id[emp15.id]["status"] == "normal"  # 15 天 > 7 天
    assert by_id[emp_over.id]["status"] == "overdue"
    assert by_id[emp15.id]["lastRemindedAt"]


def test_reminder_skips_no_open_id_and_retries_failed_up_to_max(db, org, monkeypatch):
    monkeypatch.setattr(settings, "hr_lifecycle_reminder_max_attempts", 2, raising=False)
    # 去掉管理员的 HR 权限，且 HR 未绑定飞书 open_id
    db.query(SystemAdmin).delete()
    hr_emp = db.get(Employee, "E_HR")
    hr_emp.feishu_open_id = None
    db.commit()
    _probation_employee(db, end=date(2027, 1, 14), name="甲", open_id="ou_jia")
    client = FakeCardClient()
    result = run_probation_reminders(db, today=date(2026, 12, 30), client=client)
    kinds = {(r["kind"], r["status"]) for r in result["reminders"][0]["recipients"]}
    assert ("hr", "skipped_no_open_id") in kinds
    assert result["sent"] == 0

    # 发送失败重试到上限（换一位新的试用期员工，避免复用已 skipped_no_open_id 的日志）
    hr_emp.feishu_open_id = "ou_hr"
    db.commit()
    _probation_employee(db, end=date(2027, 1, 14), name="乙", open_id="ou_yi")
    client.fail_open_ids.add("ou_hr")
    first = run_probation_reminders(db, today=date(2026, 12, 30), client=client)
    assert first["failed"] == 1
    second = run_probation_reminders(db, today=date(2026, 12, 30), client=client)
    assert second["failed"] == 1
    third = run_probation_reminders(db, today=date(2026, 12, 30), client=client)
    assert third["failed"] == 0  # 超过 max_attempts 不再尝试
    logs = db.execute(
        select(ProbationReminderLog).where(
            ProbationReminderLog.employee_id == "E_乙",
            ProbationReminderLog.recipient_kind == "hr",
        )
    ).scalars().all()
    assert logs[0].attempts == 2
    assert logs[0].status == "failed"


def test_reminder_dry_run_does_not_send_or_log(db, org):
    _probation_employee(db, end=date(2027, 1, 14), name="甲", open_id="ou_jia")
    client = FakeCardClient()
    result = run_probation_reminders(db, today=date(2026, 12, 30), client=client, dry_run=True)
    assert result["dryRun"] is True
    assert result["reminders"][0]["recipients"]
    assert client.sent == []
    assert db.execute(select(ProbationReminderLog)).first() is None


# ───────────────────────── 本地联动（转正/离职） ─────────────────────────


def test_sync_local_regularized_updates_employee(db, org):
    emp = _probation_employee(db, end=date(2027, 3, 30), name="李凯", open_id="ou_likai")
    result = sync_local_regularized(
        db, open_ids={"ou_likai"}, name="李凯", target_date=date(2026, 12, 1)
    )
    assert result["outcome"] == "updated"
    db.commit()
    db.refresh(emp)
    assert emp.lifecycle_stage == "regular"
    assert emp.regularized_at == date(2026, 12, 1)
    assert emp.probation_end_date == date(2027, 3, 30)  # 已有到期日不覆盖
    again = sync_local_regularized(
        db, open_ids={"ou_likai"}, name="李凯", target_date=date(2026, 12, 1)
    )
    assert again["outcome"] == "skipped"
    assert again["reason"] == "already_in_sync"


def test_sync_local_resigned_disables_once_and_records_handover(db, org):
    emp = _probation_employee(db, end=date(2027, 3, 30), name="李凯", open_id="ou_likai")
    emp.token_version = 3
    db.commit()
    handover = Employee(id="E_HAND", name="交接人", feishu_open_id="ou_hand", department_id="D_BIZ")
    db.add(handover)
    db.commit()
    result = sync_local_resigned(
        db,
        open_ids={"ou_likai"},
        name="李凯",
        leave_date=date(2026, 12, 1),
        handover_ids={"ou_hand"},
        handover_name="",
    )
    assert result["outcome"] == "updated"
    db.commit()
    db.refresh(emp)
    assert emp.lifecycle_stage == "resigned"
    assert emp.employment_status == "exited"
    assert emp.account_status == "disabled"
    assert emp.token_version == 4
    assert emp.resigned_at == date(2026, 12, 1)
    assert emp.handover_to_employee_id == "E_HAND"
    assert emp.handover_to_name == "交接人"
    again = sync_local_resigned(db, open_ids={"ou_likai"}, name="李凯", leave_date=date(2026, 12, 1))
    assert again["outcome"] == "skipped"
    db.commit()
    db.refresh(emp)
    assert emp.token_version == 4  # 不重复递增


def test_apply_links_local_employee_for_probation_and_resignation(db, org):
    emp = Employee(
        id="E_LK", name="李凯", feishu_open_id="ou_likai", department_id="D_BIZ",
        employment_status="active", account_status="enabled", lifecycle_stage="probation",
        probation_months=3, probation_end_date=date(2027, 5, 1), token_version=1,
    )
    db.add(emp)
    db.commit()

    def probation_rec(rid, status="已通过"):
        return {
            "record_id": rid,
            "fields": {
                "申请状态": status,
                "申请人": [{"id": "ou_likai", "name": "李凯"}],
                "转正日期": TS_20261201,
                "完成时间": TS_20261201,
            },
        }

    def resignation_rec(rid, status="已通过"):
        return {
            "record_id": rid,
            "fields": {
                "申请状态": status,
                "申请人": [{"id": "ou_likai", "name": "李凯"}],
                "最后工作日": TS_20261201,
                "工作交接接收人": [{"id": "ou_hand", "name": "交接人"}],
            },
        }

    reader = FakeReader(
        {
            ROSTER_TABLE_ID: [_roster_row("recR1", "李凯", "ou_likai", 员工状态="试用期")],
            PROBATION_TABLE_ID: [probation_rec("recP1")],
            RESIGNATION_TABLE_ID: [],
        }
    )
    result = apply_hr_ledger_changes(db, app_token="app", reader=reader, now=datetime(2026, 12, 26, 14, 0))
    assert result["applied"] == 1
    db.refresh(emp)
    assert emp.lifecycle_stage == "regular"
    assert emp.regularized_at == date(2026, 12, 1)
    change = result["changes"][0]
    assert change["local"]["outcome"] == "updated"

    reader2 = FakeReader(
        {
            ROSTER_TABLE_ID: [_roster_row("recR1", "李凯", "ou_likai", 员工状态="在职")],
            PROBATION_TABLE_ID: [],
            RESIGNATION_TABLE_ID: [resignation_rec("recQ1")],
        }
    )
    result2 = apply_hr_ledger_changes(db, app_token="app", reader=reader2, now=datetime(2026, 12, 26, 15, 0))
    assert result2["applied"] == 1
    db.refresh(emp)
    assert emp.lifecycle_stage == "resigned"
    assert emp.employment_status == "exited"
    assert emp.account_status == "disabled"
    assert emp.token_version == 2
    assert emp.handover_to_name == "交接人"


def test_apply_skipped_already_in_sync_still_syncs_local(db, org):
    emp = Employee(
        id="E_LK", name="李凯", feishu_open_id="ou_likai", department_id="D_BIZ",
        employment_status="active", account_status="enabled", lifecycle_stage="probation",
        probation_end_date=date(2027, 5, 1),
    )
    db.add(emp)
    db.commit()
    reader = FakeReader(
        {
            ROSTER_TABLE_ID: [
                _roster_row("recR1", "李凯", "ou_likai", 员工状态="在职", 转正日期=TS_20261201)
            ],
            PROBATION_TABLE_ID: [
                {
                    "record_id": "recP1",
                    "fields": {
                        "申请状态": "已通过",
                        "申请人": [{"id": "ou_likai", "name": "李凯"}],
                        "转正日期": TS_20261201,
                        "完成时间": TS_20261201,
                    },
                }
            ],
            RESIGNATION_TABLE_ID: [],
        }
    )
    result = apply_hr_ledger_changes(db, app_token="app", reader=reader, now=datetime(2026, 12, 26, 14, 0))
    # 飞书无需写（skipped），但本地联动有更新 → 计入 applied
    assert result["applied"] == 1
    assert result["changes"][0]["local"]["outcome"] == "updated"
    db.refresh(emp)
    assert emp.lifecycle_stage == "regular"
    assert emp.regularized_at == date(2026, 12, 1)


# ───────────────────────── 路由 ─────────────────────────


def test_lifecycle_routes_permissions_and_listing(client, db, org, monkeypatch):
    _probation_employee(db, end=date(2027, 1, 14), name="甲", open_id="ou_jia")
    # 普通员工 403
    assert client.get(f"{BASE}/lifecycle/probations", headers=_headers("E_EMP")).status_code == 403
    assert client.post(f"{BASE}/lifecycle/reminders/run?dryRun=true", headers=_headers("E_EMP")).status_code == 403
    assert client.post(
        f"{BASE}/lifecycle/onboarding", json={"realName": "张三"}, headers=_headers("E_EMP")
    ).status_code == 403
    # HR 可看试用期列表
    resp = client.get(f"{BASE}/lifecycle/probations", headers=_headers("E_HR"))
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] == 1
    assert data["records"][0]["name"] == "甲"
    assert data["records"][0]["probationEndDate"] == "2027-01-14"

    # 手动提醒 dryRun 不需飞书凭证
    def fake_run(*a, **k):
        return {"status": "ok", "dryRun": True, "candidates": 1, "reminders": [], "sent": 0, "failed": 0, "skipped": 0}
    monkeypatch.setattr(hr_ledger_routes_module, "run_probation_reminders", fake_run)
    resp2 = client.post(f"{BASE}/lifecycle/reminders/run?dryRun=true", headers=_headers("E_HR"))
    assert resp2.status_code == 200
    assert resp2.json()["data"]["dryRun"] is True


def test_onboarding_route_requires_hr_ledger_config(client, db, org, monkeypatch):
    monkeypatch.setattr(settings, "hr_ledger_app_token", "", raising=False)
    resp = client.post(
        f"{BASE}/lifecycle/onboarding",
        json={"realName": "张三", "mobile": "13800138001", "deptId": "D_BIZ"},
        headers=_headers("E_HR"),
    )
    assert resp.status_code == 400
    body = resp.json()
    assert "HR_LEDGER_APP_TOKEN" in str(body.get("detail") or body.get("message") or "")


def test_users_list_exposes_lifecycle_fields_and_filter(client, db, org):
    _probation_employee(db, end=date(2027, 1, 14), name="甲", open_id="ou_jia")
    resp = client.get("/v1/system/users?lifecycleStage=probation", headers=_headers("E_HR"))
    assert resp.status_code == 200
    records = resp.json()["data"]["records"]
    assert [r["realName"] for r in records] == ["甲"]
    row = records[0]
    assert row["lifecycleStage"] == "probation"
    assert row["lifecycleStageLabel"] == "试用期"
    assert row["probationEndDate"] == "2027-01-14"
    assert row["joinedAt"] == "2026-10-01"

    all_resp = client.get("/v1/system/users", headers=_headers("E_HR")).json()["data"]["records"]
    labels = {r["realName"]: r["lifecycleStageLabel"] for r in all_resp}
    assert labels["甲"] == "试用期"
    assert labels["普通员工"] == "正式"


def test_extract_pending_profile_real_feishu_columns():
    """真实《待入职信息》表列名：待入职姓名-自动 / 待入职岗位-自动 / 待入职时间-自动(毫秒)。"""
    profile = extract_pending_profile(
        {
            "编号": "5",
            "待入职姓名-自动": "李凯",
            "待入职岗位-自动": "FDE",
            "待入职时间-自动": 1792944000000,  # 2026-10-26 00:00 CST
            "状态确认-手动": "待入职",
        }
    )
    assert profile["realName"] == "李凯"
    assert profile["positionName"] == "FDE"
    assert profile["hireDate"] == "2026-10-26"
    assert profile["pendingStatus"] == "待入职"
    assert profile["departmentName"] == ""
    assert profile["probationMonths"] is None


def test_onboarding_real_pending_row_and_marks_arrived(db, org, monkeypatch):
    """飞书入职产生的待入职行：办理后花名册建行 + 待入职行状态改为「已到岗」。"""
    monkeypatch.setattr(settings, "hr_ledger_app_token", "app_token", raising=False)
    pending_id = _pending_record(
        db,
        **{
            "人员": [],
            "待入职姓名-自动": "梁玉双",
            "待入职岗位-自动": "编导",
            "待入职时间-自动": "2026-12-25",
            "状态确认-手动": "待入职",
        },
    )
    reader = FakeReader({ROSTER_TABLE_ID: []})
    result = complete_onboarding(
        db,
        {"pendingRecordId": pending_id, "mobile": "13800138002", "deptId": "D_BIZ"},
        reader=reader,
        operator_id="E_HR",
        now=NOW,
    )
    assert result["realName"] == "梁玉双"
    assert result["hireDate"] == "2026-12-25"
    assert result["probationEndDate"] == "2027-03-25"
    assert result["positionName"] == "编导"
    table_id, record_id, fields = reader.creates[0]
    assert table_id == ROSTER_TABLE_ID
    assert fields["员工状态"] == "试用期"
    assert fields["入职日期"] == date_to_ms(date(2026, 12, 25))
    assert fields["转正日期"] == date_to_ms(date(2027, 3, 25))
    assert fields["岗位"] == "编导"
    # 没有 open_id → 人员字段不填并给警告
    assert "人员" not in fields
    assert any("人员" in w for w in result["roster"]["warnings"])
    # 待入职信息表状态回写为已到岗
    pending_updates = [u for u in reader.updates if u[0] == PENDING_TABLE_ID]
    assert pending_updates == [(PENDING_TABLE_ID, pending_id, {"状态确认-手动": "已到岗"})]


def test_onboarding_rejects_abandoned_pending_row(db, org, monkeypatch):
    monkeypatch.setattr(settings, "hr_ledger_app_token", "app_token", raising=False)
    pending_id = _pending_record(db, **{"状态确认-手动": "放弃入职"})
    with pytest.raises(BaseAppError) as exc:
        complete_onboarding(
            db,
            {"pendingRecordId": pending_id, "deptId": "D_BIZ", "mobile": "13800138003"},
            reader=FakeReader({ROSTER_TABLE_ID: []}),
            now=NOW,
        )
    assert exc.value.code == "pending_record_abandoned"
    assert exc.value.status_code == 409
