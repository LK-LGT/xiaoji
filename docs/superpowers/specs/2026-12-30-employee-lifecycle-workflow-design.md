# 员工全生命周期工作流（入职—试用—转正—离职）设计

日期：2026-12-30
状态：待确认（方案 A：继续用飞书审批，本系统做花名册状态机 + 自动联动层）

## 1. 目标

把已做一半的员工生命周期工作流补齐，做到"审批/办理之后不用人再手工改表"：

1. **入职**：从飞书《待入职信息》选一条记录一键办理 → 创建（或复用）系统账号 + 回写飞书《员工在职花名册》（新增行或更新为 `员工状态=试用期`、入职日期、试用期（月）、转正日期）。
2. **试用**：系统按 `入职日期 + 试用期（月）` 计算转正到期日；到期前向 HR 和直属上级发飞书卡片提醒；页面能看试用期名单和剩余天数。
3. **转正**：飞书转正审批通过后，现有花名册回写保留，同时联动本地员工档案（阶段=正式、转正日期）。
4. **离职**：飞书离职审批通过后，现有花名册 + 员工离职表回写保留，同时联动本地账号（阶段=已离职、离职日期、禁用账号、token 失效、记录交接人）。
5. **花名册打通**：本地「员工花名册」与飞书《员工在职花名册》通过 `roster_record_id` + `feishu_open_id` 建立对应关系，页面展示生命周期字段。

### 非目标

- 不在本系统自建审批流（入职不审批；转正/离职继续走飞书审批）。
- 不做调岗/调动联动、试用期延期申请、离职工作交接清单流程（只记录交接人）。
- 不写《待入职信息》《入职资料台账》（保持只读展示）。
- 不处理二次入职的账号自动恢复（见 5.4 边界）。

## 2. 方案总览

```
飞书《待入职信息》 ──办理入职──▶ 本地 Employee(lifecycle_stage=probation)
                                   │ 回写
                                   ▼
                         飞书《员工在职花名册》员工状态=试用期
                                   │
               试用到期前 N 天 ──飞书卡片──▶ HR + 直属上级
                                   │
         飞书转正审批通过 → hr_ledger_apply ──▶ 花名册=在职+转正日期
                                   └─▶ Employee.lifecycle_stage=regular, regularized_at
                                   │
         飞书离职审批通过 → hr_ledger_apply ──▶ 花名册=已离职 + 员工离职表新增
                                   └─▶ Employee=resigned, 禁账号, 记交接人
```

真相源分工：
- HR 口径以飞书《员工在职花名册》为准（HR 仍可直接在飞书维护）。
- 登录/账号口径以本地 `Employee` 为准。
- 两边通过 `Employee.feishu_open_id`（人员字段）和 `Employee.roster_record_id` 绑定。

## 3. 数据模型（迁移 `0065_employee_lifecycle.py`）

`employees` 表新增可空列：

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `lifecycle_stage` | String(16) nullable | `probation` / `regular` / `resigned`；存量 NULL 视为未纳管，展示按 `employment_status` 兜底 |
| `roster_record_id` | String(128) nullable，索引 | 对应飞书花名册行；办理入职写入，转正/离职回写时回填 |
| `onboarding_record_id` | String(128) nullable，索引 | 来源《待入职信息》record_id（手工办理无来源时为 `manual:<employee_id>`） |
| `probation_months` | Integer nullable | 试用期月数 |
| `probation_end_date` | Date nullable | 转正到期日 |
| `regularized_at` | Date nullable | 转正日期 |
| `resigned_at` | Date nullable | 最后工作日 |
| `handover_to_employee_id` | String(64) nullable | 交接接收人本地 id（能匹配到时） |
| `handover_to_name` | String(128) nullable | 交接接收人姓名快照（始终记录） |

新表 `probation_reminder_log`（提醒幂等 + 重试，参照考勤早预警日志）：

