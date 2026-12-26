"""多部门差异化考勤规则：配置服务 / API / 消费方一致性（2026-12-18）。"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.db import get_db
from backend.app.domain.models import (
    AttendanceRecord,
    Base,
    Department,
    Employee,
    EmployeeDepartment,
    Evidence,
    HrDepartmentConfig,
    SystemAdmin,
)
from backend.app.domain.shift_models import EmployeeShiftDay
from backend.app.main import app
from backend.app.services import (
    attendance_evidence,
    attendance_management,
    attendance_stats,
    evidence_service,
)
from backend.app.services import attendance_judgment as judgment
from backend.app.services import attendance_period_notice as period_notice
from backend.app.services import attendance_rule_config as config
from backend.app.services.attendance_sync import AttendanceSyncService
from backend.app.tests.conftest import make_auth_headers

UTC8 = timezone(timedelta(hours=8))
DAY = date(2026, 12, 10)


def _ts(day: date, hh: int, mm: int = 0, ss: int = 0) -> int:
    return int(datetime(day.year, day.month, day.day, hh, mm, ss, tzinfo=UTC8).timestamp())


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
def org(db):
    db.add_all(
        [
            Department(id="D_HR", name="人事行政部", active=True),
            Department(id="D_OPS", name="运营中心", active=True),
            Department(id="D_OPS_SUB", name="运营部", parent_id="D_OPS", active=True),
            Department(id="D_DOUDIAN", name="抖店小组", parent_id="D_OPS_SUB", active=True),
            Department(id="D_BUYER", name="买手部", active=True, leader_id="E_BUY_LEAD"),
            Department(id="D_CS", name="客服部", active=True, leader_id="E_CS_LEAD"),
            Department(id="D_CS_SUB", name="客服小组", parent_id="D_CS", active=True),
            Department(id="D_OTHER", name="其他部门", active=True),
        ]
    )
    db.flush()
    people = [
        Employee(id="E_HR", name="HR负责人", department_id="D_HR"),
        Employee(id="E_ADMIN", name="管理员"),
        Employee(id="E_OPS", name="运营专员", department_id="D_DOUDIAN"),
        Employee(id="E_BUY", name="买手", department_id="D_BUYER"),
        Employee(id="E_BUY_LEAD", name="买手主管", department_id="D_BUYER"),
        Employee(id="E_CS", name="客服", department_id="D_CS_SUB"),
        Employee(id="E_CS_LEAD", name="客服主管", department_id="D_CS"),
        Employee(id="E_OTHER", name="外部员工", department_id="D_OTHER"),
    ]
    for p in people:
        p.employment_status = "active"
        p.account_status = "enabled"
        db.add(p)
    db.flush()
    for emp_id, dept_id in (
        ("E_HR", "D_HR"),
        ("E_OPS", "D_DOUDIAN"),
        ("E_BUY", "D_BUYER"),
        ("E_BUY_LEAD", "D_BUYER"),
        ("E_CS", "D_CS_SUB"),
        ("E_CS_LEAD", "D_CS"),
        ("E_OTHER", "D_OTHER"),
    ):
        db.add(EmployeeDepartment(employee_id=emp_id, department_id=dept_id, is_primary=True))
    db.add(HrDepartmentConfig(department_id="D_HR", active=True))
    db.add(SystemAdmin(employee_id="E_ADMIN", active=True))
    db.commit()
    return db


DEFAULT_PAYLOAD = {
    "rules": [
        {
            "rule_key": "flex_office_ops",
            "rule_name": "办公/运营弹性班",
            "rule_type": "flex_time",
            "config": {
                "start": "10:00",
                "end": "19:00",
                "late_grace_until": "10:30",
                "required_minutes": 540,
                "leader_late_buffer": {"max_count": 5, "max_minutes": 30},
            },
            "enabled": True,
            "sort_order": 1,
            "departments": [
                {"department_id": "D_OPS_SUB", "leader_exempt": False},
            ],
        },
        {
            "rule_key": "buyers_fixed",
            "rule_name": "买手固定班",
            "rule_type": "fixed_time",
            "config": {
                "start": "11:00",
                "end": "20:00",
                "late_buffer": {"max_count": 5, "max_minutes": 30},
            },
            "enabled": True,
            "sort_order": 2,
            "departments": [{"department_id": "D_BUYER", "leader_exempt": True}],
        },
        {
            "rule_key": "cs_buffer",
            "rule_name": "客服排班缓冲",
            "rule_type": "monthly_buffer",
            "config": {"late_buffer": {"max_count": 5, "max_minutes": 30}},
            "enabled": True,
            "sort_order": 3,
            "departments": [{"department_id": "D_CS", "leader_exempt": False}],
        },
    ]
}


@pytest.fixture()
def client(org):
    def override_get_db():
        yield org

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_rules_api_requires_hr_or_admin(client, org):
    emp_headers = make_auth_headers(org, "E_OPS")
    assert client.get("/v1/attendance/rules", headers=emp_headers).status_code == 403
    hr_headers = make_auth_headers(org, "E_HR")
    resp = client.get("/v1/attendance/rules", headers=hr_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["rules"] == []
    names = {d["name"] for d in data["unassigned_departments"]}
    assert "运营中心" in names


def test_rules_api_put_and_resolution(client, org):
    hr_headers = make_auth_headers(org, "E_HR")
    resp = client.put("/v1/attendance/rules", json=DEFAULT_PAYLOAD, headers=hr_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert len(data["rules"]) == 3
    # 运营部已绑定，其下级抖店小组不再列为未绑定
    unassigned = {d["name"] for d in data["unassigned_departments"]}
    assert "抖店小组" not in unassigned
    assert "运营中心" in unassigned

    book = config.load_rule_book(org)
    ops = org.get(Employee, "E_OPS")
    rule = config.resolve_employee_rule(ops, ops.department_id, book)
    assert rule.rule_type == judgment.RULE_FLEX_TIME
    assert rule.late_grace_until_minute == 630
    assert rule.late_buffer is None

    buyer = org.get(Employee, "E_BUY")
    assert config.resolve_employee_rule(buyer, buyer.department_id, book).rule_type == judgment.RULE_FIXED_TIME
    # 主管：flex/fixed 用固定班 + 月度缓冲；leader_exempt 直接免打卡
    lead = org.get(Employee, "E_BUY_LEAD")
    assert config.resolve_employee_rule(lead, lead.department_id, book).rule_type == judgment.RULE_EXEMPT
    cs_lead = org.get(Employee, "E_CS_LEAD")
    assert config.resolve_employee_rule(cs_lead, cs_lead.department_id, book).rule_type == judgment.RULE_MONTHLY_BUFFER
    legacy = org.get(Employee, "E_OTHER")
    assert config.resolve_employee_rule(legacy, legacy.department_id, book).is_legacy


def test_rules_api_put_validation(client, org):
    hr_headers = make_auth_headers(org, "E_HR")
    # 祖先后代重叠
    payload = {
        "rules": [
            {
                "rule_key": "a",
                "rule_name": "A",
                "rule_type": "hours_only",
                "config": {},
                "departments": [{"department_id": "D_CS", "leader_exempt": False}],
            },
            {
                "rule_key": "b",
                "rule_name": "B",
                "rule_type": "hours_only",
                "config": {},
                "departments": [{"department_id": "D_CS_SUB", "leader_exempt": False}],
            },
        ]
    }
    resp = client.put("/v1/attendance/rules", json=payload, headers=hr_headers)
    assert resp.status_code == 400
    assert "上下级" in resp.json()["detail"]

    # 重复绑定
    payload["rules"][1]["departments"][0]["department_id"] = "D_CS"
    resp = client.put("/v1/attendance/rules", json=payload, headers=hr_headers)
    assert resp.status_code == 400
    # 非法时间
    bad = {
        "rules": [
            {
                "rule_key": "x",
                "rule_name": "X",
                "rule_type": "fixed_time",
                "config": {"start": "25:99", "end": "19:00"},
                "departments": [],
            }
        ]
    }
    resp = client.put("/v1/attendance/rules", json=bad, headers=hr_headers)
    assert resp.status_code == 400
    # 不存在的部门
    bad["rules"][0]["rule_type"] = "hours_only"
    bad["rules"][0]["config"] = {}
    bad["rules"][0]["departments"] = [{"department_id": "NOPE"}]
    resp = client.put("/v1/attendance/rules", json=bad, headers=hr_headers)
    assert resp.status_code == 400
    # 校验失败不落库
    assert client.get("/v1/attendance/rules", headers=hr_headers).json()["data"]["rules"] == []


def test_no_shift_excludes_configured_departments(client, org):
    config.replace_rules(org, DEFAULT_PAYLOAD, operator_id="E_HR")
    org.commit()
    ids = period_notice.no_shift_department_ids(org)
    # 默认名单里的版房/直播部/仓储部/客服部：只有客服部在库 → 已配置不再算无排班
    assert "D_CS" not in ids
    assert "D_CS_SUB" not in ids


def test_anomalies_view_engine_and_manual_merge(client, org):
    config.replace_rules(org, DEFAULT_PAYLOAD, operator_id="E_HR")
    org.commit()
    # 运营专员 12-01、12-02 迟到 12 分钟：弹性班无缓冲 → 2 天迟到
    for d in (date(2026, 12, 1), date(2026, 12, 2)):
        org.add(
            AttendanceRecord(
                employee_id="E_OPS",
                work_date=d,
                shift_seq=0,
                task_shift_type=0,
                check_in_result="Normal",
                check_out_result="Normal",
                check_in_time=_ts(d, 10, 42),
                check_out_time=_ts(d, 20, 0),
                anomaly_types=["late"],
            )
        )
        org.add(
            EmployeeShiftDay(employee_id="E_OPS", work_date=d, shift_id="S", is_workday=True)
        )
    org.commit()
    view = attendance_evidence.effective_attendance_view(org, "E_OPS", "2026-12")
    assert [item["type"] for item in view] == ["late"]
    assert view[0]["count"] == 2
    assert view[0]["disclaimer"] == evidence_service.ATTENDANCE_DISCLAIMER

    hr_headers = make_auth_headers(org, "E_HR")
    resp = client.get(
        "/v1/attendance/anomalies",
        params={"employee_id": "E_OPS", "period": "2026-12"},
        headers=hr_headers,
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["anomalies"][0]["count"] == 2

    # 手工补录 count=5 合并取较大值
    evidence_service.record_attendance_anomalies(
        org,
        [
            evidence_service.AnomalyInput(
                employee_id="E_OPS",
                period="2026-12",
                anomaly_type=evidence_service.AttendanceAnomalyType.LATE,
                count=5,
            )
        ],
        manual=True,
    )
    org.commit()
    merged = attendance_evidence.effective_attendance_view(org, "E_OPS", "2026-12")
    assert merged[0]["count"] == 5
    assert "手工补录" in merged[0]["summary"]


def test_dashboard_uses_engine_for_configured_departments(org):
    config.replace_rules(org, DEFAULT_PAYLOAD, operator_id="E_HR")
    org.commit()
    # 客服 12-10 迟到 5 分钟：缓冲内 → 正常；主管免打卡不计
    timestamps = []
    for emp_id, dept_id in (
        ("E_CS", "D_CS_SUB"),
        ("E_CS_LEAD", "D_CS"),
        ("E_OPS", "D_DOUDIAN"),
        ("E_BUY_LEAD", "D_BUYER"),
    ):
        timestamps.append((emp_id, dept_id))
    org.add(
        EmployeeShiftDay(employee_id="E_CS", work_date=DAY, shift_id="S", is_workday=True)
    )
    org.add(
        EmployeeShiftDay(employee_id="E_OPS", work_date=DAY, shift_id="S", is_workday=True)
    )
    org.add(
        EmployeeShiftDay(employee_id="E_BUY_LEAD", work_date=DAY, shift_id="S", is_workday=True)
    )
    org.add(
        EmployeeShiftDay(employee_id="E_CS_LEAD", work_date=DAY, shift_id="S", is_workday=True)
    )
    tz = datetime.now().astimezone().tzinfo
    s_in = int(datetime(2026, 12, 10, 9, 0, tzinfo=tz).timestamp())
    s_out = int(datetime(2026, 12, 10, 18, 0, tzinfo=tz).timestamp())
    org.add_all(
        [
            AttendanceRecord(
                employee_id="E_CS",
                work_date=DAY,
                shift_seq=0,
                task_shift_type=0,
                check_in_result="Normal",
                check_out_result="Normal",
                check_in_time=s_in + 300,
                check_out_time=s_out,
                check_in_shift_time=s_in,
                check_out_shift_time=s_out,
                anomaly_types=["late"],
            ),
            AttendanceRecord(
                employee_id="E_CS_LEAD",
                work_date=DAY,
                shift_seq=0,
                task_shift_type=0,
                check_in_result="Normal",
                check_out_result="Normal",
                anomaly_types=[],
            ),
            AttendanceRecord(
                employee_id="E_OPS",
                work_date=DAY,
                shift_seq=0,
                task_shift_type=0,
                check_in_result="Normal",
                check_out_result="Normal",
                check_in_time=_ts(DAY, 10, 40),
                check_out_time=_ts(DAY, 19, 40),
                anomaly_types=["late"],
            ),
            AttendanceRecord(
                employee_id="E_BUY_LEAD",
                work_date=DAY,
                shift_seq=0,
                task_shift_type=0,
                check_in_result="NoNeedCheck",
                check_out_result="NoNeedCheck",
                anomaly_types=["leave"],
            ),
        ]
    )
    org.commit()
    data = attendance_management.build_management_dashboard(org, DAY)
    statuses = {r["employee_id"]: r["status"] for r in data["records"]}
    assert statuses["E_CS"] == "正常"
    assert statuses["E_OPS"] == "迟到"
    assert statuses["E_CS_LEAD"] == "缺卡" or statuses["E_CS_LEAD"] != "正常"
    # 买手主管免打卡：计入应出勤与实际出勤
    summary = data["summary"]
    assert summary["expected_count"] >= 3
    assert summary["actual_count"] >= 3
    assert all(a["employee_id"] != "E_BUY_LEAD" for a in data["abnormal_employees"])
    ex_lead_status = statuses.get("E_BUY_LEAD") or None
    assert ex_lead_status in (None, "免打卡")


def test_stats_uses_engine(org):
    config.replace_rules(org, DEFAULT_PAYLOAD, operator_id="E_HR")
    org.commit()
    for d in (date(2026, 12, 1), date(2026, 12, 2)):
        org.add(
            AttendanceRecord(
                employee_id="E_OPS",
                work_date=d,
                shift_seq=0,
                task_shift_type=0,
                check_in_result="Normal",
                check_out_result="Normal",
                check_in_time=_ts(d, 10, 42),
                check_out_time=_ts(d, 20, 0),
                anomaly_types=["late"],
            )
        )
        org.add(
            EmployeeShiftDay(employee_id="E_OPS", work_date=d, shift_id="S", is_workday=True)
        )
    org.commit()
    summary = attendance_stats.AttendanceStatisticsService(org).summarize(
        "E_OPS", date(2026, 12, 1), date(2026, 12, 31)
    )
    assert summary.anomaly_counts == {"late": 2}


def test_fallback_to_legacy_when_schedule_data_missing(org):
    """生产未同步排班（employee_shift_day 为空）时：配置员工回退旧口径，不再全员未排班。"""
    config.replace_rules(org, DEFAULT_PAYLOAD, operator_id="E_HR")
    org.add(
        AttendanceRecord(
            employee_id="E_OPS",
            work_date=DAY,
            shift_seq=0,
            task_shift_type=0,
            check_in_result="Normal",
            check_out_result="Normal",
            check_in_time=_ts(DAY, 10, 40),
            check_out_time=_ts(DAY, 19, 40),
            anomaly_types=["late"],
        )
    )
    org.commit()
    # 无排班：引擎跳过，证据/明细/统计均回退旧口径
    assert config.load_month_judgments(
        org,
        [org.get(Employee, "E_OPS")],
        config.load_rule_book(org),
        DAY.year,
        DAY.month,
        today=DAY,
    ) == {}
    assert attendance_evidence.compute_effective_counts(
        org, org.get(Employee, "E_OPS"), "D_DOUDIAN", DAY.year, DAY.month
    ) is None
    assert attendance_evidence.effective_types_by_day(
        org, org.get(Employee, "E_OPS"), DAY, DAY
    ) is None

    data = attendance_management.build_management_dashboard(org, DAY)
    statuses = {r["employee_id"]: r["status"] for r in data["records"]}
    assert statuses["E_OPS"] == "迟到"
    assert "E_OPS" in {r["employee_id"] for r in data["drilldowns"]["expected_count"]}
    assert data["summary"]["expected_count"] >= 1
    assert data["schedule_fallback"] is True
    assert data["schedule_fallback_employee_count"] >= 1
    assert "旧口径" in (data["schedule_fallback_notice"] or "")

    summary = attendance_stats.AttendanceStatisticsService(org).summarize(
        "E_OPS", DAY, DAY
    )
    assert summary.anomaly_counts == {"late": 1}


def test_position_exempt_hosts_need_no_punch(org):
    """岗位=主播免打卡（全局，不依赖部门绑定）；同部门其它岗位不受影响。"""
    payload = {
        "rules": [
            *DEFAULT_PAYLOAD["rules"],
            {
                "rule_key": "exempt_positions",
                "rule_name": "岗位免打卡",
                "rule_type": "exempt",
                "config": {"positions": ["主播"]},
                "enabled": True,
                "sort_order": 9,
                "departments": [],
            },
        ]
    }
    config.replace_rules(org, payload, operator_id="E_HR")
    org.add(Employee(id="E_HOST", name="主播小王", position="主播", department_id="D_OTHER"))
    org.flush()
    org.add(
        EmployeeShiftDay(employee_id="E_HOST", work_date=DAY, shift_id="S", is_workday=True)
    )
    # 主播当天没有任何打卡
    org.commit()

    rule = config.resolve_employee_rule(
        org.get(Employee, "E_HOST"), "D_OTHER", config.load_rule_book(org)
    )
    assert rule.rule_type == judgment.RULE_EXEMPT

    data = attendance_management.build_management_dashboard(org, DAY)
    record = next(r for r in data["records"] if r["employee_id"] == "E_HOST")
    assert record["status"] == "免打卡"
    assert record["anomaly_types"] == []
    expected_ids = {r["employee_id"] for r in data["drilldowns"]["expected_count"]}
    actual_ids = {r["employee_id"] for r in data["drilldowns"]["actual_count"]}
    assert "E_HOST" in expected_ids
    assert "E_HOST" in actual_ids
    assert all(r["employee_id"] != "E_HOST" for r in data["abnormal_employees"])

    summary = attendance_stats.AttendanceStatisticsService(org).summarize(
        "E_HOST", DAY, DAY
    )
    assert summary.anomaly_counts == {}


def test_position_exempt_covers_buyer_and_business_leads(org):
    """买手主管、商务主管、主播免打卡；同部门普通买手仍需打卡。"""
    payload = {
        "rules": [
            *DEFAULT_PAYLOAD["rules"],
            {
                "rule_key": "exempt_positions",
                "rule_name": "岗位免打卡",
                "rule_type": "exempt",
                "config": {"positions": ["主播", "买手主管", "商务主管"]},
                "enabled": True,
                "sort_order": 9,
                "departments": [],
            },
        ]
    }
    config.replace_rules(org, payload, operator_id="E_HR")
    people = [
        ("E_HOST2", "主播小李", "主播"),
        ("E_BUY_LEAD2", "买手主管安娜", "买手主管"),
        ("E_BIZ_LEAD", "商务主管李宝", "商务主管"),
        ("E_BUYER", "普通买手", "买手"),
    ]
    for emp_id, name, position in people:
        org.add(Employee(id=emp_id, name=name, position=position, department_id="D_OTHER"))
    org.flush()
    for emp_id, _name, _position in people:
        org.add(
            EmployeeShiftDay(
                employee_id=emp_id, work_date=DAY, shift_id="S", is_workday=True
            )
        )
    # 所有人当天没有任何打卡
    org.commit()

    book = config.load_rule_book(org)
    for emp_id in ("E_HOST2", "E_BUY_LEAD2", "E_BIZ_LEAD"):
        rule = config.resolve_employee_rule(
            org.get(Employee, emp_id), "D_OTHER", book
        )
        assert rule.rule_type == judgment.RULE_EXEMPT, emp_id

    buyer_rule = config.resolve_employee_rule(
        org.get(Employee, "E_BUYER"), "D_OTHER", book
    )
    assert buyer_rule.rule_type != judgment.RULE_EXEMPT

    data = attendance_management.build_management_dashboard(org, DAY)
    records = {r["employee_id"]: r for r in data["records"]}
    for emp_id in ("E_HOST2", "E_BUY_LEAD2", "E_BIZ_LEAD"):
        assert records[emp_id]["status"] == "免打卡"
        assert records[emp_id]["anomaly_types"] == []
        summary = attendance_stats.AttendanceStatisticsService(org).summarize(
            emp_id, DAY, DAY
        )
        assert summary.anomaly_counts == {}
    abnormal_ids = {r["employee_id"] for r in data["abnormal_employees"]}
    for emp_id in ("E_HOST2", "E_BUY_LEAD2", "E_BIZ_LEAD"):
        assert emp_id not in abnormal_ids


def test_dashboard_counts_pending_today_late_while_status_stays_pending(org):
    """当日只打上班卡且已迟到：明细仍为待打下班卡，但迟到计数与名单要实时反映。"""
    config.replace_rules(org, DEFAULT_PAYLOAD, operator_id="E_HR")
    today = date.today()
    org.add(
        EmployeeShiftDay(employee_id="E_OPS", work_date=today, shift_id="S", is_workday=True)
    )
    org.add(
        AttendanceRecord(
            employee_id="E_OPS",
            work_date=today,
            shift_seq=0,
            task_shift_type=0,
            check_in_result="Late",
            check_out_result="Todo",
            check_in_time=_ts(today, 10, 45),
            check_out_time=None,
            anomaly_types=[],
        )
    )
    org.commit()

    data = attendance_management.build_management_dashboard(org, today)
    summary = data["summary"]
    assert summary["expected_count"] == 1
    assert summary["actual_count"] == 1
    assert summary["late_count"] == 1
    assert {row["employee_id"] for row in data["drilldowns"]["late_count"]} == {"E_OPS"}
    abnormal = {row["employee_id"]: row for row in data["abnormal_employees"]}
    assert abnormal["E_OPS"]["status"] == "迟到"
    assert abnormal["E_OPS"]["anomaly_types"] == ["late"]
    record = next(r for r in data["records"] if r["employee_id"] == "E_OPS")
    assert record["status"] == "待打下班卡"
    assert record["anomaly_types"] == ["late"]


def test_dashboard_counts_pending_today_explicit_lack_as_missing(org):
    """当日下班端已被飞书标记 Lack：计入缺卡，状态仍保留待打下班卡。"""
    config.replace_rules(org, DEFAULT_PAYLOAD, operator_id="E_HR")
    today = date.today()
    org.add(
        EmployeeShiftDay(employee_id="E_CS", work_date=today, shift_id="S", is_workday=True)
    )
    org.add(
        AttendanceRecord(
            employee_id="E_CS",
            work_date=today,
            shift_seq=0,
            task_shift_type=0,
            check_in_result="Normal",
            check_out_result="Lack",
            check_in_time=_ts(today, 9),
            check_out_time=None,
            check_in_shift_time=_ts(today, 9),
            check_out_shift_time=_ts(today, 18),
            anomaly_types=[],
        )
    )
    org.commit()

    data = attendance_management.build_management_dashboard(org, today)
    assert data["summary"]["missing_punch_count"] == 1
    assert {row["employee_id"] for row in data["drilldowns"]["missing_punch_count"]} == {
        "E_CS"
    }
    record = next(r for r in data["records"] if r["employee_id"] == "E_CS")
    assert record["status"] == "待打下班卡"
    assert record["anomaly_types"] == ["missing_punch"]


def test_dashboard_absence_rate_counts_today_no_punch_without_absent(org):
    """缺勤率/缺勤人数按应出勤且无任何打卡计算，当日待打卡不混入旷工。"""
    config.replace_rules(org, DEFAULT_PAYLOAD, operator_id="E_HR")
    today = date.today()
    org.add(
        EmployeeShiftDay(employee_id="E_OPS", work_date=today, shift_id="S", is_workday=True)
    )
    org.commit()

    data = attendance_management.build_management_dashboard(org, today)
    summary = data["summary"]
    assert summary["expected_count"] == 1
    assert summary["actual_count"] == 0
    assert summary["absence_rate"] == pytest.approx(1.0)
    assert summary["absent_count"] == 0
    dept = next(
        row for row in data["department_attendance_stats"] if row["expected_count"] == 1
    )
    assert dept["absent_count"] == 1
    assert dept["absence_rate"] == pytest.approx(1.0)
    absence_rows = {
        row["employee_id"]: row for row in data["drilldowns"]["absence_rate"]
    }
    assert set(absence_rows) == {"E_OPS"}
    assert absence_rows["E_OPS"]["anomaly_detail"] == "待打上班卡"
    assert data["drilldowns"]["absent_count"] == []
    assert data["abnormal_employees"] == []


def test_dashboard_counts_engine_anomaly_types_independently(org):
    """同一员工迟到 + 缺卡时，两个指标都要计数（不再按互斥状态只算迟到）。"""
    config.replace_rules(org, DEFAULT_PAYLOAD, operator_id="E_HR")
    org.add(
        EmployeeShiftDay(employee_id="E_OPS", work_date=DAY, shift_id="S", is_workday=True)
    )
    org.add(
        AttendanceRecord(
            employee_id="E_OPS",
            work_date=DAY,
            shift_seq=0,
            task_shift_type=0,
            check_in_result="Late",
            check_out_result="Lack",
            check_in_time=_ts(DAY, 10, 45),
            check_out_time=None,
            anomaly_types=[],
        )
    )
    org.commit()

    data = attendance_management.build_management_dashboard(org, DAY)
    summary = data["summary"]
    assert summary["late_count"] == 1
    assert summary["missing_punch_count"] == 1
    assert {row["employee_id"] for row in data["drilldowns"]["late_count"]} == {"E_OPS"}
    assert {row["employee_id"] for row in data["drilldowns"]["missing_punch_count"]} == {
        "E_OPS"
    }


def test_dashboard_rest_day_actual_work_is_shown(org):
    """排休但实际打卡上班：计入实际出勤并展示明细，不计休息/异常。"""
    config.replace_rules(org, DEFAULT_PAYLOAD, operator_id="E_HR")
    org.add(
        EmployeeShiftDay(
            employee_id="E_OPS", work_date=DAY, shift_id="0", is_workday=False
        )
    )
    org.add(
        AttendanceRecord(
            employee_id="E_OPS",
            work_date=DAY,
            shift_seq=0,
            task_shift_type=1,
            check_in_result="Normal",
            check_out_result="Normal",
            check_in_time=_ts(DAY, 10, 0),
            check_out_time=_ts(DAY, 18, 0),
            anomaly_types=[],
        )
    )
    org.commit()

    data = attendance_management.build_management_dashboard(org, DAY)
    summary = data["summary"]
    assert summary["expected_count"] == 0
    assert summary["actual_count"] == 1
    assert summary["rest_day_count"] == 0
    assert summary["late_count"] == 0
    assert summary["missing_punch_count"] == 0
    record = next(r for r in data["records"] if r["employee_id"] == "E_OPS")
    assert record["status"] == "休息日上班"
    assert record["work_hours"] == 8.0
    actual_rows = {row["employee_id"]: row for row in data["drilldowns"]["actual_count"]}
    assert set(actual_rows) == {"E_OPS"}
    assert actual_rows["E_OPS"]["anomaly_detail"] == "休息日上班"
    dept = next(
        row for row in data["department_attendance_stats"] if row["department_id"] == "D_DOUDIAN"
    )
    assert dept["expected_count"] == 0
    assert dept["actual_count"] == 1
    assert dept["total_hours"] == 8.0


def test_migration_0062_appends_buyer_and_business_lead_positions(monkeypatch):
    """0062 迁移确保主播/买手主管/商务主管都在岗位免打卡配置，幂等且保留自定义岗位。"""
    import importlib.util
    import json
    import sys
    from pathlib import Path

    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path = (
        Path(__file__).resolve().parents[2]
        / "migrations"
        / "versions"
        / "0062_attendance_exempt_positions.py"
    )
    spec = importlib.util.spec_from_file_location("attendance_exempt_positions", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    engine = create_engine("sqlite://", poolclass=StaticPool)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                """
                CREATE TABLE attendance_department_rule (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    rule_key VARCHAR(64) NOT NULL UNIQUE,
                    rule_name VARCHAR(128) NOT NULL,
                    rule_type VARCHAR(32) NOT NULL,
                    config JSON NOT NULL,
                    enabled BOOLEAN NOT NULL,
                    sort_order INTEGER NOT NULL,
                    updated_by VARCHAR(64),
                    created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL
                )
                """
            )
        )
        conn.execute(
            sa.text(
                """
                INSERT INTO attendance_department_rule (
                    rule_key, rule_name, rule_type, config, enabled,
                    sort_order, created_at, updated_at
                ) VALUES (
                    'exempt_positions', '岗位免打卡', 'exempt', :config, 1,
                    6, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                )
                """
            ),
            {"config": json.dumps({"positions": ["自定义岗位"]})},
        )
        monkeypatch.setattr(module, "op", Operations(MigrationContext.configure(conn)))
        module.upgrade()
        module.upgrade()  # 幂等
        raw = conn.execute(
            sa.text(
                "SELECT config FROM attendance_department_rule "
                "WHERE rule_key = 'exempt_positions'"
            )
        ).scalar_one()
        positions = json.loads(raw)["positions"] if isinstance(raw, str) else raw["positions"]
        assert positions == ["自定义岗位", "主播", "买手主管", "商务主管"]

        module.downgrade()
        raw = conn.execute(
            sa.text(
                "SELECT config FROM attendance_department_rule "
                "WHERE rule_key = 'exempt_positions'"
            )
        ).scalar_one()
        positions = json.loads(raw)["positions"] if isinstance(raw, str) else raw["positions"]
        assert positions == ["自定义岗位", "主播"]
    engine.dispose()


def test_migration_0062_creates_rule_when_missing(monkeypatch):
    """0062 在规则缺失时补建，配置包含主播/买手主管/商务主管。"""
    import importlib.util
    import json
    import sys
    from pathlib import Path

    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path = (
        Path(__file__).resolve().parents[2]
        / "migrations"
        / "versions"
        / "0062_attendance_exempt_positions.py"
    )
    spec = importlib.util.spec_from_file_location("attendance_exempt_positions2", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    engine = create_engine("sqlite://", poolclass=StaticPool)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                """
                CREATE TABLE attendance_department_rule (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    rule_key VARCHAR(64) NOT NULL UNIQUE,
                    rule_name VARCHAR(128) NOT NULL,
                    rule_type VARCHAR(32) NOT NULL,
                    config JSON NOT NULL,
                    enabled BOOLEAN NOT NULL,
                    sort_order INTEGER NOT NULL,
                    updated_by VARCHAR(64),
                    created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL
                )
                """
            )
        )
        monkeypatch.setattr(module, "op", Operations(MigrationContext.configure(conn)))
        module.upgrade()
        raw = conn.execute(
            sa.text(
                "SELECT config FROM attendance_department_rule "
                "WHERE rule_key = 'exempt_positions'"
            )
        ).scalar_one()
        positions = json.loads(raw)["positions"] if isinstance(raw, str) else raw["positions"]
        assert positions == ["主播", "买手主管", "商务主管"]
    engine.dispose()


def test_sync_generate_evidence_with_configured_rule_and_shift(org):
    """配置了规则且有排班的员工：同步生成证据不能因 month_bounds_of 调用报错。

    回归 2026-12-19 生产事故：generate_evidence 以 (year, month) 调用
    month_bounds_of(day)，导致每次同步抛 TypeError、事务回滚、考勤数据停更。
    """
    config.replace_rules(org, DEFAULT_PAYLOAD, operator_id="E_HR")
    org.add(
        AttendanceRecord(
            employee_id="E_OPS",
            work_date=DAY,
            shift_seq=0,
            task_shift_type=0,
            check_in_result="Normal",
            check_out_result="Normal",
            check_in_time=_ts(DAY, 10, 40),
            check_out_time=_ts(DAY, 19, 30),
            anomaly_types=["late"],
        )
    )
    org.add(
        EmployeeShiftDay(employee_id="E_OPS", work_date=DAY, shift_id="S", is_workday=True)
    )
    org.commit()

    count = AttendanceSyncService(org, None).generate_evidence(DAY, DAY)
    assert count >= 1
    evidence = org.execute(
        select(Evidence).where(
            Evidence.employee_id == "E_OPS",
            Evidence.anomaly_type == "late",
        )
    ).scalars().all()
    assert len(evidence) == 1
    assert evidence[0].anomaly_count == 1


def test_shift_flex_config_validation_and_resolution():
    cleaned = config.validate_config(
        "shift_flex",
        {
            "early_buffer": {"threshold_minutes": 30},
            "position_shifts": {"仓储主管": {"start": "09:00", "end": "18:00"}},
        },
    )
    assert cleaned == {
        "early_buffer": {"threshold_minutes": 30},
        "position_shifts": {"仓储主管": {"start": "09:00", "end": "18:00"}},
    }
    with pytest.raises(config.RuleConfigError):
        config.validate_config("shift_flex", {})
    with pytest.raises(config.RuleConfigError):
        config.validate_config("shift_flex", {"early_buffer": {"threshold_minutes": 0}})
    with pytest.raises(config.RuleConfigError):
        config.validate_config(
            "shift_flex",
            {"early_buffer": {}, "position_shifts": {"仓储主管": {"start": "18:00", "end": "09:00"}}},
        )

    dept = Department(id="D_WH", name="仓储部", active=True)
    book = config.RuleBook(
        departments={"D_WH": dept},
        bindings_by_department={
            "D_WH": config.RuleBinding(
                rule_id=1,
                rule_key="warehouse",
                rule_name="仓储排班弹性",
                rule_type="shift_flex",
                config=cleaned,
                sort_order=1,
                department_id="D_WH",
                leader_exempt=False,
            )
        },
    )
    leader = Employee(id="E_WH_LEAD", name="仓库主管", department_id="D_WH", position="仓储主管")
    picker = Employee(id="E_WH", name="分拣员", department_id="D_WH", position="分拣员")
    leader_rule = config.resolve_employee_rule(leader, "D_WH", book)
    assert leader_rule.rule_type == judgment.RULE_SHIFT_FLEX
    assert leader_rule.early_buffer == judgment.EarlyBuffer(threshold_minutes=30)
    assert (leader_rule.position_start_minute, leader_rule.position_end_minute) == (540, 1080)
    picker_rule = config.resolve_employee_rule(picker, "D_WH", book)
    assert picker_rule.rule_type == judgment.RULE_SHIFT_FLEX
    assert picker_rule.position_start_minute is None
    assert picker_rule.position_end_minute is None
