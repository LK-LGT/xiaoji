# 员工周报与周报提醒 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让普通员工在网页端/飞书端填写自己的周报，主管与 HR 可汇总查看，并按后台可配时间用飞书提醒未提交的人。

**Architecture:** 复用现有 `weekly_report*` 表与服务，新增 `report_type`（`department`/`employee`）隔离两套周报；配置、发布快照、落库校验、飞书卡片、提醒与汇总共用同一套实现。员工侧走新命名空间 `/v1/employee/weekly-reports/*`。

**Tech Stack:** FastAPI + SQLAlchemy 2.0 + Alembic（SQLite 测试 / PostgreSQL 生产）、Vue 3 + Element Plus + Vitest、飞书开放平台卡片与在线表格。

**Spec:** `docs/32-员工周报与周报提醒-20261210.md`

## Global Constraints

- 生产 `AUTO_CREATE_TABLES=false`，schema 只由 Alembic 迁移管理；迁移号 `0055`，考勤核对顺延 `0056`。
- 不引入新依赖、不引入新日志框架；日志用 `logging.getLogger(__name__)`。
- 后台任务入口加 `@observed_job(...)`；出站飞书调用走 `observability.log_outbound`；异常用 `safe_exception_text`。
- 日志禁止记录周报正文、姓名、手机号、邮箱、`open_id`、token；只记 `report_id` / `employee_id` / `department_id` / `week_key`。
- 测试不写真实凭据，用 `TEST_ONLY_*`；后端测试从仓库根 `python -m pytest -q` 执行。
- 主管周报现有 API 路径、页面路径、返回结构保持不变；`/v1/weekly-reports/summary` 只允许统计 `report_type='department'`。
- 员工周报资格（**计划对设计文档的收紧说明**）：排除 `department_leader` / `hr` / `admin`；`manager`（有下属但不是部门负责人）仍算普通员工，否则这批人两边都不用交周报。
- 员工模板未发布（`published=false`）时员工端用内置默认四段，**仍可提交**；部门配置 `enabled=false` 或模板未发布时，提醒跳过该部门。

## Review Focus

- 迁移在存量 SQLite 库上重建 `weekly_report_dept_config` 主键与唯一约束时，必须保留全部存量行（upgrade 前后行数、字段值一致）。
- 主管 `/summary` 加入员工报告后不得把员工提交算成主管已交（`report_type` 过滤）。
- 提醒在进程重启、10 分钟窗口内多次 tick、补提醒指向上一周时，既不重复也不漏发（`reminder_log` 唯一键）。
- 员工不能读他人报告；主管不能借员工模板权限修改主管周报模板或别的部门（403 用例）。
- 同时是 `manager`/`department_leader` 的人在飞书端必须进主管流程，不能落到员工流程。

---

### Task 1: 数据模型与迁移 `0055`

**Files:**
- Modify: `backend/app/domain/weekly_report_models.py`
- Create: `backend/migrations/versions/0055_employee_weekly_report.py`
- Test: `backend/app/tests/test_weekly_report_employee_migration.py`

**Interfaces:**
- Produces: `REPORT_TYPE_DEPARTMENT = "department"`、`REPORT_TYPE_EMPLOYEE = "employee"`（定义在 `weekly_report_models.py`）；`WeeklyReportReminderConfig`、`WeeklyReportReminderLog` 两个模型。
- Produces: 所有 `weekly_report*` 表带 `report_type` 列；唯一键 `(report_type, department_id, week_key, reporter_id)` 等（见下）。

- [ ] **Step 1: 写失败测试**

```python
def test_upgrade_backfills_report_type(tmp_path):
    # 建 0054 库并插入一条 weekly_report / dept_config / metric
    # alembic upgrade 到 0055 后：
    # 1) 三表 report_type 全为 "department"
    # 2) 行数不变
    # 3) 可插入同部门同周同人的 employee 报告，但重复 employee 报告报 IntegrityError

def test_downgrade_removes_report_type_and_new_tables(tmp_path):
    # downgrade 到 0054 后：旧唯一键恢复、reminder 表不存在、存量数据仍可读
```