| 列 | 说明 |
| --- | --- |
| `id` | PK |
| `employee_id` | 试用期员工 |
| `probation_end_date` | 到期日（换到期日视为新提醒周期） |
| `milestone` | `15` / `7` / `1` / `overdue` / `0`（天数） |
| `recipient_employee_id` | 收件人（HR 或直属上级） |
| `recipient_kind` | `hr` / `manager` |
| `status` | `sent` / `failed` / `skipped_no_open_id` |
| `attempts` | 尝试次数，默认 0，≥3 不再重试 |
| `last_error` | 截断 500 字符 |
| `sent_at` | 成功时间 |
| `created_at` / `updated_at` | |

唯一约束：`(employee_id, probation_end_date, milestone, recipient_employee_id)`。

`HrLedgerApplyLog` 复用：入职办理写 `source_table_id=待入职信息表ID`、`record_id=<待入职 record_id 或 manual:...>`、`flow="onboarding"`；状态 `applied` / `failed`，`target_record_id=花名册 record_id`，`summary` 存账号与回写结果。

## 4. 日期规则

`add_months(hire_date, months)`：目标月无对应日时取该月最后一天（例：2026-01-31 + 3 个月 = 2026-04-30）。
`probation_end_date = add_months(hire_date, probation_months)`，即转正日期；花名册「转正日期」写同一日期。

## 5. 入职办理

### 5.1 API

`POST /v1/hr-ledger/lifecycle/onboarding`
权限：`require_employee_admin`（与现有 /system/users/register 一致）。

请求体：

```json
{
  "pendingRecordId": "recxxx | null",
  "realName": "张三",
  "mobile": "13800000000",
  "positionName": "FDE",
  "deptId": "dept_x",
  "directLeaderId": "emp_manager",
  "roleId": "employee",
  "hireDate": "2026-12-30",
  "probationMonths": 3
}
```

- 带 `pendingRecordId` 时，后端从本地 HrLedgerRecord（待入职信息表）读取该行，缺省字段用台账行补全（字段名候选见 5.2）；前端选中待入职行后预填表单，HR 可改。
- 不带 `pendingRecordId` 时为手工办理，后端用请求体字段。

响应（HTTP 200，部分失败也 200，前端按 `roster.status` 展示）：

```json
{
  "employeeId": "emp_x",
  "accountCreated": true,
  "username": "12345678",
  "employeeNo": "喜又-0001",
  "initialPassword": "Ab12cd34",
  "realName": "张三",
  "hireDate": "2026-12-30",
  "probationMonths": 3,
  "probationEndDate": "2027-03-30",
  "lifecycleStage": "probation",
  "roster": {
    "status": "updated | created | skipped | failed",
    "action": "update | create",
    "recordId": "recxxx",
    "updatedFields": ["员工状态", "入职日期", "试用期（月）", "转正日期"],
    "warnings": [],
    "error": null
  }
}
```

明确失败用 `BaseAppError`（409/400）：`pending_record_already_onboarded`、`employee_previously_exited`、`roster_match_ambiguous`。

### 5.2 待入职信息字段映射（候选名，上线前核对）

| 目标 | 候选字段名 |
| --- | --- |
| 姓名 | 姓名、候选人姓名、姓名（与身份证一致） |
| 手机号 | 手机号、手机号码、联系方式、联系电话 |
| 预计入职日期 | 预计入职日期、入职日期、最早入职日期 |
| 部门 | 部门、入职部门、所属部门、部门名称 |
| 岗位 | 岗位、入职岗位、职位 |
| 试用期（月） | 试用期（月）、试用期、试用期月数 |
| 飞书人员 | 人员、飞书账号、招聘负责人 等人员字段（取第一个 list[{id,name}] 的 `ou_` id） |

解析规则写在 `extract_pending_profile(fields)`，未识别到的字段为 None，不报错；上线前用真实表 `/v1/hr-ledger/tables` 返回的 columns 核对并微调候选表。

### 5.3 办理步骤（`services/employee_lifecycle.py::complete_onboarding`）

