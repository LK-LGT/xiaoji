"""周报域模型（2026-12-09）。

背景
----
部门主管按周提交周报，两种形态：文本框 / Excel 表格。
每个部门看的**指标不一样**（客服看响应时长，直播看 GMV），
所以维度必须由管理员在后台配置，不能写死在代码里。

设计要点
--------
1. **配置与数据分离**：
   - ``weekly_report_metric`` 是「这个部门现在按什么指标汇报」；
   - ``weekly_report_metric_value`` 是「某一期周报里这个指标填了多少」，
     同时**快照**指标名/目标/单位 —— 之后改配置，历史周报仍显示当时口径。
2. ``metric_key`` 一经生成不再变化（改名、调目标都不换 key），
   趋势与环比按 key 对齐。
3. 表格版的「一行一件事」落在 ``weekly_report_item``，
   部门额外列（如直播的「场次/主播」）存 JSON，不建物理列。
4. 同一部门同一周同一人只允许一份周报（可反复保存草稿，提交后置 SUBMITTED）。
5. **草稿 / 发布两态**（2026-12-09 起）：
   - ``weekly_report_dept_config`` / ``weekly_report_metric`` 是**草稿**，
     管理员随便改，主管端看不到；
   - ``weekly_report_config_version`` 是**发布快照**（不可变，版本号递增），
     主管端只认最新一版 ⇒ 管理员点「发布」才真正生效。
   这样改配置有评审、有回滚余地，也不会改到一半被主管看到半成品。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from .models import Base, _now, _uuid

#: 主管周报（存量数据全部归这一类）
REPORT_TYPE_DEPARTMENT = "department"
#: 员工周报（与主管周报共用表，按 report_type 隔离）
REPORT_TYPE_EMPLOYEE = "employee"


class WeeklyReportDeptConfig(Base):
    """部门级周报配置（**草稿**：额外列、文字版段落、是否启用周报）。

    ⚠️ 这里存的是管理员正在编辑的草稿，主管端不读它 —— 主管端只认
    ``weekly_report_config_version`` 里最新一版发布快照（见模块文档第 5 条）。
    """

    __tablename__ = "weekly_report_dept_config"

    #: department / employee —— 两套周报的部门配置互不影响
    report_type: Mapped[str] = mapped_column(
        String(16), primary_key=True, server_default=REPORT_TYPE_DEPARTMENT
    )
    department_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("department.id"), primary_key=True
    )
    #: JSON 数组，如 ["场次", "主播"]；空数组表示只有公共列
    extra_columns: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    #: 文字版段落模板：[{"key","title","placeholder","required"}]；
    #: 空表示用内置四段（本周完成 / 关键数据 / 下周计划 / 问题与需要支持）
    text_sections: Mapped[list | None] = mapped_column(JSON, nullable=True)
    #: 该部门是否启用周报（按部门灰度）
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_now, onupdate=_now, nullable=False
    )


class WeeklyReportConfigVersion(Base):
    """部门周报配置的**发布快照**（不可变，版本号递增）。

    主管端 / 汇总一律读「最大 version」那一行；
    管理员改草稿不影响它，点「发布」才新增一版。
    """

    __tablename__ = "weekly_report_config_version"
    __table_args__ = (
        UniqueConstraint(
            "report_type",
            "department_id",
            "version",
            name="uq_weekly_report_config_version",
        ),
        Index("ix_weekly_report_config_version_dept", "department_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_type: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=REPORT_TYPE_DEPARTMENT
    )
    department_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("department.id"), nullable=False
    )
    #: 从 1 开始递增
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    #: 发布时的完整快照：
    #: {"extraColumns": [...], "enabled": true, "textSections": [...],
    #:  "metrics": [{"metricKey","name","target","unit","sortOrder","active"}]}
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    published_by: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("employee.id"), nullable=True
    )
    published_at: Mapped[datetime] = mapped_column(
        DateTime, default=_now, nullable=False
    )


class WeeklyReportGeneralConfig(Base):
    """**通用字段模板**草稿（所有部门继承的那一套）。

    ⚠️ 与部门配置的关系（2026-12-09 用户确认口径）：
    管理员在这里维护「通用字段」，所有部门默认继承；
    部门可以改标题 / 提示语 / 必填 / 顺序，也可以加自己的字段，
    但**不能删掉通用字段**（避免各部门口径各说各话）。

    2026-12-10 起按 ``report_type`` 一行：主管周报、员工周报各有一份通用
    模板，互不覆盖；不再假设 id 固定为 1（员工模板行首次访问时懒创建）。
    """

    __tablename__ = "weekly_report_general_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    #: department / employee，各自唯一
    report_type: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=REPORT_TYPE_DEPARTMENT, unique=True
    )
    #: 字段模板草稿：
    #: [{"key","title","placeholder","required","type","options","sortOrder","sheetColumn"}]
    fields: Mapped[list | None] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_now, onupdate=_now, nullable=False
    )


class WeeklyReportGeneralVersion(Base):
    """通用字段模板的**发布快照**（不可变，版本号递增）。

    主管端读到的字段 = 通用发布快照 ⊕ 部门发布快照（按 key 合并）。
    所以管理员改了通用模板并发布，所有部门的下一屏都会生效。
    """

    __tablename__ = "weekly_report_general_version"
    __table_args__ = (
        UniqueConstraint(
            "report_type", "version", name="uq_weekly_report_general_version"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_type: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=REPORT_TYPE_DEPARTMENT
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    #: {"fields": [ {...} ]}
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    published_by: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("employee.id"), nullable=True
    )
    published_at: Mapped[datetime] = mapped_column(
        DateTime, default=_now, nullable=False
    )


class WeeklyReportMetric(Base):
    """部门周报指标（管理员在后台配置）。"""

    __tablename__ = "weekly_report_metric"
    __table_args__ = (
        UniqueConstraint(
            "report_type",
            "department_id",
            "metric_key",
            name="uq_weekly_report_metric_key",
        ),
        Index("ix_weekly_report_metric_dept", "department_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_type: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=REPORT_TYPE_DEPARTMENT
    )
    department_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("department.id"), nullable=False
    )
    #: 稳定 ID（uuid4 字符串）。改名 / 调目标都不换，历史趋势按它对齐。
    metric_key: Mapped[str] = mapped_column(String(64), default=_uuid, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    target: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    unit: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_now, onupdate=_now, nullable=False
    )


class WeeklyReport(Base):
    """一期周报（部门 × 周 × 汇报人）。"""

    __tablename__ = "weekly_report"
    __table_args__ = (
        UniqueConstraint(
            "report_type",
            "department_id",
            "week_key",
            "reporter_id",
            name="uq_weekly_report_period",
        ),
        Index("ix_weekly_report_week", "week_key"),
        Index("ix_weekly_report_dept_week", "department_id", "week_key"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    #: department（主管周报）/ employee（员工周报）
    report_type: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default=REPORT_TYPE_DEPARTMENT,
        index=True,
    )
    department_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("department.id"), nullable=False
    )
    reporter_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("employee.id"), nullable=False
    )
    #: ISO 周，如 "2026-W50"
    week_key: Mapped[str] = mapped_column(String(16), nullable=False)
    #: "text"（文字版）或 "sheet"（表格版）
    form_type: Mapped[str] = mapped_column(String(16), default="text", nullable=False)
    #: DRAFT / SUBMITTED
    status: Mapped[str] = mapped_column(String(16), default="DRAFT", nullable=False)
    #: 文字版内容：{"字段 key": "文本" 或 ["选项", ...]}；字段由模板配置决定
    text_content: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    #: **模板快照**：提交/保存时生效的那套字段定义（含标题/类型/选项/顺序）。
    #: 之后管理员改模板、删字段，这一期仍按当时的标签和类型展示，不会串。
    template_snapshot: Mapped[list | None] = mapped_column(JSON, nullable=True)
    #: 表格版的汇总/关键数据等附加信息
    summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    #: 表格版对应的飞书在线表格（系统生成）
    sheet_token: Mapped[str | None] = mapped_column(String(128), nullable=True)
    sheet_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_now, onupdate=_now, nullable=False
    )


class WeeklyReportItem(Base):
    """表格版周报的一行（一行一件事）。"""

    __tablename__ = "weekly_report_item"
    __table_args__ = (Index("ix_weekly_report_item_report", "report_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("weekly_report.id"), nullable=False
    )
    seq: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    title: Mapped[str] = mapped_column(Text, default="", nullable=False)
    owner: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    planned_date: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    progress: Mapped[str] = mapped_column(Text, default="", nullable=False)
    #: 完成度，如 "80" / "80%"
    completion: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    deliverable: Mapped[str] = mapped_column(Text, default="", nullable=False)
    next_plan: Mapped[str] = mapped_column(Text, default="", nullable=False)
    risk: Mapped[str] = mapped_column(Text, default="", nullable=False)
    #: 部门额外列的值：{"场次": "12", "主播": "小美"}
    extra: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class WeeklyReportMetricValue(Base):
    """某一期周报里某个指标的实填值（带口径快照）。"""

    __tablename__ = "weekly_report_metric_value"
    __table_args__ = (
        Index("ix_weekly_report_metric_value_report", "report_id"),
        Index("ix_weekly_report_metric_value_key", "metric_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("weekly_report.id"), nullable=False
    )
    metric_key: Mapped[str] = mapped_column(String(64), nullable=False)
    #: 填表当时的指标名 / 目标 / 单位 —— 之后改配置不影响历史
    metric_name: Mapped[str] = mapped_column(String(128), nullable=False)
    target: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    unit: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    actual: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    mom: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class WeeklyReportReminderConfig(Base):
    """员工周报提醒配置（单行表，id=1）。

    默认周五 17:00 提醒一次；可再开一次「补提醒」（如周一 10:00）。
    另可控制是否给 HR 发本周汇总卡。
    """

    __tablename__ = "weekly_report_reminder_config"

    #: 单行表，固定 1
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    #: 总开关
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    #: 1=周一 … 7=周日（默认周五=5，ISO 口径，与 ``date.isoweekday()`` 一致）
    first_weekday: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    first_time: Mapped[str] = mapped_column(String(5), default="17:00", nullable=False)
    second_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    #: 同 first_weekday：1=周一 … 7=周日（默认周一=1，ISO 口径）
    second_weekday: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    second_time: Mapped[str] = mapped_column(String(5), default="10:00", nullable=False)
    #: 是否给 HR 发本周汇总卡
    hr_digest_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_now, onupdate=_now, nullable=False
    )


class WeeklyReportReminderLog(Base):
    """提醒发送日志（唯一键去重：进程重启 / 多实例都不会重复发）。

    ``(reminder_kind, week_key, employee_id)`` 唯一 —— 发送前先插一行，
    冲突即表示已经发过，直接跳过。``reminder_kind`` 取 ``first`` /
    ``second`` / ``hr_digest``；HR 汇总卡用自己的键，避免被主管提醒吞掉。
    """

    __tablename__ = "weekly_report_reminder_log"
    __table_args__ = (
        UniqueConstraint(
            "reminder_kind",
            "week_key",
            "employee_id",
            name="uq_weekly_reminder_log",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    #: first / second / hr_digest
    reminder_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    week_key: Mapped[str] = mapped_column(String(16), nullable=False)
    employee_id: Mapped[str] = mapped_column(String(64), nullable=False)
    #: employee / leader / hr
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)
    sent_at: Mapped[datetime] = mapped_column(
        DateTime, default=_now, nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
