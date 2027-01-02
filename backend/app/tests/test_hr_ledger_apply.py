"""审批结果自动回写飞书花名册测试（转正 / 离职，2026-12-26）。"""

from __future__ import annotations

from datetime import datetime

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
    HrLedgerApplyLog,
    HrLedgerRecord,
    SystemAdmin,
)
from backend.app.main import app
from backend.app.routes.auth import _generate_token
from backend.app.routes.v1 import hr_ledger as hr_ledger_routes_module
from backend.app.services.hr_ledger_apply import (
    OFFBOARD_TABLE_ID,
    PROBATION_TABLE_ID,
    RESIGNATION_TABLE_ID,
    ROSTER_TABLE_ID,
    apply_hr_ledger_changes,
)

BASE = "/v1/hr-ledger"
NOW = datetime(2026, 12, 26, 14, 0, 0)
TS_20261201 = 1796083200000  # 2026-12-01 00:00:00 CST


def _headers(employee_id: str) -> dict:
    token, _ = _generate_token(employee_id, employee_id, 1)
    return {"Authorization": f"Bearer {token}"}


class FakeWriteReader:
    def __init__(self, tables: dict[str, list[dict]]):
        self.tables = {key: [dict(r) for r in rows] for key, rows in tables.items()}
        self.updates: list[tuple[str, str, str, dict]] = []
        self.creates: list[tuple[str, str, dict]] = []
        self.failing_tables: set[str] = set()

    def read_bitable_records(self, app_token: str, table_id: str):
        if table_id in self.failing_tables:
            raise RuntimeError("read failed token=SECRET")
        return [dict(r, fields=dict(r.get("fields") or {})) for r in self.tables.get(table_id, [])]

    def update_bitable_record(
        self, app_token: str, table_id: str, record_id: str, fields: dict
    ):
        self.updates.append((table_id, record_id, "", fields))
        for record in self.tables.get(table_id, []):
            if record.get("record_id") == record_id:
                record.setdefault("fields", {}).update(fields)
        return {"record_id": record_id, "fields": fields}

    def create_bitable_record(self, app_token: str, table_id: str, fields: dict):
        record_id = f"recNEW{len(self.creates) + 1}"
        self.creates.append((table_id, record_id, fields))
        self.tables.setdefault(table_id, []).append(
            {"record_id": record_id, "fields": dict(fields)}
        )
        return {"record_id": record_id, "fields": fields}


def _roster_record(record_id: str, name: str, open_id: str, status: str = "试用期", **extra):
    fields = {
        "人员": [{"id": open_id, "name": name}],
        "员工状态": status,
        "岗位": "FDE",
        "所属部门": "AI技术部",
        "入职日期": 1792944000000,
        "转正日期": 1800892800000,
        "性别": "男",
        "身份证号码": "431022200506064219",
        "联系方式": "18673501451",
        "年龄": 21,
        "序号": "8",
    }
    fields.update(extra)
    return {"record_id": record_id, "fields": fields}


def _probation_record(record_id: str, name: str, open_id: str, status: str = "已通过", **extra):
    fields = {
        "申请状态": status,
        "申请人": [{"id": open_id, "name": name}],
        "转正日期": TS_20261201,
        "完成时间": TS_20261201,
        "发起时间": 1795000000000,
    }
    fields.update(extra)
    return {"record_id": record_id, "fields": fields}


def _resignation_record(record_id: str, name: str, open_id: str, status: str = "已通过", **extra):
    fields = {
        "申请状态": status,
        "申请人": [{"id": open_id, "name": name}],
        "最后工作日": TS_20261201,
        "离职原因": "个人原因",
    }
    fields.update(extra)
    return {"record_id": record_id, "fields": fields}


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
            Employee(id="E_HR", name="人事专员", department_id="D_HR"),
            Employee(id="E_ADMIN", name="系统管理员"),
            Employee(id="E_EMP", name="普通员工", department_id="D_BIZ"),
        ]
    )
    db.flush()
    db.add(HrDepartmentConfig(department_id="D_HR", active=True))
    db.add(SystemAdmin(employee_id="E_ADMIN", active=True))
    db.commit()
    return db


def _reader(**tables):
    defaults = {
        ROSTER_TABLE_ID: [
            _roster_record("recROSTER1", "李凯", "ou_likai", "试用期"),
            _roster_record("recROSTER2", "王五", "ou_wangwu", "在职"),
        ],
        OFFBOARD_TABLE_ID: [
            {
                "record_id": "recOFF1",
                "fields": {
                    "人员": "李夏冉",
                    "离职日期": 1797004800000,
                    "员工状态": "已离职",
                },
            }
        ],
        PROBATION_TABLE_ID: [],
        RESIGNATION_TABLE_ID: [],
    }
    defaults.update(tables)
    return FakeWriteReader(defaults)


