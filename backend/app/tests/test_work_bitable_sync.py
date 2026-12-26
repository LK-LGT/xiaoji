"""业务数据 → 新多维表格同步测试（周报汇报 / 月度考勤核对 / 考勤异议，2026-12-26）。"""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.domain.attendance_period_models import (
    AttendanceMonthDispute,
    AttendanceMonthReconcile,
)
from backend.app.domain.models import Base, Department, Employee
from backend.app.domain.weekly_report_models import (
    WeeklyReport,
    WeeklyReportItem,
    WeeklyReportMetricValue,
)
from backend.app.services.work_bitable_sync import (
    DISPUTE_TABLE,
    RECONCILE_TABLE,
    WEEKLY_TABLE,
    ensure_work_bitable_tables,
    sync_work_bitable,
)

APP_TOKEN = "OqpTestBaseToken"


class FakeBitables:
    """内存版多维表格（表 / 字段 / 记录）。"""

    def __init__(self, tables: dict[str, dict] | None = None):
        self.tables: dict[str, dict] = tables or {}
        self._seq = len(self.tables)

    def list_bitable_tables(self, app_token: str) -> list[dict]:
        return [
            {"table_id": tid, "name": t["name"]} for tid, t in self.tables.items()
        ]

    def list_bitable_fields(self, app_token: str, table_id: str) -> list[dict]:
        return list(self.tables[table_id]["fields"])

    def create_bitable_table(self, app_token: str, name: str, fields=None) -> dict:
        self._seq += 1
        table_id = f"tblNEW{self._seq}"
        stored = []
        for i, f in enumerate(fields or []):
            item = dict(f)
            item["field_id"] = f"fld{self._seq}_{i}"
            stored.append(item)
        self.tables[table_id] = {"name": name, "fields": stored, "records": []}
        return {"table_id": table_id, "name": name}

    def rename_bitable_table(self, app_token: str, table_id: str, name: str) -> dict:
        self.tables[table_id]["name"] = name
        return {"table_id": table_id, "name": name}

    def create_bitable_field(self, app_token: str, table_id: str, field: dict) -> dict:
        item = dict(field)
        item["field_id"] = f"fld{len(self.tables[table_id]['fields'])}_{table_id}"
        self.tables[table_id]["fields"].append(item)
        return item

    def update_bitable_field(
        self, app_token: str, table_id: str, field_id: str, field: dict
    ) -> dict:
        for item in self.tables[table_id]["fields"]:
            if item["field_id"] == field_id:
                item.update(field)
                return item
        return field

    def read_bitable_records(self, app_token: str, table_id: str) -> list[dict]:
        return [dict(r) for r in self.tables[table_id]["records"]]

    def batch_create_bitable_records(self, app_token: str, table_id: str, rows: list[dict]) -> dict:
        created = []
        for row in rows:
            record_id = f"rec{len(self.tables[table_id]['records']) + 1}"
            record = {"record_id": record_id, "fields": dict(row)}
            self.tables[table_id]["records"].append(record)
            created.append(record)
        return {"records": created}

    def batch_update_bitable_records(self, app_token: str, table_id: str, rows: list[dict]) -> dict:
        updated = []
        for row in rows:
            for record in self.tables[table_id]["records"]:
                if record["record_id"] == row["record_id"]:
                    record["fields"].update(row["fields"])
                    updated.append(record)
        return {"records": updated}

    def batch_delete_bitable_records(self, app_token: str, table_id: str, ids: list[str]) -> dict:
        before = len(self.tables[table_id]["records"])
        self.tables[table_id]["records"] = [
            r for r in self.tables[table_id]["records"] if r["record_id"] not in set(ids)
        ]
        return {"records": [{"deleted": True}] * (before - len(self.tables[table_id]["records"]))}


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    session.add_all(
        [
            Department(id="D_AI", name="AI技术部"),
            Employee(id="E_LK", name="李凯", department_id="D_AI"),
            Employee(id="E_HR", name="桂依蕊", department_id="D_AI"),
        ]
    )
    session.flush()
    session.add(
        WeeklyReport(
            id="WR1",
            report_type="department",
            department_id="D_AI",
            reporter_id="E_LK",
            week_key="2026-W52",
            form_type="sheet",
            status="SUBMITTED",
            text_content={"done": "完成多维表格调研", "next": "接入周报"},
            template_snapshot=[
                {"key": "done", "title": "本周完成"},
                {"key": "next", "title": "下周计划"},
            ],
            sheet_url="https://example.feishu.cn/sheets/abc",
            submitted_at=datetime(2026, 12, 26, 18, 0, 0),
            updated_at=datetime(2026, 12, 26, 18, 0, 0),
        )
    )
    session.flush()
    session.add_all(
        [
            WeeklyReportItem(
                report_id="WR1", seq=1, title="多维表格接入", owner="李凯", progress="80%", completion="80"
            ),
            WeeklyReportMetricValue(
                report_id="WR1", metric_key="m1", metric_name="完成率", target="100", unit="%", actual="90"
            ),
            AttendanceMonthReconcile(
                employee_id="E_LK",
                period_key="2026-12",
                status="disputed",
                dispute_count=1,
                updated_at=datetime(2026, 12, 26, 9, 0, 0),
            ),
            AttendanceMonthDispute(
                employee_id="E_LK",
                period_key="2026-12",
                work_date=date(2026, 12, 10),
                reason="forgot_punch",
                note="外出拍摄忘记打卡",
                source="card",
                status="pending",
                created_at=datetime(2026, 12, 25, 10, 0, 0),
            ),
        ]
    )
    session.commit()
    yield session
    session.close()