新建 `test_weekly_report_employee_migration.py`，参照 `backend/app/tests/test_weekly_report_migration_backfill.py` 的建库/迁移辅助函数。

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest backend/app/tests/test_weekly_report_employee_migration.py -q`
Expected: FAIL（列/表不存在）。

- [ ] **Step 3: 改模型并写迁移**

模型改动（`weekly_report_models.py`）：

- `WeeklyReport.report_type: Mapped[str] = mapped_column(String(16), nullable=False, server_default="department", index=True)`；`__table_args__` 的周期唯一键改为 `("report_type", "department_id", "week_key", "reporter_id")`。
- `WeeklyReportDeptConfig`：`report_type` 进主键，`primary_key=True`；其余列不变。
- `WeeklyReportConfigVersion`：加 `report_type`；唯一键 `("report_type", "department_id", "version")`。
- `WeeklyReportMetric`：加 `report_type`；唯一键 `("report_type", "department_id", "metric_key")`。
- `WeeklyReportGeneralConfig`：加 `report_type String(16) unique, nullable=False, server_default="department"`；不再假设 id=1 唯一语义。
- `WeeklyReportGeneralVersion`：加 `report_type`；唯一键 `("report_type", "version")`。
- 新模型：
  - `WeeklyReportReminderConfig`：`id`、`enabled bool default True`、`first_weekday int default 5`、`first_time String(5) default "17:00"`、`second_enabled bool default False`、`second_weekday int default 1`、`second_time String(5) default "10:00"`、`hr_digest_enabled bool default True`、`updated_by String(64)`、`updated_at DateTime`。
  - `WeeklyReportReminderLog`：`id`、`reminder_kind String(16)`、`week_key String(16)`、`employee_id String(64)`、`target_type String(16)`、`sent_at DateTime`、`status String(16)`、`error Text`；`UniqueConstraint("reminder_kind","week_key","employee_id", name="uq_weekly_reminder_log")`。

迁移 `0055_employee_weekly_report.py`：`revision = "0055_employee_weekly_report"`，`down_revision = "0054_weekly_report_dynamic_fields"`。所有改列/删约束走 `op.batch_alter_table(...)`（SQLite 兼容）；加列用 `server_default="department"`，再 `alter_column(server_default=None)` 之前先回填 `UPDATE ... SET report_type='department' WHERE report_type IS NULL`；新增两张 reminder 表。downgrade 反向：删表、删列、恢复旧唯一键。

- [ ] **Step 4: 跑迁移测试与全量迁移测试**

Run: `python -m pytest backend/app/tests/test_weekly_report_employee_migration.py backend/app/tests/test_migrations.py backend/app/tests/test_migration_orm_schema_parity.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add backend/app/domain/weekly_report_models.py backend/migrations/versions/0055_employee_weekly_report.py backend/app/tests/test_weekly_report_employee_migration.py
git commit -m "feat(weekly-report): 周报表增加 report_type 与提醒配置表"
```

---

### Task 2: 配置服务支持 `report_type`

**Files:**
- Modify: `backend/app/services/weekly_report_config.py`
- Test: `backend/app/tests/test_weekly_report_employee_config.py`

**Interfaces:**
- Produces（均在 `weekly_report_config.py`，新增关键字参数默认 `REPORT_TYPE_DEPARTMENT`，旧调用不改）：
  - `get_or_create_general_config(db, report_type=REPORT_TYPE_DEPARTMENT)`
  - `general_draft_fields(db, report_type=...)`
  - `replace_general_fields(db, fields, report_type=...)`
  - `latest_general_version(db, report_type=...)`
  - `published_general_fields(db, report_type=...)`
  - `publish_general_fields(db, fields, report_type=...)`
  - `get_or_create_dept_config(db, department_id, report_type=...)`
  - `dept_draft_fields(db, department_id, report_type=...)`
  - `latest_published(db, department_id, report_type=...)`
  - `publish_dept_config(db, department_id, payload, report_type=...)`
  - `serialize_dept_config(db, department_id, report_type=...)`
  - `serialize_effective_config(db, department_id, report_type=...)`
- 员工通用模板懒创建：`get_or_create_general_config(db, "employee")` 按 `report_type` 查，不存在则插入新行；员工未发布时 `published_general_fields` 仍回落 `DEFAULT_TEXT_SECTIONS`。

- [ ] **Step 1: 写失败测试**

```python
def test_department_and_employee_configs_are_isolated(db):
    # 给 department 通用模板发布 2 个字段，employee 通用模板发布 3 个字段
    # serialize_effective_config(dept, "department") 与 (dept, "employee") 数量/标题互不影响

def test_employee_config_unpublished_falls_back_to_default_sections(db):
    cfg = serialize_effective_config(db, department.id, report_type=REPORT_TYPE_EMPLOYEE)
    assert cfg["published"] is False
    assert [f["key"] for f in cfg["fields"]] == ["done", "data", "next", "help"]
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest backend/app/tests/test_weekly_report_employee_config.py -q`
Expected: FAIL（`unexpected keyword argument 'report_type'` 或 KeyError）。

- [ ] **Step 3: 实现**

把每个现有函数里的 `WeeklyReportXxx` 查询补 `report_type == report_type` 条件；`get_or_create_general_config` 改为按 `report_type` 查，缺失时插入（不依赖 id=1）。发布版本查询、指标查询、快照 payload 全部带 `report_type`。`snapshot_for_report`、`merge_fields`、`normalize_fields` 不变。

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest backend/app/tests/test_weekly_report_employee_config.py backend/app/tests/test_weekly_report_settings_api.py -q`
Expected: PASS（旧 settings 测试不回归）。