1. **幂等检查**：`HrLedgerApplyLog(pendingRecordId, flow=onboarding)` 若 `status=applied` → 409 `pending_record_already_onboarded`（附 employeeId）。若 `failed` → 进入"续做"（见步骤 4）。
2. **确定本地员工**：
   - 优先用待入职行/请求里的 `feishu_open_id` 匹配 `Employee.feishu_open_id`；否则手机号匹配；否则唯一姓名匹配（歧义则视为新建）。
   - 已有员工：
     - `employment_status == "exited"` → 409 `employee_previously_exited`（二次入职需人工在花名册页处理）。
     - 否则复用该账号，不新建：更新 `mobile/department_id/manager_id/position`（仅填空或值不同则改）、`employment_status="active"`、`account_status="enabled"`（organization_sync 置过 disabled 时恢复）；`accountCreated=false`，不返回初始密码。
   - 无员工：复用注册逻辑（从 `system_users.register_employee` 抽出共享函数 `create_local_employee(...)`，原接口行为不变），`accountCreated=true`，继续生成 8 位登录账号和初始口令。
   - 不论新旧，写入：`joined_at=hireDate`、`lifecycle_stage="probation"`、`probation_months`、`probation_end_date`、`onboarding_record_id`。
3. 中途失败（如账号已建但远程写花名册失败）：写 `HrLedgerApplyLog(status=failed, summary={employeeId, hireDate, probationMonths, roster...})`，返回 200 且 `roster.status=failed`；HR 再点"重试"用同一 `pendingRecordId` 再调一次即可续做（跳过建号，只重试花名册回写）。
4. **花名册回写**（`_apply_onboarding_roster`）：
   - 读《员工在职花名册》（`ROSTER_TABLE_ID`）。
   - 匹配：`open_id`（`_find_roster_record` 同款逻辑）→ 唯一姓名。歧义 → `roster_match_ambiguous`（本地账号已保留，返回 failed 提示人工处理）。
   - **已有行**：只写生命周期核心字段且只写有差异的：`员工状态→"试用期"`（原为 `已离职` 也覆盖，代表再入职）、`入职日期`、`试用期（月）`、`转正日期`（都用毫秒时间戳）。不碰岗位/部门/上级等 HR 维护字段。全部一致 → `skipped`（`already_in_sync`）。
   - **无行**：创建新行。核心字段：`人员`（有 open_id 写人员值 `[{id: open_id}]`，否则写姓名文本）、`员工状态=试用期`、`入职日期`、`试用期（月）`、`转正日期`。可选字段（有值才带）：`岗位`、`联系方式`、`直属上级`（人员值）、`所属部门`（文本）。若创建/更新因可选字段被拒（如单选选项不存在、字段不存在），自动降级为只写核心字段重试一次，被丢弃的字段写入 `roster.warnings`。
   - 成功后 `Employee.roster_record_id = recordId`。
5. **写日志**：`HrLedgerApplyLog` applied，`target_record_id=roster_record_id`，summary 记录 employeeId/accountCreated/updates/roster record。
6. 全程 `@observed_job` 不需要（请求内同步），用普通日志：`employee_lifecycle onboarding record_id=... employee_id=... roster_action=... status=... duration_ms=...`，不记姓名/手机号/open_id。

### 5.4 边界

- 待入职行已在飞书被手工改/删：仍以 local HrLedgerRecord 快照为准。
- 飞书未配置 `hr_ledger_app_token`：接口 400「未配置人事台账多维表格」，不创建账号（先校验配置再动库）。
- 同一手机号多个本地员工：优先 open_id 匹配，其次手机号；都不唯一 → 走"新建"并在 warnings 提示。
- 离职员工再入职：报错交由人工（先确认原账号与历史绩效归属，避免误合并）。

## 6. 试用期与转正提醒

### 6.1 查询

`GET /v1/hr-ledger/lifecycle/probations`（`VIEW_HR_LEDGER`）：返回试用期名单，每条：
`employeeId, name, departmentName, positionName, managerName, joinedAt, probationMonths, probationEndDate, daysRemaining`（可为负）, 最近一次提醒 `lastRemindedAt`, `lastMilestone`。
筛选：`lifecycle_stage=="probation"` 且 `employment_status=="active"` 且 `probation_end_date` 非空，未转正未离职。

### 6.2 提醒任务（`services/hr_probation_reminder.py`）

`run_probation_reminders(db, *, today=None, now=None, client=None, dry_run=False)`：