def test_probation_approved_updates_roster_and_is_idempotent(db):
    reader = _reader(
        **{
            PROBATION_TABLE_ID: [
                _probation_record("recP1", "李凯", "ou_likai"),
                _probation_record("recP2", "李凯", "ou_likai", status="审批中"),
            ]
        }
    )
    result = apply_hr_ledger_changes(db, app_token="app", reader=reader, now=NOW)
    assert result["status"] == "ok"
    assert result["processed"] == 1
    assert result["applied"] == 1
    assert reader.updates == [
        (ROSTER_TABLE_ID, "recROSTER1", "", {"员工状态": "在职", "转正日期": TS_20261201})
    ]

    log = db.execute(select(HrLedgerApplyLog)).scalar_one()
    assert log.status == "applied"
    assert log.record_id == "recP1"
    assert log.flow == "probation"
    assert log.target_record_id == "recROSTER1"
    assert log.attempts == 1
    assert "431022200506064219" not in str(log.summary)

    # 第二轮：已 applied 不再写飞书
    again = apply_hr_ledger_changes(db, app_token="app", reader=reader, now=NOW)
    assert again["processed"] == 0
    assert len(reader.updates) == 1


def test_probation_already_in_sync_is_skipped_without_write(db):
    reader = _reader(
        **{
            ROSTER_TABLE_ID: [
                _roster_record(
                    "recROSTER1",
                    "李凯",
                    "ou_likai",
                    "在职",
                    转正日期=TS_20261201,
                )
            ],
            PROBATION_TABLE_ID: [_probation_record("recP1", "李凯", "ou_likai")],
        }
    )
    result = apply_hr_ledger_changes(db, app_token="app", reader=reader, now=NOW)
    assert result["skipped"] == 1
    assert result["applied"] == 0
    assert reader.updates == []
    log = db.execute(select(HrLedgerApplyLog)).scalar_one()
    assert log.status == "applied"
    assert log.summary["reason"] == "already_in_sync"


def test_resignation_updates_roster_and_creates_offboard_row(db):
    reader = _reader(
        **{
            RESIGNATION_TABLE_ID: [_resignation_record("recR1", "王五", "ou_wangwu")],
        }
    )
    result = apply_hr_ledger_changes(db, app_token="app", reader=reader, now=NOW)
    assert result["status"] == "ok"
    assert result["applied"] == 1
    assert reader.updates == [(ROSTER_TABLE_ID, "recROSTER2", "", {"员工状态": "已离职"})]
    assert len(reader.creates) == 1
    table_id, _record_id, fields = reader.creates[0]
    assert table_id == OFFBOARD_TABLE_ID
    assert fields["人员"] == "王五"
    assert fields["员工状态"] == "已离职"
    assert fields["离职日期"] == TS_20261201
    assert fields["岗位"] == "FDE"
    # 只读列不写
    assert "年龄" not in fields
    assert "序号" not in fields
    assert "转正日期" not in fields

    # 三轮：不重复创建离职表行
    again = apply_hr_ledger_changes(db, app_token="app", reader=reader, now=NOW)
    assert len(reader.creates) == 1
    assert again["processed"] == 0


def test_resignation_skips_existing_offboard_row(db):
    reader = _reader(
        **{
            RESIGNATION_TABLE_ID: [_resignation_record("recR1", "王五", "ou_wangwu")],
            OFFBOARD_TABLE_ID: [
                {
                    "record_id": "recOFF9",
                    "fields": {"人员": "王五", "离职日期": TS_20261201, "员工状态": "已离职"},
                }
            ],
        }
    )
    result = apply_hr_ledger_changes(db, app_token="app", reader=reader, now=NOW)
    assert result["applied"] == 1
    assert reader.creates == []
    assert reader.updates == [(ROSTER_TABLE_ID, "recROSTER2", "", {"员工状态": "已离职"})]


def test_unmatched_applicant_logged_failed_and_retried(db):
    reader = _reader(
        **{
            PROBATION_TABLE_ID: [
                _probation_record("recP9", "不存在的人", "ou_nobody")
            ]
        }
    )
    result = apply_hr_ledger_changes(db, app_token="app", reader=reader, now=NOW)
    assert result["failed"] == 1
    assert result["status"] == "error"
    log = db.execute(select(HrLedgerApplyLog)).scalar_one()
    assert log.status == "failed"
    assert log.last_error and "未在花名册找到申请人" in log.last_error

    # 下一轮会重试（attempts 递增）
    apply_hr_ledger_changes(db, app_token="app", reader=reader, now=NOW)
    db.refresh(log)
    assert log.attempts == 2


def test_dry_run_does_not_write_feishu_or_log(db):
    reader = _reader(
        **{
            PROBATION_TABLE_ID: [_probation_record("recP1", "李凯", "ou_likai")],
            RESIGNATION_TABLE_ID: [_resignation_record("recR1", "王五", "ou_wangwu")],
        }
    )
    result = apply_hr_ledger_changes(
        db, app_token="app", reader=reader, now=NOW, dry_run=True
    )
    # dry-run 内存中模拟了回写，第二轮同一人不会重复 create
    assert result["applied"] == 2
    assert reader.updates == []
    assert reader.creates == []
    assert db.execute(select(HrLedgerApplyLog)).scalars().all() == []