- [ ] **Step 5: 提交**

```bash
git add backend/app/services/weekly_report_config.py backend/app/tests/test_weekly_report_employee_config.py
git commit -m "feat(weekly-report): 配置服务按 report_type 隔离模板"
```

---

### Task 3: 落库服务与主管汇总过滤

**Files:**
- Modify: `backend/app/services/weekly_report_store.py`
- Modify: `backend/app/routes/weekly_report.py`（`/summary` 与详情查询）
- Test: `backend/app/tests/test_weekly_report_store_report_type.py`
- Test: `backend/app/tests/test_weekly_report_api.py`（追加用例）

**Interfaces:**
- Produces:
  - `find_report(db, department_id, week_key, reporter_id, report_type=REPORT_TYPE_DEPARTMENT)`
  - `save_report(db, *, department_id, reporter_id, week_key, form_type, text_content=None, metrics=(), items=(), submit, config, commit=True, report_type=REPORT_TYPE_DEPARTMENT)`
- 主管 `/summary` 的查询加 `WeeklyReport.report_type == REPORT_TYPE_DEPARTMENT`。

- [ ] **Step 1: 写失败测试**

```python
def test_save_report_isolates_types(db):
    # 同部门同周同人：department 报告与 employee 报告各存一份，互不覆盖
    # find_report(..., report_type=...) 各自取到对应报告

def test_summary_ignores_employee_reports(client, seeded):
    # 部门只有员工提交、主管未提交时，/v1/weekly-reports/summary 的 submitted 仍为 False
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest backend/app/tests/test_weekly_report_store_report_type.py backend/app/tests/test_weekly_report_api.py -q`
Expected: FAIL（唯一键冲突或 summary 计数错误）。

- [ ] **Step 3: 实现**

`find_report`/`save_report` 增加 `report_type` 参数并写入报告；保存前按类型查找。`weekly_report.py` 的 `/summary` 查询、`GET /my`、`PUT /my` 显式传 `report_type=REPORT_TYPE_DEPARTMENT`。`GET /{report_id}` 允许 `manage`、本部门负责人、`report.reporter_id == user.id`（员工读自己时也走这里）。

- [ ] **Step 4: 跑测试**

Run: `python -m pytest backend/app/tests/test_weekly_report_store_report_type.py backend/app/tests/test_weekly_report_api.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add backend/app/services/weekly_report_store.py backend/app/routes/weekly_report.py backend/app/tests/test_weekly_report_store_report_type.py backend/app/tests/test_weekly_report_api.py
git commit -m "feat(weekly-report): 落库与主管汇总按 report_type 隔离"
```

---

### Task 4: 员工模板配置 API 与权限

**Files:**
- Modify: `backend/app/routes/weekly_report_settings.py`
- Modify: `backend/app/routes/auth.py`（`ROLE_UI_PERMISSIONS` 给 `department_leader` 加 `weekly-report:employee-template:manage`）
- Test: `backend/app/tests/test_weekly_report_employee_template_api.py`

**Interfaces:**
- Produces: 所有 `/v1/weekly-report-settings/*` 端点接受查询参数 `reportType`（默认 `department`）；部门配置端点对 `report_type=employee` 放行「本部门负责人」。
- Consumes: Task 2 的 `report_type` 参数。

- [ ] **Step 1: 写失败测试**

```python
def test_leader_can_edit_own_department_employee_template(client, leader_token, dept):
    # PUT /v1/weekly-report-settings/departments/{dept}?reportType=employee -> 200
    # PUT .../{other_dept}?reportType=employee -> 403
    # PUT .../{dept}?reportType=department（主管周报）-> 403

def test_leader_cannot_edit_employee_general_template(...):
    # GET/PUT /v1/weekly-report-settings/general?reportType=employee 对 leader -> 403
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest backend/app/tests/test_weekly_report_employee_template_api.py -q`
Expected: FAIL（403/参数未知）。

- [ ] **Step 3: 实现**

- 新增 `_resolve_report_type(report_type: str) -> str`，只接受 `department`/`employee`，否则 400。
- `_require_manage` 保留（通用模板、主管模板）；部门端点改用 `_require_dept_or_manage(db, user, department_id, report_type)`：
  - `report_type == "department"` → 仅 `has_weekly_report_manage`；
  - `report_type == "employee"` → `has_weekly_report_manage` 或 `Department.leader_id == user.id`。
