"""转正/离职审批实例实时穿透台账测试（2026-12-26）。"""

from __future__ import annotations

import json
from datetime import datetime

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.domain.models import Base, HrLedgerRecord, HrLedgerTable
from backend.app.services.hr_ledger_approval import (
    APPROVAL_LEDGER_SPECS,
    RECORD_ID_PREFIX,
    decide_approval_task,
    get_approval_detail,
    sync_approval_ledger,
)
from backend.app.services.hr_ledger_apply import (
    PROBATION_TABLE_ID,
    RESIGNATION_TABLE_ID,
)

NOW = datetime(2026, 12, 26, 14, 30, 0)
PROBATION_CODE = next(
    s["approval_code"] for s in APPROVAL_LEDGER_SPECS if s["flow"] == "probation"
)
RESIGNATION_CODE = next(
    s["approval_code"] for s in APPROVAL_LEDGER_SPECS if s["flow"] == "resignation"
)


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


class FakeApprovalClient:
    def __init__(self, instances: dict[str, dict]):
        self.instances = instances
        self.names = {"ou_likai": "李凯", "ou_lin": "林雅静", "ou_gui": "桂依蕊"}
        self.list_calls: list[dict] = []
        self.detail_calls: list[str] = []
        self.decision_calls: list[dict] = []

    def _request(self, method: str, path: str, params=None, json=None):
        if path in ("/approval/v4/tasks/approve", "/approval/v4/tasks/reject"):
            self.decision_calls.append(
                {"path": path, "params": dict(params or {}), "json": dict(json or {})}
            )
            instance = self.instances[json["instance_code"]]
            for task in instance.get("task_list") or []:
                if task.get("id") == json["task_id"]:
                    task["status"] = "APPROVED" if path.endswith("approve") else "REJECTED"
            instance["status"] = "APPROVED" if path.endswith("approve") else "REJECTED"
            instance["end_time"] = "1798260345000"
            return {}
        if path == "/approval/v4/instances":
            self.list_calls.append(dict(params or {}))
            code = (params or {}).get("approval_code")
            ids = [
                key
                for key, value in self.instances.items()
                if value.get("approval_code") == code
            ]
            return {"instance_code_list": ids, "has_more": False}
        if path.startswith("/approval/v4/instances/"):
            instance_id = path.rsplit("/", 1)[1]
            self.detail_calls.append(instance_id)
            value = self.instances.get(instance_id)
            if value is None:
                raise RuntimeError(f"instance not found: {instance_id}")
            return value
        raise AssertionError(f"unexpected path: {path}")

    def fetch_employee(self, open_id: str):
        return {"name": self.names.get(open_id, "")}


def _probation_form(applicant="ou_likai", dept="AI技术部", position="FDE"):
    return json.dumps(
        [
            {
                "name": "申请人部门",
                "type": "department",
                "value": [{"name": dept, "open_id": "od_dept"}],
            },
            {
                "name": "申请人",
                "type": "contact",
                "value": [],
                "open_ids": [applicant],
            },
            {"name": "职位", "type": "input", "value": position},
            {"name": "入职日期", "type": "date", "value": "2026-10-26T00:00:00+08:00"},
            {"name": "转正日期", "type": "date", "value": "2026-12-26T00:00:00+08:00"},
            {"name": "试用期工作总结", "type": "textarea", "value": "工作总结"},
            {"name": "备注", "type": "textarea", "value": ""},
        ],
        ensure_ascii=False,
    )


def _resignation_form():
    return json.dumps(
        [
            {
                "name": "申请人部门",
                "type": "department",
                "value": [{"name": "AI技术部", "open_id": "od_dept"}],
            },
            {"name": "申请人", "type": "contact", "value": [], "open_ids": ["ou_likai"]},
            {"name": "申请人岗位", "type": "input", "value": "FDE"},
            {"name": "最后工作日", "type": "date", "value": "2027-01-15T00:00:00+08:00"},
            {"name": "离职原因", "type": "textarea", "value": "个人原因"},
            {
                "name": "工作交接接收人",
                "type": "contact",
                "value": [],
                "open_ids": ["ou_gui"],
            },
            {
                "name": "交接清单文档、账号密码台账、资产等",
                "type": "attachmentV2",
                "value": [{"name": "交接清单.xlsx"}],
            },
        ],
        ensure_ascii=False,
    )


