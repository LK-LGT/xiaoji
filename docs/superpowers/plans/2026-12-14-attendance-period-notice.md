# 考勤周/月提醒与月度核对 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 每人每周一收到上周异常打卡；每月 28 号收到当月 1–27 号异常；次月 2 号收到上月考勤核对卡并可「确认/异议」，逾期先催一次、满 3 天锁定。无排班部门（版房/直播/仓储/客服）只判「正常/缺卡」，不判迟到早退，且不再收每日异常提醒。

**Architecture:** 一套「周期通知」服务 + 一张逐人发送日志表 + 一张月度核对状态表 + 一张异议表。调度沿用 `attendance_anomaly_notice_scheduler` 的成熟形态（60s tick、UTC+8、`@observed_job`、分布式锁、批次即状态、错过可补跑），在同一个 tick 里判断 5 个触发点（周一周报、28 号月报、2 号核对、截止日催办、截止+3 天锁定）。

**Tech Stack:** Python 3.12 / FastAPI / SQLAlchemy 2 / Alembic / SQLite + PostgreSQL / Vue 3 + Element Plus / pytest / Vitest

**Spec:** `framework/docs/34-考勤周期提醒与月度核对-20261214.md`（本计划 Task 8 产出）

## Global Constraints

- 业务时间按 **UTC+8**；调度用 `weekly_report_reminder.local_now()`，禁止服务器 `datetime.now()`。
- 触发点（全部北京时间）：**周一 10:00** 推上周一~周日；**每月 28 号 10:00** 推当月 1–27 号；**次月 2 号 10:00** 推上月全月核对卡；**核对截止日（默认 5 号）10:00** 对未确认者发一次催办；**截止日 +3 天（默认 8 号）10:00** 对仍未确认者锁定。
- 卡片**只列异常日**；周卡全正常时退化为「上周考勤无异常」；月卡异常全部列出，不截断。
- 无排班部门：`ATTENDANCE_NO_SHIFT_DEPARTMENTS` 按**部门名**配置（默认 `版房,直播部,仓储部,客服部`），**包含其全部下级部门**（仓储部 → 广州分部 → 包装小组/发货分拣打包组/售后拆件；发货分拣打包组 → 晚班发货小组；版房 → 纸样组/车板组；客服部 → 客服小组/售后小组）。这些部门**停发每日异常提醒**，周期卡只判「正常 / 缺上班卡 / 缺下班卡 / 无打卡记录 / 休息（免打卡）」，**不出现迟到/早退/具体打卡时间**。
- 异常口径：周期卡里的「异常」= `late` / `early_leave` / `missing_punch`；`overtime`、`outside` 不计异常；`leave` 单独计为「休息/请假」，不算异常。
- 默认 **关闭**：`ATTENDANCE_PERIOD_NOTICE_ENABLED=false`；补跑窗口 2 天；单次发送最多重试 3 次。
- 考勤只产出 `reference_only` 证据，**禁止**写 `MetricValue` 算分集。
- 日志、接口、异常信息不得出现 `feishu_open_id`、姓名、卡片正文、`raw_json`；日志只记 `employee_id`、`period_key`、`notice_type`、`status`。
- 新表兼容 SQLite 与 PostgreSQL；只新增表，不改存量表（迁移 `0057`）。
- API 统一 `{"code": 0, "data": ...}`；HR 侧权限 `PermissionAction.SYNC_ATTENDANCE`。
- 测试注入 `db` / `client` / `now`，不依赖真实飞书；测试用例不写死真实凭据。
- **本计划不自动执行 git commit**：每个任务结束只跑测试并汇报，用户明确说「提交」后再提交。

## Review Focus

1. **周界与月界**：周一推的是「上周」，28 号推的是「1–27 号」，2 号核对的是「上月整月」；跨年（1 月 1 日、12 月 28 日）不能错位。对应 Task 2 的 `test_week_bounds_*` / `test_period_bounds_year_rollover`。
2. **无排班判定按子树**：配置写的是部门名，命中必须包含下级，且部门改名/同步后仍按名字解析。对应 Task 2 的 `test_no_shift_matches_subtree`。
3. **只推一次**：`(notice_type, period_key, employee_id)` 唯一键；补跑、重启、重复 tick 都不重发。对应 Task 4 的 `test_sends_once_per_period`。
4. **核对状态机**：pending → confirmed / disputed / reminded → locked；已确认后不再催办、不再锁定；异议不改考勤数据，只留痕。对应 Task 6 的 `test_confirm_stops_reminder` / `test_dispute_keeps_pending`。
5. **卡片交互归属**：只有卡片上的本人能点确认/异议（复用现有 `open_id` 与会话校验模式）。对应 Task 6 的 `test_other_person_cannot_confirm`。
6. **每日异常提醒停发无排班部门**：不能误伤有排班部门（发货分拣打包组、包装小组等被配置包含，需用测试钉死名单）。对应 Task 4 的 `test_daily_notice_excludes_no_shift_departments`。