- 端点内部所有 config 调用传 `report_type`；`GET /my` 返回 `report_type` 对应的生效配置。
- `auth.py` 的 `ROLE_UI_PERMISSIONS["department_leader"]` 增加 `"weekly-report:employee-template:manage"`。

- [ ] **Step 4: 跑测试**

Run: `python -m pytest backend/app/tests/test_weekly_report_employee_template_api.py backend/app/tests/test_weekly_report_settings_api.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add backend/app/routes/weekly_report_settings.py backend/app/routes/auth.py backend/app/tests/test_weekly_report_employee_template_api.py
git commit -m "feat(weekly-report): 员工模板配置 API 与权限"
```

---

### Task 5: 员工周报 API

**Files:**
- Create: `backend/app/routes/employee_weekly_report.py`
- Create: `backend/app/services/weekly_report_eligibility.py`
- Modify: `backend/app/main.py`（注册 router）
- Test: `backend/app/tests/test_employee_weekly_report_api.py`

**Interfaces:**
- Produces（prefix `/v1/employee/weekly-reports`）：
  - `GET /my?weekKey=` → `{"weekKey": str, "config": dict, "report": dict | None}`（与主管端同形）
  - `PUT /my` body `{weekKey, formType, textContent, metrics, items, submit}` → `{...}` 同主管端保存返回
  - `GET /history?limit=12` → `{"items": [{"reportId", "weekKey", "status", "submittedAt", "formType"}]}`
  - `GET /{report_id}` → 报告详情，非本人 403
- Produces（`services/weekly_report_eligibility.py`）：
  - `is_employee_reporter(db, employee) -> bool`：`department_leader`/`hr`/`admin` 均不在 `build_access_context(db, employee).roles` 中，且有 `department_id`、`account_status == "enabled"`。
  - `eligible_employees(db, department_id) -> list[Employee]`：该部门所有满足上述条件的人。
- 路由内的 `_require_employee_reporter(db, user)` 调用 `is_employee_reporter`，不通过则 403。

- [ ] **Step 1: 写失败测试**

```python
def test_employee_can_save_and_submit_own_report(client, employee_token, dept):
    # PUT /my submit=false -> status DRAFT；submit=true -> SUBMITTED
    # GET /my 返回刚保存内容

def test_employee_cannot_read_others_report(client, employee_token, other_employee_report):
    # GET /{id} -> 403

def test_leader_cannot_use_employee_endpoint(client, leader_token):
    # PUT /my -> 403
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest backend/app/tests/test_employee_weekly_report_api.py -q`
Expected: FAIL（404）。

- [ ] **Step 3: 实现**

新路由文件复用 `weekly_report_store` 与 `weekly_report_config.serialize_effective_config(..., report_type=REPORT_TYPE_EMPLOYEE)`；请求模型复制主管端字段名（camelCase alias）；提交时 `department_id` 取当前 `user.department_id`，`report_type=REPORT_TYPE_EMPLOYEE`；历史列表按 `reporter_id + report_type` 倒序。`main.py` 导入并 `include_router`，放在其他 `/v1/employee/*` 路由旁边。

- [ ] **Step 4: 跑测试**

Run: `python -m pytest backend/app/tests/test_employee_weekly_report_api.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add backend/app/routes/employee_weekly_report.py backend/app/services/weekly_report_eligibility.py backend/app/main.py backend/app/tests/test_employee_weekly_report_api.py
git commit -m "feat(weekly-report): 员工周报读写 API"
```

---

### Task 6: 汇总页 API `/overview`

**Files:**
- Modify: `backend/app/routes/weekly_report.py`
- Test: `backend/app/tests/test_weekly_report_overview_api.py`

**Interfaces:**
- Produces: `GET /v1/weekly-reports/overview?weekKey=YYYY-Www` →

```json
{"weekKey": "...", "departments": [{
  "departmentId": "...", "departmentName": "...",
  "leaderReport": {"submitted": false, "reporterName": null, "submittedAt": null, "riskCount": 0, "reportId": null},
  "employeeReports": {"total": 10, "submitted": 6, "pending": 4,
    "reports": [{"employeeId": "...", "name": "...", "status": "SUBMITTED", "submittedAt": "...", "reportId": "...", "formType": "text"}],
    "pendingEmployees": [{"employeeId": "...", "name": "..."}]}
}]}
```
- 权限：`weekly-report:summary:view`；HR/admin 全部门，`Department.leader_id == user.id` 仅本部门，其余 403。
- 路由必须定义在 `/{report_id}` 之前。

- [ ] **Step 1: 写失败测试**

