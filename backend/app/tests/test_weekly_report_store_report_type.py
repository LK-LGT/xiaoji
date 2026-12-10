"""周报落库按 ``report_type`` 隔离（2026-12-10，任务 3）。

主管周报（``department``）与员工周报（``employee``）共用 ``weekly_report`` 表：

1. 同部门 + 同周 + 同人，两种类型各存一条，互不覆盖；
2. ``find_report(..., report_type=...)`` 按类型取到对应那条；
3. 不带 ``report_type`` 时默认 ``department``（旧行为不变）。
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.domain.models import Base, Department, Employee
from backend.app.domain.weekly_report_models import (
    REPORT_TYPE_DEPARTMENT,
    REPORT_TYPE_EMPLOYEE,
    WeeklyReport,
)
from backend.app.services import weekly_report_store

CONFIG = {"fields": [], "metrics": []}


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add_all(
        [
            Department(id="D_KEFU", name="客服部", active=True),
            Employee(
                id="E_KEFU_LEADER",
                name="客服主管",
                department_id="D_KEFU",
                employment_status="active",
                account_status="enabled",
            ),
        ]
    )
    session.commit()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _save(db, report_type, content):
    return weekly_report_store.save_report(
        db,
        department_id="D_KEFU",
        reporter_id="E_KEFU_LEADER",
        week_key="2026-W50",
        form_type=weekly_report_store.FORM_TEXT,
        text_content={"done": content},
        submit=True,
        config=CONFIG,
        report_type=report_type,
    )


def test_save_report_isolates_types(db):
    """同部门同周同人：department 与 employee 各一条，互不覆盖。"""
    department_report = _save(db, REPORT_TYPE_DEPARTMENT, "主管内容")
    employee_report = _save(db, REPORT_TYPE_EMPLOYEE, "员工内容")

    assert department_report.id != employee_report.id
    assert department_report.report_type == REPORT_TYPE_DEPARTMENT
    assert employee_report.report_type == REPORT_TYPE_EMPLOYEE

    found_department = weekly_report_store.find_report(
        db, "D_KEFU", "2026-W50", "E_KEFU_LEADER"
    )
    found_employee = weekly_report_store.find_report(
        db,
        "D_KEFU",
        "2026-W50",
        "E_KEFU_LEADER",
        report_type=REPORT_TYPE_EMPLOYEE,
    )
    assert found_department.id == department_report.id
    assert found_employee.id == employee_report.id
    assert found_department.text_content == {"done": "主管内容"}
    assert found_employee.text_content == {"done": "员工内容"}
    assert db.query(WeeklyReport).count() == 2


def test_resave_only_touches_same_type(db):
    """重交某一类型只更新那一类型，另一类型原样保留。"""
    department_report = _save(db, REPORT_TYPE_DEPARTMENT, "主管初稿")
    _save(db, REPORT_TYPE_EMPLOYEE, "员工初稿")

    again = _save(db, REPORT_TYPE_DEPARTMENT, "主管重交")
    assert again.id == department_report.id
    assert again.text_content == {"done": "主管重交"}

    employee = weekly_report_store.find_report(
        db,
        "D_KEFU",
        "2026-W50",
        "E_KEFU_LEADER",
        report_type=REPORT_TYPE_EMPLOYEE,
    )
    assert employee.text_content == {"done": "员工初稿"}
    assert db.query(WeeklyReport).count() == 2