---

### Task 1: 配置、模型与迁移 0057

**Files:**
- Modify: `backend/app/core/config.py`（在考勤异常提醒配置块 `:546-556` 后追加）
- Create: `backend/app/domain/attendance_period_models.py`
- Modify: `backend/app/domain/models.py`（文末导入新模型模块，与 `attendance_notice_models` 同一处）
- Create: `backend/migrations/versions/0057_attendance_period_notice.py`
- Test: `backend/app/tests/test_attendance_period_notice_models.py`

**Interfaces (produces):**

```python
# attendance_period_models.py
class AttendancePeriodNoticeLog(Base):      # attendance_period_notice_log
    # id, notice_type(weekly|monthly|reconcile|remind|lock), period_key,
    # employee_id(FK employee.id), period_start, period_end,
    # status(pending|sending|sent|failed|skipped_no_open_id),
    # attempts, next_attempt_at, sent_at, last_error, summary(JSON), created_at, updated_at
    # UniqueConstraint("notice_type", "period_key", "employee_id")

class AttendanceMonthReconcile(Base):       # attendance_month_reconcile
    # id, employee_id(FK), period_key, period_start, period_end,
    # status(pending|confirmed|disputed|reminded|locked),
    # confirmed_at, dispute_count, remind_sent_at, locked_at, card_message_id,
    # created_at, updated_at
    # UniqueConstraint("employee_id", "period_key")

class AttendanceMonthDispute(Base):         # attendance_month_dispute
    # id, employee_id(FK), period_key, work_date, reason, note,
    # source(card|chat), status(pending|accepted|rejected),
    # handled_by(FK employee.id, nullable), handled_at, created_at
    # Index("ix_attendance_month_dispute_period", "period_key", "status")
```

**Config keys（新增，全部带默认值）：**

```python
attendance_period_notice_enabled: bool = False          # ATTENDANCE_PERIOD_NOTICE_ENABLED
attendance_period_notice_hour: int = 10                 # 统一 10:00
attendance_weekly_notice_weekday: int = 0               # 0=周一
attendance_monthly_notice_day: int = 28                 # 28 号推 1–27
attendance_monthly_notice_end_day: int = 27
attendance_reconcile_notice_day: int = 2                # 次月 2 号核对
attendance_reconcile_deadline_day: int = 5              # 截止日
attendance_reconcile_lock_after_days: int = 3           # 截止 +3 天锁定
attendance_no_shift_departments: str = "版房,直播部,仓储部,客服部"
attendance_period_notice_catchup_days: int = 2
attendance_period_notice_max_attempts: int = 3
```

**Steps:**

- [x] 先写 `test_attendance_period_notice_models.py`：建表、唯一键冲突、`status` 默认值、`period_start/period_end` 为 `date`；跑 `python -m pytest backend/app/tests/test_attendance_period_notice_models.py -q` 必须失败（表不存在）。
- [x] 写模型；`models.py` 末尾 `from .attendance_period_models import (...)  # noqa: F401`。
- [x] 写迁移：`op.create_table` 三张表 + 索引 + 唯一约束；不改存量表。
- [x] 测试通过：`python -m pytest backend/app/tests/test_attendance_period_notice_models.py -q`。
- [x] `ruff check backend/app/domain/attendance_period_models.py backend/migrations/versions/0057_attendance_period_notice.py`。

---

### Task 2: 周期口径与考勤判定（纯函数）

**Files:**
- Create: `backend/app/services/attendance_period_notice.py`
- Test: `backend/app/tests/test_attendance_period_notice_period.py`

**Interfaces (produces):**