```python
def test_overview_hr_sees_all_departments(...)
def test_overview_leader_sees_own_department_only(...)
def test_overview_employee_forbidden(...)
def test_overview_totals_exclude_department_reports(...)  # employeeReports.total 只数普通员工
def test_overview_lists_pending_employee_names(...)       # pendingEmployees 含未交者姓名，已交者不出现
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest backend/app/tests/test_weekly_report_overview_api.py -q`
Expected: FAIL（404）。

- [ ] **Step 3: 实现**

按部门查 `Department`；主管报告取 `report_type=department` 该部门最新一条；员工总数 = `eligible_employees(db, department_id)` 的长度（Task 5 的 service）；员工报告取 `report_type=employee`；`pendingEmployees` = 有资格但该周无 `SUBMITTED` 报告的人（按姓名排序）。`leaderReport` 里的 `riskCount` 用现有报告 `risks` 计算口径。

- [ ] **Step 4: 跑测试**

Run: `python -m pytest backend/app/tests/test_weekly_report_overview_api.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add backend/app/routes/weekly_report.py backend/app/tests/test_weekly_report_overview_api.py
git commit -m "feat(weekly-report): 周报汇总页 overview API"
```

---

### Task 7: 提醒配置 API

**Files:**
- Create: `backend/app/services/weekly_report_reminder.py`
- Create: `backend/app/routes/weekly_report_reminder_settings.py`
- Modify: `backend/app/main.py`
- Test: `backend/app/tests/test_weekly_report_reminder_settings_api.py`

**Interfaces:**
- Produces（`weekly_report_reminder.py`）：
  - `get_or_create_config(db) -> WeeklyReportReminderConfig`
  - `serialize_config(cfg) -> dict`（camelCase：`enabled,firstWeekday,firstTime,secondEnabled,secondWeekday,secondTime,hrDigestEnabled`）
  - `update_config(db, *, data: dict, actor_id: str) -> WeeklyReportReminderConfig`
- Produces（路由，prefix `/v1/weekly-report-reminder`）：`GET /config`、`PUT /config`，均 `_require_manage`（`has_weekly_report_manage`）。

- [ ] **Step 1: 写失败测试**

```python
def test_get_config_creates_defaults(client, hr_token):
    # 默认 firstWeekday=5, firstTime="17:00", secondEnabled=False, hrDigestEnabled=True

def test_put_config_validates_time_and_weekday(client, hr_token):
    # "25:00" -> 422/400；weekday=8 -> 422/400；合法值落库并能读回

def test_leader_cannot_update_config(client, leader_token):
    # PUT /config -> 403
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest backend/app/tests/test_weekly_report_reminder_settings_api.py -q`
Expected: FAIL（404）。

- [ ] **Step 3: 实现**

Pydantic 模型 `ReminderConfigRequest`：`enabled: bool`、`first_weekday: int = Field(ge=1, le=7, alias="firstWeekday")`、`first_time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$", alias="firstTime")`，second 同规则；`hr_digest_enabled`。`update_config` 写 `updated_by/updated_at` 并 commit。`main.py` 注册路由。

- [ ] **Step 4: 跑测试**

Run: `python -m pytest backend/app/tests/test_weekly_report_reminder_settings_api.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add backend/app/services/weekly_report_reminder.py backend/app/routes/weekly_report_reminder_settings.py backend/app/main.py backend/app/tests/test_weekly_report_reminder_settings_api.py
git commit -m "feat(weekly-report): 提醒配置 API"
```

---

### Task 8: 提醒调度器

**Files:**
- Modify: `backend/app/services/weekly_report_reminder.py`（目标筛选与发送）
- Create: `backend/app/services/weekly_report_reminder_scheduler.py`
- Modify: `backend/app/services/feishu_card.py`（提醒卡与汇总卡）
- Modify: `backend/app/main.py`（start/stop）
- Test: `backend/app/tests/test_weekly_report_reminder_scheduler.py`

**Interfaces:**
- Produces:
  - `due_reminder(config, now: datetime) -> tuple[str, str] | None` → `("first"|"second", week_key)`；窗口 `[time, time+10min)`；`first` 用 `week_key_for(now.date())`，`second` 用 `week_key_for(now.date() - timedelta(days=7))`。
  - `collect_targets(db, week_key) -> list[ReminderTarget]`，`ReminderTarget(employee_id, target_type, department_id)`；普通员工 + 未交主管；跳过停用、无部门、模板未发布/未启用、无 `feishu_open_id` 的人。
  - `send_reminders(db, client, *, kind: str, week_key: str) -> dict` → `{"sent": int, "skipped": int, "failed": int}`；每条发送先插 `WeeklyReportReminderLog(status="pending")`，唯一键冲突即 skip，成功后置 `sent`，异常置 `failed` 并记 `safe_exception_text`。
  - 调度器：`JOB_NAME = "weekly_report_reminder"`、`_TICK_SECONDS = 60`、`run_weekly_reminder(now=None)` 加 `@observed_job(JOB_NAME)`、`start()/stop()/get_scheduler_status()`。
  - 卡片（`feishu_card.py`）：`ACTION_WEEKLY_REPORT_REMINDER_START = "weekly_report_reminder_start"`、`build_weekly_report_reminder_card(*, week_key: str, is_leader: bool, url: str)`（按钮「去网页填写」为链接、「在飞书里填」为上述 action，value 含 `week_key`）、`build_weekly_report_digest_card(*, week_key: str, departments: list[dict])`。