1. 候选：同 6.1。
2. `days_remaining = (probation_end_date - today).days`。
   - `days_remaining in remind_days`（配置 `hr_lifecycle_probation_remind_days`，默认 `15,7,1`）→ `milestone = str(days_remaining)`。
   - `days_remaining <= 0` → `milestone = "overdue"`（只发一次，后续不再催）。
   - 其他天数不提醒。
3. 收件人：`hr_ledger_recipients(db)` = 在职且账号启用且 `build_access_context(db, emp).has_permission(PermissionAction.VIEW_HR_LEDGER)` 的本地员工（新增函数，放在 `hr_probation_reminder.py`，参照 `attendance_hr_daily_notice.hr_recipients`）；加上 `manager_id` 对应员工（要求在职、启用）。按 `employee.id` 去重（直属上级本身是 HR 时只记一条 `recipient_kind=manager`? 规则：先 HR 后上级，同一人取 `hr`）。收件人无 `feishu_open_id` → 记 `skipped_no_open_id` 日志，不报错。
4. 幂等：查 `probation_reminder_log`，同一 `(employee_id, probation_end_date, milestone, recipient_employee_id)` 已 `sent`/`skipped_no_open_id` 或 `attempts>=3` → 跳过。`failed` 且未到上限 → 加一次尝试重发（更新同一行）。
5. 发飞书卡片（`FeishuClient.send_card_message(open_id, card)`）：标题「试用期转正提醒 · 剩余 N 天」/「试用期已到期提醒」；正文：姓名、部门、岗位、入职日期、试用期（月）、转正到期日、剩余天数（负数为已超期天数）、直属上级；底部按钮「查看转正申请」链接到 `{web_base_url}/system/employee-transfers`（`weekly_report_web_base_url` 为基址，未配置则无按钮）。卡片构建函数 `build_probation_reminder_card`。
6. 成功记 `sent` + `sent_at`；失败记 `failed` + `attempts+1` + `last_error`（截断 500）。
7. 返回 summary：`{status, date, candidates, reminders: [{employeeId, milestone, recipients: [{kind, status}]}], durationMs}`。
8. 手动接口：`POST /v1/hr-ledger/lifecycle/reminders/run?dryRun=`（`VIEW_HR_LEDGER`）直接调用；不受开关限制。

### 6.3 调度

新增 `services/hr_lifecycle_reminder_scheduler.py`，参照 `attendance_hr_daily_notice_scheduler`：后台线程每 60s tick，每日 `hr_lifecycle_reminder_hour:hr_lifecycle_reminder_minute`（默认 09:10）触发一次 `@observed_job("hr-lifecycle-probation-reminder")`；进程在时间点之后启动则当日补跑（按 `last_run_date` 去重）；`hr_lifecycle_reminder_enabled`（默认 False）为总开关。在 `backend/app/main.py` 随其他调度器 start/stop（仿 773-777、909-912）。

## 7. 转正联动（改 `hr_ledger_apply.py`）

流程 `probation` 处理每条 `申请状态=已通过` 记录时：

1. 现有花名册回写逻辑不变（`_plan_probation` / `_find_roster_record`）。
2. 新增 `_sync_local_regularized(db, open_ids, applicant_name, target_date)`（放在 `employee_lifecycle.py`，返回 `{status: applied|skipped|not_found, employeeId, reason}`）：
   - 匹配本地员工：`feishu_open_id` 在 open_ids 中；否则唯一姓名匹配。匹配不到 → `not_found`（不报错，记入 summary）。
   - 更新：`lifecycle_stage="regular"`、`regularized_at = target_date`（转正日期，取 `完成时间` 兜底，与花名册写入值一致），`joined_at` 为空时不动；若 `probation_end_date` 为空则补为 target_date。
   - 已一致 → `skipped`。
3. **执行顺序与重试**：
   - 本地联动在 `outcome == "skipped"(already_in_sync)` 分支同样执行（用于"花名册之前已写好、本地还没联动"的补同步）。
   - 花名册回写失败 → 保持现状记 failed（下轮重试）。
   - 花名册成功（或 skipped）后做本地联动；本地联动抛异常 → 记 `HrLedgerApplyLog(status=failed, summary 带 localSync 错误)`，下轮重试（下轮花名册 already_in_sync，仍会走到本地联动）。
   - summary 每条 change / log 增加 `localSync` 字段；dry_run 只计划不落库。