```python
WEEKLY = "weekly"
MONTHLY = "monthly"
RECONCILE = "reconcile"

def week_bounds(ref: date) -> tuple[date, date]          # 上一个周一到周日
def month_bounds(ref: date) -> tuple[date, date]         # 当月 1 号 .. min(27, 月末)
def reconcile_bounds(ref: date) -> tuple[date, date]     # 上月 1 号 .. 月末
def period_key(notice_type: str, start: date) -> str     # weekly: "2026-W46"; monthly/reconcile: "2026-11"

def no_shift_department_ids(db) -> set[str]              # 配置部门名 → 子树 ID 集合
def is_no_shift_employee(db, department_id: str | None) -> bool

@dataclass(frozen=True)
class DayStatus:
    work_date: date
    weekday_label: str        # "周一"
    abnormal: bool
    label: str                # "迟到 18 分钟" | "缺上班卡" | "无打卡记录" | "休息（免打卡）" | "正常"

@dataclass(frozen=True)
class EmployeePeriod:
    employee: Employee
    start: date
    end: date
    no_shift: bool
    days: tuple[DayStatus, ...]
    counts: dict[str, int]    # late / early_leave / missing_punch / rest / normal
    absent_days: tuple[DayStatus, ...]   # 只含 abnormal=True，按日期升序

def build_employee_period(db, employee, start, end, *, no_shift: bool) -> EmployeePeriod
def build_periods(db, start, end, *, employee_ids=None) -> list[EmployeePeriod]
```

**判定规则（写死在函数里，测试钉死）：**

- 有排班部门：`check_in_result/check_out_result` 走 `attendance_sync.classify_record` 同一口径；`late`/`early_leave` 算分钟数：`(check_in_time - check_in_shift_time) // 60`，`early_leave` 用 `check_out_shift_time - check_out_time`；`missing_punch` 文案区分「缺上班卡 / 缺下班卡 / 缺上下班卡」。
- 无排班部门：只按打卡存在性判定——两边都有卡 → 正常（不比较时间）；只有一边 → 缺上班卡/缺下班卡；两边都无且无 `NoNeedCheck` → 无打卡记录；`check_*_result == "NoNeedCheck"` → 休息（免打卡），不算异常。
- 同一天多个班段（`shift_seq`）：按 `task_shift_type, shift_seq` 合并成一行，标签用「、」拼接；加班班段（`task_shift_type=1`）不计异常。
- 没有任何记录的日期**不补行**（没有排班即没有行）；周卡只渲染 `days` 里有的日期，月卡同理。
- `absent_days` 为空时卡片走「无异常」分支。

**Steps:**

- [x] 先写测试（全部纯函数、内存 SQLite + 工厂数据）：
  - `test_week_bounds_monday_and_sunday`
  - `test_week_bounds_year_rollover`（2026-01-01 周一 → 上周 12-22~12-28）
  - `test_month_bounds_uses_first_to_27`
  - `test_reconcile_bounds_is_last_month_full`
  - `test_period_key_formats`
  - `test_late_minutes_from_shift_time`
  - `test_no_shift_normal_only_checks_presence`
  - `test_no_shift_missing_one_side`
  - `test_no_shift_no_punch_record`
  - `test_no_shift_noneedcheck_is_rest`
  - `test_no_shift_matches_subtree`
  - `test_scheduled_department_keeps_late_label`
  - `test_multi_shift_same_day_merged`
- [x] 实现；`python -m pytest backend/app/tests/test_attendance_period_notice_period.py -q` 全绿。
- [x] `ruff check backend/app/services/attendance_period_notice.py`。

---

### Task 3: 四张卡片

**Files:**
- Modify: `backend/app/services/feishu_card.py`
- Test: `backend/app/tests/test_attendance_period_notice_cards.py`

**Interfaces (produces):**

```python
build_attendance_weekly_card(*, employee_name, start: date, end: date,
                             absent_days: list[DayStatus], counts: dict,
                             no_shift: bool, url: str = "") -> dict
build_attendance_monthly_card(*, employee_name, start: date, end: date,
                              absent_days: list[DayStatus], counts: dict,
                              no_shift: bool, url: str = "") -> dict
build_attendance_reconcile_card(*, employee_name, period_label: str,
                                absent_days: list[DayStatus], counts: dict,
                                no_shift: bool, employee_id: str,
                                period_key: str, url: str = "") -> dict
build_attendance_reconcile_result_card(*, period_label: str, status: str) -> dict
build_attendance_reconcile_remind_card(*, employee_name, period_label, absent_days, counts, employee_id, period_key) -> dict
```

**Action 常量（新增）：**

