"""员工周报模板配置隔离测试（2026-12-10）。

覆盖
----
1. 通用模板 / 部门草稿 / 指标 / 发布版本按 ``report_type`` 完全隔离；
2. ``report_type`` 默认 ``department``，旧调用行为不变；
3. 员工模板未发布时 ``published=False`` 且回落内置四段；
4. 员工通用模板行首次访问懒创建，不依赖 id=1。
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.domain.models import Base, Department
from backend.app.domain.weekly_report_models import (
    REPORT_TYPE_DEPARTMENT,
    REPORT_TYPE_EMPLOYEE,
    WeeklyReportConfigVersion,
    WeeklyReportGeneralConfig,
    WeeklyReportGeneralVersion,
)
from backend.app.services.weekly_report_config import (
    dept_draft_fields,
    general_draft_fields,
    get_or_create_dept_config,
    get_or_create_general_config,
    latest_general_version,
    latest_published,
    list_metrics,
    publish_dept_config,
    publish_general_fields,
    replace_dept_config,
    replace_general_fields,
    serialize_effective_config,
    serialize_general_config,
)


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
def department(db):
    row = Department(id="D_KEFU", name="客服部", active=True)
    db.add(row)
    db.flush()
    return row


def _fields(*titles: str) -> list[dict]:
    return [{"title": title, "type": "text"} for title in titles]


class TestGeneralConfigIsolation:
    def test_通用配置按类型懒创建_不依赖id1(self, db):
        dept_row = get_or_create_general_config(db)
        employee_row = get_or_create_general_config(
            db, report_type=REPORT_TYPE_EMPLOYEE
        )
        assert dept_row.report_type == REPORT_TYPE_DEPARTMENT
        assert employee_row.report_type == REPORT_TYPE_EMPLOYEE
        assert dept_row.id != employee_row.id

        again = get_or_create_general_config(db, report_type=REPORT_TYPE_EMPLOYEE)
        assert again.id == employee_row.id
        assert len(db.scalars(select(WeeklyReportGeneralConfig)).all()) == 2

    def test_通用草稿按类型隔离(self, db):
        replace_general_fields(db, _fields("部门通用字段"))
        replace_general_fields(
            db, _fields("员工通用字段"), report_type=REPORT_TYPE_EMPLOYEE
        )

        assert [f["title"] for f in general_draft_fields(db)] == ["部门通用字段"]
        assert [
            f["title"]
            for f in general_draft_fields(db, report_type=REPORT_TYPE_EMPLOYEE)
        ] == ["员工通用字段"]

    def test_通用发布版本按类型隔离(self, db):
        replace_general_fields(db, _fields("部门通用字段"))
        replace_general_fields(
            db, _fields("员工通用字段"), report_type=REPORT_TYPE_EMPLOYEE
        )
        publish_general_fields(db, None)
        publish_general_fields(db, None, report_type=REPORT_TYPE_EMPLOYEE)

        dept_version = latest_general_version(db)
        employee_version = latest_general_version(
            db, report_type=REPORT_TYPE_EMPLOYEE
        )
        assert dept_version is not None and dept_version.version == 1
        assert employee_version is not None and employee_version.version == 1
        assert dept_version.id != employee_version.id
        assert dept_version.payload["fields"][0]["title"] == "部门通用字段"
        assert employee_version.payload["fields"][0]["title"] == "员工通用字段"

    def test_重复发布相同内容不新增版本且互不影响(self, db):
        publish_general_fields(db, None)
        publish_general_fields(db, None)
        assert (
            len(
                db.scalars(
                    select(WeeklyReportGeneralVersion).where(
                        WeeklyReportGeneralVersion.report_type
                        == REPORT_TYPE_DEPARTMENT
                    )
                ).all()
            )
            == 1
        )

        publish_general_fields(db, None, report_type=REPORT_TYPE_EMPLOYEE)
        assert (
            len(
                db.scalars(
                    select(WeeklyReportGeneralVersion).where(
                        WeeklyReportGeneralVersion.report_type
                        == REPORT_TYPE_EMPLOYEE
                    )
                ).all()
            )
            == 1
        )
        assert latest_general_version(db).version == 1
        assert (
            latest_general_version(db, report_type=REPORT_TYPE_EMPLOYEE).version == 1
        )


class TestDeptConfigIsolation:
    def test_部门草稿与指标按类型隔离(self, db, department):
        replace_dept_config(
            db,
            department,
            extra_columns=["部门列"],
            metrics=[{"name": "部门指标"}],
            fields=_fields("部门字段"),
        )
        replace_dept_config(
            db,
            department,
            extra_columns=["员工列"],
            metrics=[{"name": "员工指标"}],
            fields=_fields("员工字段"),
            report_type=REPORT_TYPE_EMPLOYEE,
        )

        dept_config = get_or_create_dept_config(db, department.id)
        employee_config = get_or_create_dept_config(
            db, department.id, report_type=REPORT_TYPE_EMPLOYEE
        )
        assert dept_config.report_type == REPORT_TYPE_DEPARTMENT
        assert employee_config.report_type == REPORT_TYPE_EMPLOYEE
        assert dept_config.extra_columns == ["部门列"]
        assert employee_config.extra_columns == ["员工列"]

        assert [f["title"] for f in dept_draft_fields(db, department.id)] == [
            "部门字段"
        ]
        assert [
            f["title"]
            for f in dept_draft_fields(
                db, department.id, report_type=REPORT_TYPE_EMPLOYEE
            )
        ] == ["员工字段"]

        assert [m.name for m in list_metrics(db, department.id)] == ["部门指标"]
        assert [
            m.name
            for m in list_metrics(
                db, department.id, report_type=REPORT_TYPE_EMPLOYEE
            )
        ] == ["员工指标"]

    def test_部门发布版本按类型隔离(self, db, department):
        publish_dept_config(db, department, publisher_id=None)
        publish_dept_config(
            db, department, publisher_id=None, report_type=REPORT_TYPE_EMPLOYEE
        )

        assert latest_published(db, department.id).version == 1
        assert (
            latest_published(
                db, department.id, report_type=REPORT_TYPE_EMPLOYEE
            ).version
            == 1
        )
        assert len(db.scalars(select(WeeklyReportConfigVersion)).all()) == 2

        # 员工模板改一版再发布：只有员工侧版本递增
        replace_dept_config(
            db,
            department,
            extra_columns=[],
            metrics=[],
            fields=_fields("员工新字段"),
            report_type=REPORT_TYPE_EMPLOYEE,
        )
        publish_dept_config(
            db, department, publisher_id=None, report_type=REPORT_TYPE_EMPLOYEE
        )
        assert latest_published(db, department.id).version == 1
        assert (
            latest_published(
                db, department.id, report_type=REPORT_TYPE_EMPLOYEE
            ).version
            == 2
        )


class TestEffectiveConfig:
    def test_部门与员工生效配置互不影响(self, db, department):
        # 部门通用 2 个字段 + 员工通用 3 个字段，各自发布
        replace_general_fields(db, _fields("部门一", "部门二"))
        replace_general_fields(
            db,
            _fields("员工一", "员工二", "员工三"),
            report_type=REPORT_TYPE_EMPLOYEE,
        )
        publish_general_fields(db, None)
        publish_general_fields(db, None, report_type=REPORT_TYPE_EMPLOYEE)
        publish_dept_config(db, department, publisher_id=None)
        publish_dept_config(
            db, department, publisher_id=None, report_type=REPORT_TYPE_EMPLOYEE
        )

        dept_cfg = serialize_effective_config(db, department)
        employee_cfg = serialize_effective_config(
            db, department, report_type=REPORT_TYPE_EMPLOYEE
        )

        assert dept_cfg["published"] is True
        assert employee_cfg["published"] is True
        assert [f["title"] for f in dept_cfg["fields"]] == ["部门一", "部门二"]
        assert [f["title"] for f in employee_cfg["fields"]] == [
            "员工一",
            "员工二",
            "员工三",
        ]

    def test_员工未发布回落内置四段(self, db, department):
        cfg = serialize_effective_config(
            db, department, report_type=REPORT_TYPE_EMPLOYEE
        )
        assert cfg["published"] is False
        assert [f["key"] for f in cfg["fields"]] == ["done", "data", "next", "help"]

    def test_默认参数保持部门旧行为(self, db, department):
        replace_general_fields(db, _fields("旧调用字段"))
        publish_general_fields(db, None)
        publish_dept_config(db, department, publisher_id=None)

        # 不传 report_type 读到的就是部门那一套
        assert [f["title"] for f in general_draft_fields(db)] == ["旧调用字段"]
        assert [
            f["title"] for f in serialize_general_config(db)["fields"]
        ] == ["旧调用字段"]
        assert [
            f["title"] for f in serialize_effective_config(db, department)["fields"]
        ] == ["旧调用字段"]

        # 员工侧仍保持默认，未受旧调用影响
        employee_cfg = serialize_effective_config(
            db, department, report_type=REPORT_TYPE_EMPLOYEE
        )
        assert employee_cfg["published"] is False
        assert [f["key"] for f in employee_cfg["fields"]] == [
            "done",
            "data",
            "next",
            "help",
        ]