4. token 失效不需要（转正不涉及禁用）。

## 8. 离职联动（改 `hr_ledger_apply.py`）

流程 `resignation` 处理每条 `申请状态=已通过` 记录时：

1. 现有花名册 `已离职` + 员工离职表补行逻辑不变。
2. 新增 `_sync_local_resigned(db, open_ids, applicant_name, leave_date, handover_people)`：
   - 匹配本地员工（同 7.2）。
   - 更新：`lifecycle_stage="resigned"`、`resigned_at = leave_date`（最后工作日）、`employment_status="exited"`、`account_status="disabled"`、`token_version += 1`（仅当原 `account_status != "disabled"` 或 `lifecycle_stage != "resigned"` 时自增一次，保证幂等）；停用其 `FeishuIdentity` 绑定（`active=False`、`unbound_at=now`，绑定关系保留以便复职恢复）：把 `OrganizationSyncService._sync_identity_activation` 的查询/更新逻辑抽成模块级函数 `sync_identity_activation(db, employee_id, employment_status)`（复用 `offboarding_policy.should_disable_identity`），`organization_sync` 与新代码共用。
   - 交接人：离职申请「工作交接接收人」contact 字段的 open_ids/姓名 → 匹配本地员工（open_id 优先，其次唯一姓名）写 `handover_to_employee_id`；`handover_to_name` 始终写解析出的姓名（匹配不到用审批表单里的姓名文本；表单无该字段则 None）。
3. 执行顺序/重试：同第 7 节——`already_in_sync` 分支也执行本地联动；本地失败记 failed 下轮重试；log summary 增加 `localSync`。
4. 离职员工后续 `organization_sync` 行为保持不变（exited 保持 disabled）。
5. 已离职员工在花名册页显示交接人与离职日期。

## 9. 接口与前端

### 9.1 本地员工接口扩展

`system_views.list_user_items` / `build_user_item` 增加返回字段：`lifecycleStage`、`lifecycleStageLabel`（试用期/正式/已离职，NULL 按 employment_status 兜底：exited→已离职，其余→正式）、`joinedAt`、`probationMonths`、`probationEndDate`、`regularizedAt`、`resignedAt`、`handoverToName`、`rosterRecordId`。支持 `/system/users?lifecycleStage=probation` 过滤（可选）。

### 9.2 `EmployeeRegister.vue`（入职办理）

- 表单新增：`入职日期`（日期选择，必填，默认今天/待入职预计入职日期）、`试用期（月）`（数字 1–12，默认 3，待入职行有值则预填），实时显示"预计转正日期"（前端按月末对齐规则计算）。
- `HrLedgerTableView` 增加可选行操作插槽（如 `rowActions` prop/slot，仅 `tblMyl24BprzaeL7` 传入）：待入职信息行尾显示「办理入职」按钮 → 预填表单 + 顶部提示"正在为「张三」办理入职" + 设置 `pendingRecordId`。
- 提交：有待入职来源调 `POST /v1/hr-ledger/lifecycle/onboarding`（带 pendingRecordId），无来源手工办理也调同一接口（不传 pendingRecordId）。成功后展示：账号/初始口令（仅新建时）/工号、试用期到期日、花名册回写状态；若 `roster.status=="failed"` 显示错误与「重试回写」按钮（再次提交同一请求）。
- 下方保留原有 `待入职信息`、`入职资料台账` 两个只读台账表。

### 9.3 `EmployeeTransfers.vue`（转正）

- 顶部新增「试用期名单」区块：调 `GET /v1/hr-ledger/lifecycle/probations`，列：员工/部门/岗位/直属上级/入职日期/试用期(月)/转正到期日/剩余天数（<0 红色"已超期 N 天"，≤7 橙色）/最近提醒。
- 「立即检查提醒」按钮调 `POST .../reminders/run`，展示返回 summary；失败重试由调度兜底。
- 下方保留 `转正申请-自动数据` 台账（`HrLedgerTableView`）。