- Consumes: `is_employee_reporter` / `eligible_employees`（Task 5）、`serialize_effective_config(..., report_type="employee")`（Task 2）。
- 发送使用 `feishu_client.send_card_message(open_id, card)`。

- [ ] **Step 1: 写失败测试**

```python
def test_due_reminder_inside_window(...)          # 周五 17:00-17:09 命中 first
def test_due_reminder_outside_window_returns_none(...)
def test_second_reminder_targets_previous_week(...)
def test_send_is_deduplicated(db, fake_client):
    # 连跑两次 send_reminders -> fake_client 只收到一次；log 只有一条 sent
def test_targets_skip_submitted_and_unpublished_departments(...)
def test_failed_send_is_logged_and_retried_next_tick(db, failing_client):
    # 第一次抛异常 -> status=failed；第二次唯一键冲突 -> 不重试
def test_reminder_card_has_web_and_feishu_buttons():
    # 卡片 JSON 同时含 url 按钮与 ACTION_WEEKLY_REPORT_REMINDER_START 按钮
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest backend/app/tests/test_weekly_report_reminder_scheduler.py -q`
Expected: FAIL（函数不存在）。

- [ ] **Step 3: 实现**

`weekly_report_reminder.py` 按上述签名实现；员工卡用本任务新增的 `feishu_card.build_weekly_report_reminder_card(...)`，HR 汇总卡用 `build_weekly_report_digest_card(...)`。调度器照 `feishu_daily_push_scheduler.py`：daemon 线程、60 秒 tick、`_is_reminder_window` 复用 `due_reminder`、`start/stop/get_scheduler_status`。`main.py` 启动块调用 `start()`，关闭块 `stop()`。

- [ ] **Step 4: 跑测试**

Run: `python -m pytest backend/app/tests/test_weekly_report_reminder_scheduler.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add backend/app/services/weekly_report_reminder.py backend/app/services/weekly_report_reminder_scheduler.py backend/app/services/feishu_card.py backend/app/main.py backend/app/tests/test_weekly_report_reminder_scheduler.py
git commit -m "feat(weekly-report): 未提交周报飞书提醒调度器"
```

---

### Task 9: 飞书端员工流程与卡片

**Files:**
- Modify: `backend/app/services/feishu_weekly_report.py`
- Modify: `backend/app/services/feishu_card.py`
- Modify: `backend/app/routes/feishu_bot.py`
- Test: `backend/app/tests/test_feishu_employee_weekly_report.py`

**Interfaces:**
- Produces（`feishu_weekly_report.py`）：
  - `employee_config(db, employee) -> dict`（员工部门已发布模板；未发布回落默认四段）
  - `submit_employee_text_report(db, *, employee, week_key, form_value) -> WeeklyReport`
  - `create_employee_sheet_report(db, *, employee, week_key, sheets) -> dict`
  - `submit_employee_sheet_report(db, *, employee, week_key, form_value) -> WeeklyReport`
  - `submit_employee_table_form(db, *, employee, week_key, form_value) -> WeeklyReport`
  - `is_employee_reporter(db, employee) -> bool`（调用 `services/weekly_report_eligibility.py`）
- Produces（`feishu_card.py`）：现有卡片构造函数加关键字参数 `report_type: str = "department"`，并写入按钮 value。
- Consumes: Task 8 的 `ACTION_WEEKLY_REPORT_REMINDER_START`、`build_weekly_report_reminder_card`、`build_weekly_report_digest_card`。
- 分流规则：`_handle_weekly_report_chat` 先看 `leader_departments`，非空走主管流程；否则 `is_employee_reporter` 为真走员工流程；都没有发错误卡。`_handle_weekly_report_action` 读 `value["report_type"]` 选择对应 submit 函数。

- [ ] **Step 1: 写失败测试**