def _instance(
    code: str,
    approval_code: str,
    *,
    status: str = "PENDING",
    serial: str = "202612260010",
    end_time: str = "0",
    form: str | None = None,
    tasks: list[dict] | None = None,
) -> dict:
    return {
        "approval_code": approval_code,
        "instance_code": code,
        "approval_name": "转正申请" if approval_code == PROBATION_CODE else "离职申请",
        "serial_number": serial,
        "status": status,
        "start_time": "1798260333421",  # 2026-12-26 12:45 CST
        "end_time": end_time,
        "form": form if form is not None else _probation_form(),
        "task_list": (
            tasks
            if tasks is not None
            else [
                {
                    "id": "T1",
                    "status": "PENDING",
                    "node_name": "审批",
                    "open_id": "ou_lin",
                }
            ]
        ),
    }


def _rows(db, table_id):
    return (
        db.execute(
            select(HrLedgerRecord)
            .where(HrLedgerRecord.table_id == table_id)
            .order_by(HrLedgerRecord.sort_index.asc())
        )
        .scalars()
        .all()
    )


def test_pending_creates_row_and_is_idempotent(db):
    client = FakeApprovalClient(
        {"I001": _instance("I001", PROBATION_CODE)}
    )
    summary = sync_approval_ledger(db, client=client, now=NOW)
    assert summary["status"] == "ok"
    assert summary["created"] == 1
    assert summary["pending"] == 1
    rows = _rows(db, PROBATION_TABLE_ID)
    assert len(rows) == 1
    row = rows[0]
    assert row.record_id == f"{RECORD_ID_PREFIX}I001"
    data = row.data
    assert data["申请编号"] == "202612260010"
    assert data["申请状态"] == "审批中"
    assert data["审批流程"] == "转正申请"
    assert data["申请人"] == "李凯"
    assert data["发起人"] == "李凯"
    assert data["申请人部门"] == "AI技术部"
    assert data["发起人部门"] == "AI技术部"
    assert data["职位"] == "FDE"
    assert data["入职日期"] == "2026-10-26"
    assert data["转正日期"] == "2026-12-26"
    assert data["试用期工作总结"] == "工作总结"
    assert data["发起时间"] == "2026-12-26 12:45"
    assert data["完成时间"] == ""
    assert data["当前处理人"] == "林雅静"
    assert data["审批节点"] == "审批"
    # 列表查询必须用毫秒时间戳
    assert int(client.list_calls[0]["start_time"]) == int(NOW.timestamp() * 1000) - 180 * 86_400_000

    table = db.get(HrLedgerTable, PROBATION_TABLE_ID)
    assert table is not None and table.record_count == 1
    assert "申请状态" in table.columns

    again = sync_approval_ledger(db, client=client, now=NOW)
    assert again["created"] == 0
    assert again["updated"] == 0
    assert again["removed"] == 0
    assert len(_rows(db, PROBATION_TABLE_ID)) == 1


def test_approved_updates_api_row(db):
    instance = _instance("I001", PROBATION_CODE)
    client = FakeApprovalClient({"I001": instance})
    sync_approval_ledger(db, client=client, now=NOW)

    instance["status"] = "APPROVED"
    instance["end_time"] = "1798260345000"
    instance["task_list"] = [
        {"status": "APPROVED", "node_name": "审批", "open_id": "ou_lin"}
    ]
    summary = sync_approval_ledger(db, client=client, now=NOW)
    assert summary["approved"] == 1
    assert summary["updated"] == 1
    data = _rows(db, PROBATION_TABLE_ID)[0].data
    assert data["申请状态"] == "已通过"
    assert data["完成时间"] == "2026-12-26 12:45"
    assert data["当前处理人"] == ""
    assert data["审批节点"] == ""


def test_merges_into_existing_bitable_row(db):
    db.add_all(
        [
            HrLedgerTable(
                table_id=PROBATION_TABLE_ID,
                name="转正申请-自动数据",
                columns=["申请编号", "申请状态", "SourceID"],
                record_count=1,
            ),
            HrLedgerRecord(
                table_id=PROBATION_TABLE_ID,
                record_id="recBITABLE1",
                sort_index=0,
                data={
                    "申请编号": "202612260010",
                    "申请状态": "审批中",
                    "SourceID": "Nzcx",
                    "当前处理人": "林雅静",
                },
                synced_at=NOW,
            ),
        ]
    )
    db.commit()
    instance = _instance("I001", PROBATION_CODE, status="APPROVED", end_time="1798260345000")
    client = FakeApprovalClient({"I001": instance})
    summary = sync_approval_ledger(db, client=client, now=NOW)
    assert summary["created"] == 0
    assert summary["updated"] == 1
    rows = _rows(db, PROBATION_TABLE_ID)
    assert [r.record_id for r in rows] == ["recBITABLE1"]
    data = rows[0].data
    assert data["申请状态"] == "已通过"
    assert data["完成时间"] == "2026-12-26 12:45"
    assert data["SourceID"] == "Nzcx"  # 多维表格原字段保留
    assert data["申请人"] == "李凯"
    # 合并后列自动补全
    table = db.get(HrLedgerTable, PROBATION_TABLE_ID)
    assert "申请人" in table.columns
    assert table.record_count == 1