def test_ensure_creates_three_tables(db):
    reader = FakeBitables()
    ids = ensure_work_bitable_tables(reader, APP_TOKEN)
    assert set(ids) == {WEEKLY_TABLE, RECONCILE_TABLE, DISPUTE_TABLE}
    names = {t["name"] for t in reader.tables.values()}
    assert names == {WEEKLY_TABLE, RECONCILE_TABLE, DISPUTE_TABLE}
    weekly_fields = [f["field_name"] for f in reader.tables[ids[WEEKLY_TABLE]]["fields"]]
    assert "唯一键" in weekly_fields and "周报内容" in weekly_fields


def test_ensure_adopts_blank_default_table():
    blank = FakeBitables(
        {
            "tblDefault": {
                "name": "数据表",
                "fields": [{"field_id": "fldTxt", "field_name": "文本", "type": 1}],
                "records": [{"record_id": "recA", "fields": {"文本": None}}],
            }
        }
    )
    ids = ensure_work_bitable_tables(blank, APP_TOKEN)
    assert ids[WEEKLY_TABLE] == "tblDefault"
    table = blank.tables["tblDefault"]
    assert table["name"] == WEEKLY_TABLE
    assert table["fields"][0]["field_name"] == "唯一键"
    assert table["records"] == []  # 空白默认行被清理
    assert len(blank.tables) == 3


def test_sync_writes_rows_and_is_idempotent(db):
    reader = FakeBitables()
    first = sync_work_bitable(db, reader=reader, app_token=APP_TOKEN)
    assert first["status"] == "ok"
    assert first["tables"][WEEKLY_TABLE] == {"created": 1, "updated": 0, "total": 1}
    assert first["tables"][RECONCILE_TABLE] == {"created": 1, "updated": 0, "total": 1}
    assert first["tables"][DISPUTE_TABLE] == {"created": 1, "updated": 0, "total": 1}

    weekly_id = first["tableIds"][WEEKLY_TABLE]
    weekly_row = reader.tables[weekly_id]["records"][0]["fields"]
    assert weekly_row["唯一键"] == "department:2026-W52:D_AI:E_LK"
    assert weekly_row["部门"] == "AI技术部"
    assert weekly_row["汇报人"] == "李凯"
    assert weekly_row["报告类型"] == "主管周报"
    assert weekly_row["汇报形式"] == "表格汇报"
    assert weekly_row["状态"] == "已提交"
    assert "【本周完成】" in weekly_row["周报内容"]
    assert "【本周事项】" in weekly_row["周报内容"]
    assert "完成率：实际 90%" in weekly_row["周报内容"]

    reconcile_row = reader.tables[first["tableIds"][RECONCILE_TABLE]]["records"][0]["fields"]
    assert reconcile_row["核对状态"] == "有异议"
    assert reconcile_row["异议数"] == 1
    dispute_row = reader.tables[first["tableIds"][DISPUTE_TABLE]]["records"][0]["fields"]
    assert dispute_row["异议类型"] == "忘记打卡"
    assert dispute_row["状态"] == "待处理"
    assert dispute_row["员工"] == "李凯"

    second = sync_work_bitable(db, reader=reader, app_token=APP_TOKEN)
    assert second["tables"][WEEKLY_TABLE] == {"created": 0, "updated": 1, "total": 1}
    assert len(reader.tables[weekly_id]["records"]) == 1


def test_sync_requires_app_token(db):
    reader = FakeBitables()
    result = sync_work_bitable(db, reader=reader, app_token="")
    assert result["status"] == "error"