### 9.4 `EmployeeManagement.vue`（员工花名册）

- 列增加：`阶段`（标签：试用期/正式/已离职）、`入职日期`、`关键日期`（试用期→到期日+剩余天数；正式→转正日期；已离职→离职日期+交接人）。
- 顶部阶段筛选（全部/试用期/正式/已离职），可复用前端过滤或接口参数。

### 9.5 `EmployeeOffboarding.vue`（离职）

保持现有两张台账只读展示；不改。

## 10. 配置项（`core/config.py`）

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `hr_lifecycle_reminder_enabled` | False | 转正提醒调度总开关 |
| `hr_lifecycle_reminder_hour` | 9 | 每日触发小时 |
| `hr_lifecycle_reminder_minute` | 10 | 每日触发分钟 |
| `hr_lifecycle_probation_remind_days` | "15,7,1" | 到期前提醒天数（逗号分隔） |
| `hr_lifecycle_reminder_max_attempts` | 3 | 单条提醒最大尝试次数 |
| `hr_lifecycle_probation_default_months` | 3 | 入职默认试用期月数 |

复用：`hr_ledger_app_token`、`hr_ledger_apply_enabled`、`weekly_report_web_base_url`（卡片链接基址）。

## 11. 可观测性与错误处理

- 所有新后台任务入口 `@observed_job`；请求内服务记录 `duration_ms`、业务 id（`employee_id` / `record_id` / `table_id`）、状态、错误原因（`safe_exception_text`）。
- 禁止记录姓名、手机号、open_id、初始口令、卡片正文（遵循 `CLAUDE.md` 第 4 条）。
- 业务错误抛 `BaseAppError` 子类（409/400），未预期异常走全局处理器。
- 外部调用（飞书多维表格读写、卡片发送）失败都被捕获为 failed 状态 + `last_error`，可重试。

## 12. 测试计划（先写失败测试）

后端（新测试文件 `backend/app/tests/test_employee_lifecycle.py`、`test_hr_probation_reminder.py`，并扩展 `test_hr_ledger_apply.py`）：
- `add_months` 月末对齐；`extract_pending_profile` 候选字段解析。
- onboarding：新建账号 + 花名册新建行；已有本地员工复用；花名册已有行更新；already_in_sync；待入职重复办理 409；离职员工 409；飞书写失败 → 200+failed → 重试续做成功；可选字段被拒自动降级并出 warning；权限（非 HR 403）。
- apply 转正：本地阶段/转正日期联动；花名册已同步但本地未联动时仍补联动；本地失败记 failed 下轮重试。
- apply 离职：本地禁用、token_version 只增一次、身份绑定停用、交接人匹配、幂等；already_in_sync 补联动。
- 提醒：15/7/1 里程碑命中、非里程碑不提醒、overdue 只一次、收件人去重（HR=上级）、无 open_id 记 skipped、失败重试到 3 次封顶、卡片发送只调用一次（幂等）、手动接口权限。
- `list_user_items` 生命周期字段。
- 日志不含敏感值（手机号/open_id/密码）。

前端：
- 更新 `frontend/tests/employee-lifecycle-pages.test.ts`：三页仍保留台账组件与 tableId；新增断言 入职办理 调用 `/v1/hr-ledger/lifecycle/onboarding`、转正页存在试用期名单/提醒、花名册页阶段列。
- `npm run build`、后端 `python -m pytest -q`、`ruff check`。

## 13. 上线前核对清单（真实飞书环境）

1. 用真实 `HR_LEDGER_APP_TOKEN` 调 `/v1/hr-ledger/tables` 核对《待入职信息》`tblMyl24BprzaeL7` 字段名与类型，微调候选字段表。
2. 核对《员工在职花名册》`转正日期` 是否可写（`OFFBOARD_COPY_FIELDS` 注释称其为"公式或查找列，不可写"，但现有 `_plan_probation` 在写，需实测确认）。
3. 确认花名册 `属于部门/岗位/直属上级/联系方式` 字段类型，决定建行时可选字段降级行为是否触发。
4. 飞书应用需有花名册表记录创建/编辑权限、给 HR 与直属上级发卡片的消息权限。
5. 确认 HR 收件人范围（拥有 `VIEW_HR_LEDGER` 权限的账号）符合预期。
6. 先 `dryRun` 跑一次 `apply` 与手动提醒，确认无误再开 `hr_lifecycle_reminder_enabled`。