def test_api_row_removed_when_bitable_row_arrives(db):
    client = FakeApprovalClient({"I001": _instance("I001", PROBATION_CODE)})
    sync_approval_ledger(db, client=client, now=NOW)
    assert len(_rows(db, PROBATION_TABLE_ID)) == 1

    db.add(
        HrLedgerRecord(
            table_id=PROBATION_TABLE_ID,
            record_id="recBITABLE1",
            sort_index=0,
            data={"申请编号": "202612260010", "申请状态": "审批中"},
            synced_at=NOW,
        )
    )
    db.commit()
    summary = sync_approval_ledger(db, client=client, now=NOW)
    assert summary["removed"] == 1
    rows = _rows(db, PROBATION_TABLE_ID)
    assert [r.record_id for r in rows] == ["recBITABLE1"]
    assert rows[0].data["申请人"] == "李凯"
    assert db.get(HrLedgerTable, PROBATION_TABLE_ID).record_count == 1


def test_rejected_maps_status(db):
    client = FakeApprovalClient(
        {
            "I002": _instance(
                "I002",
                PROBATION_CODE,
                status="REJECTED",
                serial="202612260011",
                end_time="1798260345000",
            )
        }
    )
    sync_approval_ledger(db, client=client, now=NOW)
    data = _rows(db, PROBATION_TABLE_ID)[0].data
    assert data["申请状态"] == "已拒绝"


def test_resignation_flow_row(db):
    instance = _instance(
        "I003",
        RESIGNATION_CODE,
        serial="202612260020",
        form=_resignation_form(),
    )
    client = FakeApprovalClient({"I003": instance})
    summary = sync_approval_ledger(db, client=client, now=NOW)
    assert summary["status"] == "ok"
    rows = _rows(db, RESIGNATION_TABLE_ID)
    assert len(rows) == 1
    data = rows[0].data
    assert data["申请编号"] == "202612260020"
    assert data["审批流程"] == "离职申请"
    assert data["申请状态"] == "审批中"
    assert data["申请人"] == "李凯"
    assert data["申请人岗位"] == "FDE"
    assert data["最后工作日"] == "2027-01-15"
    assert data["离职原因"] == "个人原因"
    assert data["工作交接接收人"] == "桂依蕊"
    assert data["交接清单文档、账号密码台账、资产等"] == "交接清单.xlsx"


def test_single_flow_failure_keeps_other_flow(db):
    class PartialClient(FakeApprovalClient):
        def _request(self, method: str, path: str, params=None, json=None):
            if path.startswith("/approval/v4/instances/") and path.endswith("IBAD"):
                raise RuntimeError("approval api timeout")
            return super()._request(method, path, params=params, json=json)

    client = PartialClient(
        {
            "IBAD": _instance("IBAD", RESIGNATION_CODE, serial="202612260030", form=_resignation_form()),
            "I001": _instance("I001", PROBATION_CODE),
        }
    )
    summary = sync_approval_ledger(db, client=client, now=NOW)
    assert summary["status"] == "partial"
    assert len(summary["errors"]) == 1
    assert len(_rows(db, PROBATION_TABLE_ID)) == 1
    assert len(_rows(db, RESIGNATION_TABLE_ID)) == 0


def test_get_approval_detail_by_instance_code(db):
    client = FakeApprovalClient({"I001": _instance("I001", PROBATION_CODE)})
    detail = get_approval_detail(
        db,
        client=client,
        table_id=PROBATION_TABLE_ID,
        instance_code=f"{RECORD_ID_PREFIX}I001",
    )
    assert detail is not None
    assert detail["instanceCode"] == "I001"
    assert detail["serialNumber"] == "202612260010"
    assert detail["status"] == "PENDING"
    assert detail["statusLabel"] == "审批中"
    assert detail["applicant"] == "李凯"
    assert detail["approvalName"] == "转正申请"
    form = {item["name"]: item["value"] for item in detail["form"]}
    assert form["申请人"] == "李凯"
    assert form["申请人部门"] == "AI技术部"
    assert form["转正日期"] == "2026-12-26"
    assert detail["tasks"][0]["nodeName"] == "审批"
    assert detail["tasks"][0]["approver"] == "林雅静"
    assert detail["tasks"][0]["statusLabel"] == "审批中"
    assert client.detail_calls == ["I001"]