```python
def test_chat_routes_department_leader_to_leader_flow(...)
def test_chat_routes_plain_employee_to_employee_flow(...)
def test_manager_who_is_not_leader_uses_employee_flow(...)   # 有下属但非部门负责人
def test_employee_text_submit_saves_employee_report(...)
def test_employee_cannot_submit_for_other_department(...)     # value 里伪造 department_id 无效
def test_reminder_start_action_opens_employee_choice_card(...)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest backend/app/tests/test_feishu_employee_weekly_report.py -q`
Expected: FAIL（未知 action / 员工被判为无部门主管）。

- [ ] **Step 3: 实现**

员工流程复用现有卡片（选择形式 → 文字/表格表单 → 已保存卡），部门名取 `employee.department.name`；表格版 `create_employee_sheet_report` 建表时在标题里带员工姓名+周次（正文不进日志）。所有 submit 动作以点击者 `employee.id` 落库，忽略 value 里的任何 `employee_id`。提醒卡「在飞书里填」按钮动作为 `ACTION_WEEKLY_REPORT_REMINDER_START`，value 含 `week_key`；该动作在 `_handle_weekly_report_action` 里按角色直接发选择卡。`__all__` 补新常量/函数。

- [ ] **Step 4: 跑测试**

Run: `python -m pytest backend/app/tests/test_feishu_employee_weekly_report.py backend/app/tests/test_feishu_weekly_report.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add backend/app/services/feishu_weekly_report.py backend/app/services/feishu_card.py backend/app/routes/feishu_bot.py backend/app/tests/test_feishu_employee_weekly_report.py
git commit -m "feat(weekly-report): 飞书端员工周报与提醒卡片"
```

---

### Task 10: 前端员工周报页面

**Files:**
- Create: `frontend/src/api/employeeWeeklyReport.ts`
- Create: `frontend/src/views/employee/EmployeeWeeklyReports.vue`
- Modify: `frontend/src/router/index.ts`
- Modify: `frontend/src/navigation/workspaces.ts`
- Test: `frontend/tests/employee-weekly-report-ui.test.ts`

**Interfaces:**
- Produces: `employeeWeeklyReportApi.getMy(weekKey) / saveMy(payload) / history() / getReport(id)`，路径 `/employee/weekly-reports/...`。
- 路由 `/employee/weekly-reports`，`meta.permission = "weekly-report:employee:submit"`；员工工作区菜单加「周报」。
- `auth.py` 的 `ROLE_UI_PERMISSIONS["employee"]` 增加 `"weekly-report:employee:submit"`。

- [ ] **Step 1: 写失败测试**

```python
test("employee weekly report route uses employee permission", ...)
test("employee workspace exposes 周报 menu item", ...)
test("employee weekly api uses /employee/weekly-reports paths and no /v1 prefix", ...)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd frontend && npm run test:ci`
Expected: FAIL。

- [ ] **Step 3: 实现**

页面结构对齐 `frontend/src/views/leader/WeeklyReport.vue`：周次选择、文字/表格切换、草稿/提交、`published=false` 提示。文字版按 `config.fields` 渲染（`metric_table` 渲染指标行），表格版渲染指标行列 + 事项行（复用 `weeklyReportFields.ts`）。历史列表点击进入只读详情。路由与菜单按现有 `workspaces.ts` 结构追加；`router/index.ts` 在 employee 路由段追加。

- [ ] **Step 4: 跑测试与构建**

Run: `cd frontend && npm run test:ci && npm run build`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add frontend/src/api/employeeWeeklyReport.ts frontend/src/views/employee/EmployeeWeeklyReports.vue frontend/src/router/index.ts frontend/src/navigation/workspaces.ts frontend/tests/employee-weekly-report-ui.test.ts backend/app/routes/auth.py
git commit -m "feat(weekly-report): 员工端周报页面"
```

---

### Task 11: 前端汇总页

**Files:**
- Modify: `frontend/src/api/weeklyReport.ts`
- Create: `frontend/src/views/leader/WeeklyReportOverview.vue`
- Modify: `frontend/src/router/index.ts`
- Modify: `frontend/src/navigation/workspaces.ts`
- Test: `frontend/tests/weekly-report-overview-ui.test.ts`

**Interfaces:**
- Produces: `weeklyReportApi.getOverview(weekKey)` → `WeeklyReportOverviewResponse`（字段与 Task 6 一致）；路由 `/weekly-report-summary`，权限 `weekly-report:summary:view`；HR/管理员与主管工作区菜单各加「周报汇总」。

- [ ] **Step 1: 写失败测试**

```python
test("overview route requires weekly-report:summary:view", ...)
test("overview renders leader and employee columns", ...)  # 用源码契约断言关键文案/字段
test("overview api calls /weekly-reports/overview", ...)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd frontend && npm run test:ci`
Expected: FAIL。

- [ ] **Step 3: 实现**

页面：周次选择 + 部门行；每行两栏（主管周报、员工周报 x/y）；员工栏展开显示 `pendingEmployees` 未交名单与已交报告链接（走现有周报详情弹层或跳转主管周报页）。加载失败显示 `ElAlert`，无数据显示 `ElEmpty`。

- [ ] **Step 4: 跑测试与构建**

Run: `cd frontend && npm run test:ci && npm run build`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add frontend/src/api/weeklyReport.ts frontend/src/views/leader/WeeklyReportOverview.vue frontend/src/router/index.ts frontend/src/navigation/workspaces.ts frontend/tests/weekly-report-overview-ui.test.ts
git commit -m "feat(weekly-report): 周报汇总页"
```