上述 1–5 项已做成只读核对脚本（不写飞书、不改库、不发消息），上线前在 `喜又人力` 目录执行：

```bash
python backend/scripts/preflight_hr_lifecycle.py                 # 配置 + 数据库 + 飞书表结构
python backend/scripts/preflight_hr_lifecycle.py --dry-run-apply # 额外做一次回写预演（dryRun）
python backend/scripts/preflight_hr_lifecycle.py --skip-feishu   # 未配 token 时只查配置/数据库
```

脚本会检查：`HR_LEDGER_APP_TOKEN` / 飞书凭证 / 回写与提醒开关；`alembic_version` 是否为 `0065_employee_lifecycle` 及 `employee`/`probation_reminder_log` 列是否齐全；花名册核心字段（人员/员工状态/入职日期/试用期（月）/转正日期）是否存在且可写、员工状态选项是否含 试用期/在职/已离职；待入职信息字段能否映射到姓名/岗位/部门/入职日期/试用期/手机号；转正/离职申请表关键列；员工离职表是否覆盖花名册可复制字段。有任一 FAIL 时退出码为 1。

## 14. 决策记录

- **复用已有本地 Employee 而非一律新建 LOCAL_ 账号**：飞书通讯录同步已经会为本组织成员建 Employee 行；若入职再建新号会出现一人两号。故先按 open_id/手机号/唯一姓名匹配，匹配不到才新建本地账号。
- **入职不建审批**：用户确认继续用飞书审批体系；入职是 HR 操作，不需要审批。
- **只写花名册核心字段**：避免覆盖 HR 在花名册维护的岗位/部门等字段；新建行时才带可选字段并允许降级。
- **提醒里程碑可配置**：默认 15/7/1 + 到期后 overdue 一次，避免每天骚扰。
- **离职不直接删除/清理绩效数据**：只禁用账号与身份绑定，保留历史。

## 15. 考勤与员工花名册同步（2026-12-30 补充）

问题：考勤看板、异常提醒、周期提醒、月度核对催办与飞书考勤同步都以本地 `Employee` 为数据源；HR 在飞书《员工在职花名册》里维护的离职 / 入职 / 调动从未回流本地，导致离职员工继续出现在名单与推送里、调动后仍按旧部门/旧直属上级归集、新入职未及时纳入。

方案：

1. **花名册 → 本地员工对账**：`services/hr_roster_sync.py` 的 `reconcile_local_employees` 读取《员工在职花名册》`tbltFhKQCJMTnjQi` 与《员工离职》`tblnS3ZcbgvysBqi`，按 open_id → `roster_record_id` → 手机号 → 唯一姓名匹配本地 `Employee`（不自动建档，未匹配/同名歧义只进 `unmatched`）。
   - `已离职`：`lifecycle_stage=resigned`、`employment_status=exited`、`account_status=disabled`（仅启用态递增 `token_version`，幂等）、`resigned_at`（离职表「最后工作日/离职日期」）、交接人（优先匹配本地员工）。
   - `试用期` / `在职`：`employment_status=active`、`lifecycle_stage`、`joined_at`、`probation_months`、`probation_end_date`、`regularized_at`；从 `exited` 恢复时账号保持 `disabled` 并给出 `rehire_account_disabled` 警告（需人工确认）。
   - 调动：按名称精确匹配 `Department` 写 `department_id` 并同步 `EmployeeDepartment`（唯一主部门）；岗位、直属上级（`manager_id`）一并同步；找不到部门/上级只给警告不阻断。
   - 单行 savepoint 隔离；`dryRun` 不落库（pysqlite 下 SAVEPOINT 释放会隐式提交，故 dryRun 路径不走 savepoint、末尾整体 rollback）。