def test_get_approval_detail_by_serial(db):
    client = FakeApprovalClient(
        {
            "I001": _instance("I001", PROBATION_CODE, serial="202612260001"),
            "I002": _instance("I002", PROBATION_CODE, serial="202612260010"),
        }
    )
    detail = get_approval_detail(
        db,
        client=client,
        table_id=PROBATION_TABLE_ID,
        serial="202612260010",
    )
    assert detail is not None
    assert detail["instanceCode"] == "I002"


def test_get_approval_detail_unknown(db):
    client = FakeApprovalClient({})
    assert (
        get_approval_detail(
            db, client=client, table_id=PROBATION_TABLE_ID, serial="999"
        )
        is None
    )
    with pytest.raises(ValueError):
        get_approval_detail(db, client=client, table_id="tblOther", serial="999")


def test_detail_marks_can_decide_for_pending_approver(db):
    client = FakeApprovalClient({"I001": _instance("I001", PROBATION_CODE)})
    detail = get_approval_detail(
        db,
        client=client,
        table_id=PROBATION_TABLE_ID,
        serial="202612260010",
        viewer_open_id="ou_lin",
    )
    task = detail["tasks"][0]
    assert task["taskId"] == "T1"
    assert task["approverOpenId"] == "ou_lin"
    assert task["canDecide"] is True

    other = get_approval_detail(
        db,
        client=client,
        table_id=PROBATION_TABLE_ID,
        serial="202612260010",
        viewer_open_id="ou_other",
    )
    assert other["tasks"][0]["canDecide"] is False


def test_decide_approve_updates_ledger(db, monkeypatch):
    from backend.app.services import hr_ledger_approval as mod

    monkeypatch.setattr(mod.settings, "hr_ledger_apply_enabled", False)
    client = FakeApprovalClient({"I001": _instance("I001", PROBATION_CODE)})
    sync_approval_ledger(db, client=client, now=NOW)
    assert _rows(db, PROBATION_TABLE_ID)[0].data["申请状态"] == "审批中"

    detail = decide_approval_task(
        db,
        client=client,
        table_id=PROBATION_TABLE_ID,
        action="approve",
        approver_open_id="ou_lin",
        instance_code="I001",
        comment="同意转正",
        operator_id="E_HR",
        now=NOW,
    )
    assert client.decision_calls == [
        {
            "path": "/approval/v4/tasks/approve",
            "params": {"user_id_type": "open_id"},
            "json": {
                "approval_code": PROBATION_CODE,
                "instance_code": "I001",
                "user_id": "ou_lin",
                "task_id": "T1",
                "comment": "同意转正",
                "form": _probation_form(),
            },
        }
    ]
    assert detail["status"] == "APPROVED"
    assert detail["statusLabel"] == "已通过"
    assert detail["tasks"][0]["canDecide"] is False
    row_data = _rows(db, PROBATION_TABLE_ID)[0].data
    assert row_data["申请状态"] == "已通过"
    assert row_data["完成时间"] == "2026-12-26 12:45"
    assert detail["apply"] is None


def test_decide_reject_sets_rejected(db, monkeypatch):
    from backend.app.services import hr_ledger_approval as mod

    monkeypatch.setattr(mod.settings, "hr_ledger_apply_enabled", False)
    client = FakeApprovalClient({"I001": _instance("I001", PROBATION_CODE)})
    sync_approval_ledger(db, client=client, now=NOW)
    detail = decide_approval_task(
        db,
        client=client,
        table_id=PROBATION_TABLE_ID,
        action="reject",
        approver_open_id="ou_lin",
        instance_code="I001",
        comment="材料不全",
        now=NOW,
    )
    assert client.decision_calls[0]["path"] == "/approval/v4/tasks/reject"
    assert detail["status"] == "REJECTED"
    assert detail["statusLabel"] == "已拒绝"
    assert _rows(db, PROBATION_TABLE_ID)[0].data["申请状态"] == "已拒绝"


def test_decide_non_approver_forbidden(db):
    client = FakeApprovalClient({"I001": _instance("I001", PROBATION_CODE)})
    sync_approval_ledger(db, client=client, now=NOW)
    with pytest.raises(PermissionError):
        decide_approval_task(
            db,
            client=client,
            table_id=PROBATION_TABLE_ID,
            action="approve",
            approver_open_id="ou_other",
            instance_code="I001",
            now=NOW,
        )
    assert client.decision_calls == []


def test_decide_finished_instance_rejected(db):
    client = FakeApprovalClient(
        {"I001": _instance("I001", PROBATION_CODE, status="APPROVED", end_time="1798260345000")}
    )
    sync_approval_ledger(db, client=client, now=NOW)
    with pytest.raises(ValueError):
        decide_approval_task(
            db,
            client=client,
            table_id=PROBATION_TABLE_ID,
            action="approve",
            approver_open_id="ou_lin",
            instance_code="I001",
            now=NOW,
        )
    assert client.decision_calls == []