---

### Task 12: 配置页：员工模板与提醒设置

**Files:**
- Modify: `frontend/src/api/weeklyReport.ts`
- Modify: `frontend/src/views/system/WeeklyReportSettings.vue`
- Modify: `frontend/src/views/system/WeeklyReportFieldEditor.vue`（如需要支持 `readonly`）
- Test: `frontend/tests/weekly-report-reminder-settings-ui.test.ts`

**Interfaces:**
- Consumes: Task 4 的 `reportType` 查询参数、Task 7 的 `GET/PUT /weekly-report-reminder/config`。
- Produces: `weeklyReportApi.getDepartments(reportType) / getDepartmentConfig(id, reportType) / saveDepartmentConfig(id, payload, reportType) / publishDepartment(id, reportType) / getGeneralConfig(reportType) / saveGeneralConfig(payload, reportType) / getReminderConfig() / updateReminderConfig(payload)`（现有函数补 `reportType` 参数，默认 `"department"`）。
- 权限：`system:weekly-report:manage` 可切换两种类型、编通用字段；`weekly-report:employee-template:manage` 只能看 `reportType="employee"`、只编本部门、通用字段只读。

- [ ] **Step 1: 写失败测试**

```python
test("settings page has report type switch and passes reportType to api", ...)
test("leader sees employee type with only own department editable", ...)
test("general fields are readonly for non-manager", ...)
test("settings page renders reminder section with weekday/time controls", ...)
test("reminder api uses /weekly-report-reminder/config", ...)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd frontend && npm run test:ci`
Expected: FAIL。

- [ ] **Step 3: 实现**

- 顶部加「模板类型」切换（主管周报 / 员工周报），切换时所有请求带 `reportType`。
- 非 `system:weekly-report:manage` 时不渲染部门下拉（固定本人部门），通用字段区 `readonly` 并提示「由 HR 配置」。
- 增加「提醒设置」折叠区：总开关、第一次提醒（周几 + 时间）、补提醒开关（周几 + 时间）、HR 汇总卡开关、保存按钮；只在 `system:weekly-report:manage` 下渲染。星期用 1-7 选择（1=周一）。

- [ ] **Step 4: 跑测试与构建**

Run: `cd frontend && npm run test:ci && npm run build`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add frontend/src/api/weeklyReport.ts frontend/src/views/system/WeeklyReportSettings.vue frontend/src/views/system/WeeklyReportFieldEditor.vue frontend/tests/weekly-report-reminder-settings-ui.test.ts
git commit -m "feat(weekly-report): 配置页支持员工模板与提醒设置"
```

---

### Task 13: 全量验证与文档

**Files:**
- Modify: `backend/app/tests/test_observability.py`（补提醒任务与员工提交的关联 ID 用例）
- Modify: `docs/23-待办快照-20261127.md`（勾掉三项，记录 0055/0056）
- Test: 全部

- [ ] **Step 1: 补可观测性测试**

```python
def test_weekly_reminder_job_logs_share_run_id(caplog, ...)
def test_employee_submit_log_has_request_id_and_no_content(...)
```

- [ ] **Step 2: 跑后端全量**

Run: `python -m pytest -q`
Expected: 全 PASS。

- [ ] **Step 3: 跑静态检查与前端全量**

Run: `ruff check backend/app agent-service/app && cd frontend && npm run test:ci && npm run test:component && npm run build`
Expected: 无 error；构建成功。

- [ ] **Step 4: 更新文档并提交**

```bash
git add docs/23-待办快照-20261127.md backend/app/tests/test_observability.py
git commit -m "docs: 更新周报三项进度与迁移号"
```

---

## 执行顺序与依赖

1 → 2 → 3 → {4,5,6} → 7 → 8 → 9 → {10,11,12} → 13。
Task 8 自带提醒卡与汇总卡；Task 9 只负责把 `ACTION_WEEKLY_REPORT_REMINDER_START` 接进机器人动作分派，并实现员工填报流程，因此两者可独立评审。