```python
ACTION_ATTENDANCE_RECONCILE_CONFIRM = "attendance_reconcile_confirm"
ACTION_ATTENDANCE_RECONCILE_DISPUTE = "attendance_reconcile_dispute"
ACTION_ATTENDANCE_RECONCILE_DETAIL  = "attendance_reconcile_detail"
```

**卡片要点：**

- 标题：周卡 `上周打卡记录 · 11/16 – 11/22`（`turquoise`）；月卡 `本月考勤 · 11/01 – 11/27`（`orange`）；核对卡 `11 月考勤核对`（`blue`）。
- 周卡/月卡：有异常列出 `11/16 周一 09:18 → 19:20 迟到 18 分钟`（无排班只写 `正常/缺上班卡/...`）；全正常时正文为「上周考勤无异常」/「本月考勤无异常」。
- 核对卡按钮：`确认无误`（primary）、`有异议`（default）、`查看明细`（url，可空则不渲染）；`value` 里带 `employee_id`、`period_key`，**不带 open_id**。
- 所有卡：不出现工号、open_id、部门名；底部「查看我的考勤」按钮仅当 `url` 非空。
- 卡片正文长度：月卡最多 27 行 + 合计，超长时仅压缩为「日期 + 标签」单行（不截断条目数）。

**Steps:**

- [x] 先写测试，断言：标题、`header_template`、异常行文案、无异常分支、无排班分支无时间/迟到字样、按钮 `value` 字段、`url` 为空时不出现按钮、长月卡不丢条目（27 条异常全部出现）。
- [x] 实现，复用 `build_card` / `_markdown` / `_button`；`python -m pytest backend/app/tests/test_attendance_period_notice_cards.py -q` 全绿。

---

### Task 4: 周期发送 + 每日异常提醒排除无排班部门

**Files:**
- Modify: `backend/app/services/attendance_period_notice.py`
- Modify: `backend/app/services/attendance_anomaly_notice.py:98`（`collect_candidates`）
- Test: `backend/app/tests/test_attendance_period_notice_sending.py`
- Test: `backend/app/tests/test_attendance_anomaly_notice_candidates.py`（追加）

**Interfaces (produces):**

```python
def notify_period(db, notice_type: str, period_key: str, start: date, end: date,
                  *, now: datetime, client: Any, web_base_url: str = "") -> dict
# 返回 {"period_key", "notice_type", "candidate_count", "sent", "failed", "skipped"}
```

行为：

- 候选 = 该周期内有考勤记录的在职员工（`Employee.employment_status == "active"`）。
- 先按唯一键占位（`status=pending`），已存在 `sent` 直接跳过；`failed` 且 `attempts < max` 重试。
- 无 `feishu_open_id` → `skipped_no_open_id`，不抛。
- 发送失败 → `logger.warning("考勤周期提醒发送失败 notice_type=%s period_key=%s employee_id=%s attempt=%s error=%s", ...)`，写 `last_error=type(exc).__name__`，不写异常正文。
- 成功 → `sent_at` + `summary` 快照（异常天数统计）。
- 每日异常提醒：`collect_candidates` 先算 `no_shift_department_ids(db)`，再排除这些部门（按 `Employee.department_id`）的员工。

**Steps:**

- [x] 先写测试：
  - `test_sends_once_per_period`（重复调用不重发）
  - `test_retries_failed_until_max`
  - `test_missing_open_id_is_skipped`
  - `test_failure_logs_warning_without_sensitive_values`
  - `test_daily_notice_excludes_no_shift_departments`（构造版房/发货分拣打包组两名员工，只有后者被排除？——不，**两者都排除**；再构造客服部下属售后小组员工也被排除；研发部员工被保留）
  - `test_daily_notice_keeps_scheduled_departments`
- [x] 实现；`python -m pytest backend/app/tests/test_attendance_period_notice_sending.py backend/app/tests/test_attendance_anomaly_notice_candidates.py -q` 全绿。

---

### Task 5: 调度线程（5 个触发点 + 补跑 + 锁）

**Files:**
- Create: `backend/app/services/attendance_period_notice_scheduler.py`
- Modify: `backend/app/main.py`（启动/停止接线，与 `attendance_anomaly_notice_scheduler` 同处）
- Test: `backend/app/tests/test_attendance_period_notice_scheduler.py`

**Interfaces (produces):**