def test_apply_route_dry_run_and_permissions(client, org, monkeypatch):
    calls: list[bool] = []

    def fake_apply(db, *, dry_run=False, now=None):
        calls.append(dry_run)
        return {"status": "ok", "dryRun": dry_run, "processed": 0, "applied": 0}

    monkeypatch.setattr(hr_ledger_routes_module, "apply_from_settings", fake_apply)

    resp = client.post(f"{BASE}/apply?dryRun=true", headers=_headers("E_HR"))
    assert resp.status_code == 200
    assert resp.json()["data"]["dryRun"] is True
    assert calls == [True]

    forbidden = client.post(f"{BASE}/apply", headers=_headers("E_EMP"))
    assert forbidden.status_code == 403


def test_resignation_when_removed_from_roster_updates_existing_offboard_and_local(db):
    """HR 先把人从在职花名册移走（离职表已有行），审批通过后仍应补齐状态并联动本地。"""
    db.add(
        Employee(
            id="E_W5",
            name="王五",
            feishu_open_id="ou_wangwu",
            department_id="D_BIZ",
            position="FDE",
        )
    )
    db.add(
        HrLedgerRecord(
            table_id=OFFBOARD_TABLE_ID,
            record_id="recOFF2",
            sort_index=0,
            data={"人员": "王五", "员工状态": "在职", "离职日期": "2026-12-01"},
        )
    )
    db.commit()
    reader = _reader(
        **{
            ROSTER_TABLE_ID: [],
            OFFBOARD_TABLE_ID: [
                {
                    "record_id": "recOFF2",
                    "fields": {"人员": "王五", "员工状态": "在职", "离职日期": TS_20261201},
                }
            ],
            RESIGNATION_TABLE_ID: [_resignation_record("recR2", "王五", "ou_wangwu")],
        }
    )
    result = apply_hr_ledger_changes(db, app_token="app", reader=reader, now=NOW)
    assert result["status"] == "ok"
    assert result["applied"] == 1
    assert reader.creates == []
    assert reader.updates == [
        (OFFBOARD_TABLE_ID, "recOFF2", "", {"员工状态": "已离职"})
    ]
    log = db.execute(select(HrLedgerApplyLog)).scalar_one()
    assert log.status == "applied"
    assert log.summary["match"] == "offboard_name"
    db.expire_all()
    emp = db.get(Employee, "E_W5")
    assert emp.lifecycle_stage == "resigned"
    assert emp.employment_status == "exited"
    assert emp.account_status == "disabled"
    assert str(emp.resigned_at) == "2026-12-01"
    cached = db.execute(
        select(HrLedgerRecord).where(
            HrLedgerRecord.table_id == OFFBOARD_TABLE_ID,
            HrLedgerRecord.record_id == "recOFF2",
        )
    ).scalar_one()
    assert cached.data["员工状态"] == "已离职"
    assert cached.data["离职日期"] == "2026-12-01"


def test_resignation_missing_from_roster_and_offboard_creates_row_for_local_employee(db):
    """花名册和离职表都没有，但本地有该员工：直接补建离职表行并联动本地。"""
    db.add(Department(id="D_BIZ", name="AI技术部", active=True))
    db.add(
        Employee(
            id="E_W6",
            name="王六",
            feishu_open_id="ou_wangliu",
            department_id="D_BIZ",
            position="FDE",
        )
    )
    db.commit()
    reader = _reader(
        **{
            ROSTER_TABLE_ID: [],
            RESIGNATION_TABLE_ID: [_resignation_record("recR6", "王六", "ou_wangliu")],
        }
    )
    result = apply_hr_ledger_changes(db, app_token="app", reader=reader, now=NOW)
    assert result["status"] == "ok"
    assert result["applied"] == 1
    assert len(reader.creates) == 1
    table_id, _record_id, fields = reader.creates[0]
    assert table_id == OFFBOARD_TABLE_ID
    assert fields["人员"] == "王六"
    assert fields["员工状态"] == "已离职"
    assert fields["离职日期"] == TS_20261201
    assert fields["岗位"] == "FDE"
    assert fields["所属部门"] == "AI技术部"
    cached = db.execute(
        select(HrLedgerRecord).where(
            HrLedgerRecord.table_id == OFFBOARD_TABLE_ID,
            HrLedgerRecord.record_id == "recNEW1",
        )
    ).scalar_one()
    assert cached.data["人员"] == "王六"
    assert cached.data["员工状态"] == "已离职"
    assert cached.data["离职日期"].startswith("2026-12-01")
    db.expire_all()
    emp = db.get(Employee, "E_W6")
    assert emp.lifecycle_stage == "resigned"
    assert emp.account_status == "disabled"