2. **触发方式**：`hr_ledger_sync.sync_from_settings` 每次同步后自动跑对账（结果在 `summary.rosterSync`）；员工花名册页「同步花名册」按钮 → `POST /v1/hr-ledger/lifecycle/roster-sync?dryRun=`（`require_employee_admin`）；预览可先用 `?dryRun=true`。
3. **考勤与推送侧修复**：
   - `attendance_manage` 看板只纳入 `joined_at <= 当日` 的在职员工（避免提前出现在应出勤/缺勤名单）。
   - `attendance_reconcile` 月度核对催办跳过 `employment_status != active` 或 `account_status == disabled` 的员工。
   - `attendance_sync` / `feishu_workday_sync` 区分「飞书 user_id」与「本地 employee_id」：入职办理建的 `LOCAL_` 员工通过 `feishu_user_id` / `feishu_open_id` 映射到飞书 user_id 拉取考勤，落库 `AttendanceRecord.employee_id` 仍为本地 id。
   - `organization_sync` 通讯录同步回写时额外按 `feishu_open_id` 认领已有本地员工，避免 `LOCAL_` 员工被重复建档。
   - 管理员在本地员工管理改部门时同步 `EmployeeDepartment`。
4. **上线前注意**：花名册的「所属部门」需与系统 `Department.name` 完全一致，否则部门不会更新（对账结果 warning 会列出 `department_not_found:<名称>`）；首次上线建议先 `dryRun` 看差异，再正式同步一遍。提醒：对账依赖 `HR_LEDGER_APP_TOKEN`。
5. **测试**：`backend/app/tests/test_hr_roster_sync.py`（9 个用例）覆盖离职/试用/调动/再入职/文本日期/未匹配/幂等/dryRun/催办跳过离职/考勤 LOCAL_ id 映射/路由权限。

## 16. 真实飞书表结构核对（2026-12-30，用已配置的飞书凭证只读查询）

台账多维表格：「人力资源管理数据源」，`app_token = UvurbkBAbaOjOssB6uPciaXen6c`（`HR_LEDGER_APP_TOKEN` 应配这个）。

- **待入职信息**（`tblMyl24BprzaeL7`，10 条）：只有 5 列 `编号`(自动编号)、`待入职姓名-自动`(文本)、`待入职岗位-自动`(文本)、`待入职时间-自动`(日期)、`状态确认-手动`(单选：已到岗 / 放弃入职 / 待入职)。没有部门、手机号、试用期月数 —— 这些由 HR 在入职办理表单里选/填（试用期默认 3 个月）。`extract_pending_profile` 与前端 `pickPending` 已优先读这三个 `*-自动` 列名；`状态确认-手动=放弃入职` 的记录拒绝办理（409 `pending_record_abandoned`）；办理成功后会把该行标为 `已到岗`。
- **员工在职花名册**（`tbltFhKQCJMTnjQi`，104 条）：`员工状态` 选项为 试用期 / 正式 / 已离职 / 在职，实际使用「在职」(98) 和「试用期」(5)；`转正日期` 是可写日期列（类型 5）；`在职工龄/年龄/是否到期` 为公式列（类型 20）；没有「直属上级」列（直属上级只在《员工离职》表里）。新入职建花名册行时因此不再写「直属上级」，可选字段只写 岗位 / 联系方式 / 所属部门。
- **员工离职**（`tblnS3ZcbgvysBqi`，2 条）：`人员` 是文本列（非人员字段），`转正日期/在职工龄/年龄/是否到期/序号` 为公式/自动编号列不可写 —— 与 `OFFBOARD_COPY_FIELDS` 排除这些列的规则一致。
- 入职办理流程（飞书入职场景）：飞书入职登记 → 自动写入《待入职信息》行（状态「待入职」）→ HR 在系统「入职办理」点该行「办理入职」，预填姓名/岗位/入职时间 → 系统建本地账号 + 在花名册写入/更新 员工状态=试用期、入职日期、试用期（月）、转正日期 → 待入职行标「已到岗」。若员工已先由 HR/飞书自动化写进花名册（当前 5 名试用期员工即如此），系统只做 diff 更新并关联 `roster_record_id`；花名册对账（§15）也会把花名册里的试用期/在职/已离职同步回本地员工。