```python
JOB_NAME = "attendance_period_notice"

def due_jobs(now: datetime) -> list[tuple[str, str]]   # [(notice_type, period_key)]
def run_once(*, now: datetime | None = None, client: Any | None = None,
             db: Session | None = None) -> dict
def start_scheduler() -> None
def stop_scheduler() -> None
def get_scheduler_status() -> dict
```

触发判断（全部 `>= hour:00` 才执行，避免提前发）：

| notice_type | 条件 | 周期 |
|---|---|---|
| `weekly` | `weekday == 0` | 上周一~周日 |
| `monthly` | `day == 28` | 当月 1–27 |
| `reconcile` | `day == 2` | 上月整月 |
| `remind` | `day == 5` | 上月核对未确认者 |
| `lock` | `day >= 5 + 3`（且本月内） | 上月仍未确认者 |

- 补跑：`due_jobs` 额外返回「触发日已过但当日未完成」的周期（在 `catchup_days` 内），进程重启不丢。
- 锁：复用 `attendance_anomaly_notice_scheduler` 的锁实现（`_LOCK_TTL_SECONDS = 1800`），拿不到锁直接跳过并 `skip_count += 1`。
- 开关：`settings.attendance_period_notice_enabled` 为假时 `run_once` 直接返回 `{"status": "disabled"}`，**不调用任何飞书接口**。
- 观测：`@observed_job(JOB_NAME)`，日志只打 `notice_type` / `period_key` / 计数。

**Steps:**

- [x] 先写测试：
  - `test_due_jobs_monday_weekly`
  - `test_due_jobs_28th_monthly`
  - `test_due_jobs_2nd_reconcile`
  - `test_due_jobs_remind_and_lock_days`
  - `test_no_job_before_hour`
  - `test_catchup_after_missed_day`
  - `test_run_once_disabled_does_not_send`
  - `test_lock_occupied_skips`
- [x] 实现 + `main.py` 接线（`startup` 里 `if settings.attendance_period_notice_enabled: start_scheduler()`，`shutdown` 里 stop）。
- [x] 测试全绿；`ruff check`。

---

### Task 6: 核对交互、异议落库、催办与锁定

**Files:**
- Create: `backend/app/services/attendance_reconcile.py`
- Modify: `backend/app/services/feishu_card.py`（Task 3 的常量已就位）
- Modify: `backend/app/routes/feishu_bot.py`（卡片 action 分发 + 对话异议改为落库）
- Test: `backend/app/tests/test_attendance_reconcile_flow.py`

**Interfaces (produces):**

```python
def get_or_create_reconcile(db, employee_id: str, period_key: str, start: date, end: date) -> AttendanceMonthReconcile
def confirm(db, *, employee_id: str, period_key: str, now: datetime) -> str   # "confirmed" | "already"
def open_dispute(db, *, employee_id: str, period_key: str, work_date: date,
                 reason: str, note: str, source: str) -> AttendanceMonthDispute
def due_reminders(db, period_key: str) -> list[AttendanceMonthReconcile]   # pending/disputed 且未催过
def mark_reminded(db, rows, now)
def due_locks(db, period_key: str, deadline: date, now: datetime) -> list[AttendanceMonthReconcile]
def mark_locked(db, rows, now)
def list_reconciles(db, period_key: str) -> list[dict]
```

状态机：`pending --confirm--> confirmed`；`pending --dispute--> disputed`（异议不改考勤，`dispute_count += 1`，仍属未确认）；`pending/disputed --催办--> reminded`（只发一次）；`reminded --截止+3天--> locked`；`confirmed` 任何情况不再催、不锁定。

卡片回调：

- `ACTION_ATTENDANCE_RECONCILE_CONFIRM`：校验点击者 `open_id` 对应员工的 `period_key` 一致，否则回「这张卡不是发给你的」；成功回执卡 `build_attendance_reconcile_result_card(status="confirmed")`，重复点回「已确认过」。
- `ACTION_ATTENDANCE_RECONCILE_DISPUTE`：转入对话流（复用 `feishu_attendance_intent.parse_dispute`），确认后写 `attendance_month_dispute`（`source="card"`）。
- 现有对话异议确认（`ACTION_ATTENDANCE_DISPUTE_CONFIRM`，`feishu_bot.py:2510+`）改为同时写 `attendance_month_dispute`（`source="chat"`），`session.collected` 保留。

**Steps:**

- [ ] 先写测试：
  - `test_confirm_sets_status_and_time`
  - `test_confirm_is_idempotent`
  - `test_other_person_cannot_confirm`
  - `test_dispute_keeps_pending_and_records_row`
  - `test_confirm_stops_reminder`
  - `test_reminder_sent_once`
  - `test_lock_after_three_days_marks_locked`
  - `test_confirmed_not_locked`
- [ ] 实现；`python -m pytest backend/app/tests/test_attendance_reconcile_flow.py -q` 全绿。
- [ ] 回归受影响的旧测试：`python -m pytest backend/app/tests -k "attendance" -q`。

---

### Task 7: API + 前端 HR 视图

**Files:**
- Modify: `backend/app/routes/v1/attendance.py`
- Modify: `frontend/src/api/attendance.ts`
- Modify: `frontend/src/views/system/AttendanceSyncManagement.vue`
- Test: `backend/app/tests/test_attendance_period_notice_api.py`
- Test: `frontend/tests/attendance-period-notice.test.ts`

**API（全部 `PermissionAction.SYNC_ATTENDANCE`）：**

```
GET  /v1/attendance/period-notice/status     → {enabled, running, hour, last_run_at, last_result}
GET  /v1/attendance/period-notice/logs?notice_type=&period_key=&page=&page_size=
GET  /v1/attendance/reconcile?period_key=    → 汇总 {confirmed, disputed, pending, reminded, locked} + 名单
POST /v1/attendance/reconcile/remind         → 手动催办（只对 pending/disputed）
POST /v1/attendance/reconcile/lock           → 手动锁定（只对 reminded）
GET  /v1/attendance/reconcile/disputes?period_key=&status=
```

**前端：** `AttendanceSyncManagement.vue` 增加两个 tab：
- 「周期提醒」：开关状态、最近一次运行、日志表（类型/周期/状态/成功失败数）。
- 「月度核对」：按周期筛选，状态统计条 + 名单表（姓名/部门/状态/确认时间/操作：催办、锁定）+ 异议列表。

**Steps:**

- [ ] 先写后端 API 测试（权限、分页、空周期、`{"code":0,"data":...}` 形状）。
- [ ] 实现 API；测试绿。
- [ ] 前端：`api/attendance.ts` 加类型与函数；页面两个 tab；`npm run test:ci`、`npm run test:component`、`npm run build` 全过。
- [ ] 前端测试覆盖：tab 渲染、状态统计文案、按钮禁用条件（`disabled` 当无 pending）。

---

### Task 8: 文档、交付证据与全量回归

**Files:**
- Create: `framework/docs/34-考勤周期提醒与月度核对-20261214.md`
- Modify: `framework/docs/23-待办快照-20261127.md`
- Modify: `framework/docs/28-考勤每日同步-20261204.md`（指向 34）
- Modify: `framework/docs/33-考勤异常次日提醒-20261211.md`（说明无排班部门停发）

**Steps:**

- [ ] 写 `docs/34`：口径表（5 个触发点）、卡片样例（4 张）、无排班部门规则、状态机、配置项、上线开关、回滚方式、未覆盖项。
- [ ] 跑全量：`python -m pytest -q`（从仓库根），记录 passed/skipped/耗时；`ruff check backend/app agent-service/app`；`cd frontend && npm run test:ci && npm run test:component && npm run build`。
- [ ] 真实证据（开关保持关闭）：
  - 调度器 `job_start/job_done` 日志各一行；
  - 一次「无排班部门」卡片的 dry-run 渲染（脚本构造 `EmployeePeriod` → `build_*_card` → 存 JSON 文件，不发飞书）；
  - 核对状态机的 DB 查询结果（pending/confirmed/locked 各一行）。
- [ ] 汇报文件清单、测试数、未覆盖项，**等用户授权后再 commit**。

---

## Self-Review

- 覆盖用户全部口径：周一推上周 ✅、28 号推 1–27 ✅、2 号核对+交互 ✅、无排班只判正常/缺卡不印时间 ✅、每日异常停发四部门 ✅、卡片只列异常 ✅、月卡全列 ✅、逾期先催再锁 ✅。
- 无排班按子树匹配，避免漏掉 纸样组/车板组/晚班发货小组/售后小组 等下级 ✅。
- 每日异常提醒的排除逻辑单独测试，避免「配置写错导致全公司停发」✅。
- 迁移号 `0057` 未占用（当前最新 `0056`）✅。
- 不做自动 commit，符合用户近期要求 ✅。
