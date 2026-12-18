# 多部门差异化考勤规则 — 设计文档

- 日期：2026-12-18（评审修订版）
- 状态：待用户确认后落实施计划
- 范围：`backend/`、`frontend/`、迁移 `0058`
- 红线不变：考勤只作绩效参考，**任何判定结果都不写入 MetricValue 算分集**；`evidence_service` 的 `reference_only` 约束保持原样。

## 1. 背景与目标

现有考勤判定分散在 6 个消费方，口径各写一份，且直接沿用飞书原始 `anomaly_types`：

| 消费方 | 文件 | 当前口径 |
| --- | --- | --- |
| 考勤管理看板（明细/统计卡片/异常名单/下钻） | `backend/app/services/attendance_management.py` | 按飞书班次时间直接比较上下班打卡；无排班部门不特殊处理 |
| 周期提醒（周/月/核对卡片） | `backend/app/services/attendance_period_notice.py` | 读原始 `anomaly_types`；`settings.attendance_no_shift_departments` 部门只看打卡有无 |
| 次日异常提醒 | `backend/app/services/attendance_anomaly_notice.py` | 读原始 `anomaly_types`，排除 no_shift 部门 |
| 月度核对提醒 | `backend/app/services/attendance_reconcile.py` | 复用周期提醒的 `build_employee_period` |
| 考勤统计 / 调整分参考 | `backend/app/services/attendance_stats.py` | 读原始 `anomaly_types` |
| 绩效参考证据（扣分参考来源） | `attendance_sync.generate_evidence` 写 `evidence_service`；读取方：`routes/v1/attendance.py` 的 `/anomalies`、`routes/v1/assessment_records.py` 评估记录详情（前端评分页实际调用）、`review_service.build_draft_payload`（送智能体）、`agent_tool_service.load_evidence`（agent 工具）；旧路由 `main.py:1006` 一并跟随 | 同步时按原始 `anomaly_types` 聚合写库，读取直接读 Evidence 表 |

目标：新增一套**可配置的部门考勤规则**，由一个纯函数判定引擎「现算」（读取时按最新规则判定，改动规则立即生效，不重同步、不回写飞书原始字段），上述所有消费方对已配置规则的部门统一听取引擎结果；明细状态、顶部统计卡片、异常名单、周期/异常提醒、统计、评分页与智能体证据口径一致。

非目标：
- 不改飞书同步写入的原始字段（`anomaly_types`、打卡时间、`raw_json` 保持飞书原样）。
- 不改 `attendance_rules.py` 的缺勤扣分策略（同名不同物，与本需求无关）。
- 不为未配置规则的部门（当前仅仓储部等）新造规则，保持现有行为。
- 不新增/修改 `evidence` 表结构。

## 2. 规则终稿（用户确认，2026-12-18）

部门匹配：配置里绑定一个部门，生效范围为**该部门及其全部下级部门**（按 `Department.parent_id` 递归）。规则存库，可在页面修改。绑定部门之间**不允许互为祖先/后代**。

真实部门树核对（本地库，2026-12-18）：运营中心下直接是 商务部、直播部、短视频、运营部；**运营部**下才是 抖店小组、拼多多&淘宝小组、跨境部（用户说的 TK）。运营中心本身无直属员工，杨飞（运营中心 leader）在总经办。因此运营组绑定 **运营部**，不绑定运营中心。仓储部不绑定。

| 规则 | 绑定部门（含全部下级） | 上下班基准 | 容忍/缓冲 | 主管 |
| --- | --- | --- | --- | --- |
| 弹性班 `flex_time` | 财务部、人事行政部、商务部、运营部（含抖店小组、拼多多&淘宝小组、跨境部） | 10:00–19:00，在岗满 9 小时 | 10:30（含）前到岗不算迟到；10:30 后迟到分钟从 10:30 起算；下班时间 = max(19:00, 上班打卡分钟 + 540 分钟)。普通员工**无月度缓冲**（待确认项 §11.1） | 商务部主管**免打卡**；其余弹性部门主管按 10:00–19:00 严格打卡（无 10:30 宽限、无 9 小时顺延），**迟到享月度缓冲（≤5 次且 <30 分钟）**，早退严格 |
| 固定班 `fixed_time` | 买手部 | 11:00–20:00 | 月度迟到缓冲 | 买手部主管**免打卡**；其余主管同口径（含缓冲） |
| 固定班 `fixed_time` | 短视频（含下级） | 10:30–19:30 | 月度迟到缓冲 | 同口径（含缓冲） |
| 排班缓冲 `monthly_buffer` | 客服部（含客服小组、售后小组）、版房（含纸样组、车板组） | 飞书排班班次时间（`check_in_shift_time` / `check_out_shift_time`） | 月度迟到缓冲（仅迟到） | 同口径（按飞书班次严格打卡 + 月度缓冲） |
| 只看工时 `hours_only` | 直播部 | 不判迟到/早退 | 无 | 只看打卡有无与工时（结果字段判定，见 3.2） |
| 未配置 | 仓储部及其他未绑定部门 | 保持现状（legacy 路径） | — | — |

**月度迟到缓冲**（只在规则配置显式带 `late_buffer` 时生效，不再默认给所有规则注入）：
- 按**自然月**（以 `work_date` 的 `period_of(work_date)` 为准，不用打卡时间所在月）统计该员工当月所有「原始判定为迟到」的工作日。
- 依次累加：若某天累加后 `迟到次数 > max_count`（默认 5）或 `迟到累计分钟 >= max_minutes`（默认 30），则该天为**触发日**，从触发日（含）起所有迟到都计为迟到；触发日之前的迟到不记迟到（状态显示「正常」，附注「迟到 X 分钟，缓冲期内不计」）。
- 缓冲仅作用于迟到；早退、缺卡、旷工始终严格。
- 每次读取按该自然月全部已同步记录重算，不做持久化；查看月中某天时也按整月已同步数据计算。
- 触发条件任一满足即触发；触发后当月不再恢复，仅在重算时按当前记录重新得出。
- 跨月周报/月报按各自自然月分别计算缓冲。

**免打卡主管**（`leader_exempt=True` 的部门绑定，种子为买手部、商务部）：
- 不判迟到、早退、缺卡、旷工；状态显示「免打卡」。
- 排班口径：`EmployeeShiftDay` 休息日（`is_workday=False` 或 `shift_id == "0"`）→ 休息；排班工作日 → 免打卡，**计入应出勤与实际出勤**；当天无 `EmployeeShiftDay` 记录 → 未排班（不计应出勤，与现有看板一致）。
- 不进异常名单、不发异常提醒。

**主管识别**（修正）：`is_leader(employee)` = 员工 id 命中「从其所属部门沿 `parent_id` 向上到规则绑定根部门（含）」路径上任一部门的 `leader_id`。不能只看直属部门——真实数据存在跨部门/上级负责人（李权在拼多多&淘宝小组同时是跨境部 leader；葛鸿飞同时是客服部/客服小组/售后小组 leader；版房 leader 童齐齐为 inactive 员工）。员工在绑定根部门之外（如上上级）不做判定，避免把运营中心/总经办人员卷入。

## 3. 判定语义

引擎为纯函数模块 `backend/app/services/attendance_judgment.py`，不访问数据库、不写日志、不依赖 FastAPI。

### 3.1 输入

按「员工 × 自然月」准备：
- `rule`: `EffectiveRule`（见 3.4）
- `records_by_date`: 该员工该月 `AttendanceRecord` 按 `work_date` 分组（多段班次保留多条）
- `shift_days_by_date`: `EmployeeShiftDay` 按 `work_date`
- `leave_dates`: 已审批请假日期集合，由统一加载器 `load_leave_dates(db, employee_ids, start, end)` 提供（复用看板现有 `WorkdayRule` 描述含「年假/事假」的当天规则口径，周期提醒原先没有请假逻辑，本次统一接入）
- `target_date`、`today`、`is_today`

### 3.2 每日原始判定（未套缓冲）

**时间粒度**：所有时间字段是 epoch 秒。统一换算为 `epoch 分钟 = ts // 60`（不依赖时区，天然支持跨午夜班次），班次基准时间同样取 `shift_ts // 60`；展示格式沿用 `format_shift_time`（UTC+8）。边界：10:30:59 → 分钟 630，与 cutoff 630 相等不算迟到；10:31:00 → 631，迟到 1 分钟。弹性班 `required_out_min = max(shift_end_min, check_in_min + required_minutes)`（check_in_min 为截断后的分钟）；19:29:59 → 1169 < 1170 早退 1 分钟。

**加班班段**：`task_shift_type == 1`（加班）的记录行只计入工时展示，不参与迟到/早退/缺卡/旷工判定。生效判定只使用非加班记录行。

**多段班次聚合**（以非加班记录行为准）：
- 上班端：取当日最早 `check_in_time`，基准为当日**首段**（按 `shift_seq` 最早的排班段）的 `check_in_shift_time`（固定/弹性规则用规则时间）。
- 下班端：取当日最晚 `check_out_time`，基准为当日**末段**的 `check_out_shift_time`（固定/弹性规则用规则时间）。
- 中间段不单独判迟到/早退；但若任一班段缺任一打卡端 → 追加 `missing_punch`（缺卡）。
- 单段班次即首段=末段，行为与单段一致。

**结果字段语义**（修正）：
- 双端 `NoNeedCheck` 且无请假 → 「免打卡」（不计考勤，不计应出勤/实际出勤，无异常，不计入请假）。适用于所有规则；客服部/版房等 `monthly_buffer` 部门当天报 `NoNeedCheck` 也按免打卡，不判异常。
- 单端 `NoNeedCheck`：该端视为「免打卡、不要求」，另一端按规则正常判定（如 `Normal` + `NoNeedCheck` 只判上班迟到；`Lack` + `NoNeedCheck` 判缺上班卡；`NoNeedCheck` + `Lack` 判缺下班卡）。
- 已审批请假（`leave_dates` 命中）优先于以上，状态「请假」，不计应出勤，无异常。
- `hours_only`（直播部）以**飞书结果字段**为主，不看时间戳是否为空：某端结果属于已打卡结果（`Normal`/`Late`/`SeriousLate`/`Early`）即视为该端已打卡（即使 `check_in_time/check_out_time` 为 `None`，如邓时林 `Normal/Normal` 且时间为空 → 正常，工时按 0 展示）；结果 `NoNeedCheck` → 该端免打卡；结果为 `Lack` 或空 → 该端缺失。两端齐全 → 正常；缺一端 → `missing_punch`；两端都缺且非当天 → 旷工；当天缺任一端 → 待打卡。不产出迟到/早退。

按以下优先级判定：

1. **未排班**：`shift_day is None` 且非免打卡 → 未排班（不计应出勤，异常为空）。
2. **休息**：`shift_day` 存在且 `is_workday=False` 或 `shift_id == "0"` → 休息。
3. **请假**：`leave_dates` 命中 → 请假。
4. **免打卡**：双端 `NoNeedCheck` → 免打卡；免打卡主管按 §2 处理。
5. **待打卡**：`work_date == today` 且任一打卡端缺失 → 待打卡（不判迟到/早退/缺卡）；`work_date > today` → 未到日期，不计。
6. 之后按规则计算有效异常类型集合（有序：`late`、`early_leave`、`missing_punch`）：
   - **上班端**：缺失 → `missing_punch`；否则 `check_in_min > cutoff_min` → `late`，迟到分钟 = `check_in_min - cutoff_min`。
   - **下班端**：缺失 → `missing_punch`；否则 `check_out_min < required_out_min` → `early_leave`，早退分钟 = `required_out_min - check_out_min`。
   - 两端都缺失且非当天 → 状态「旷工」，异常类型为空。
   - 段级缺卡（多段中间段缺一端）追加 `missing_punch`，不改变迟到/早退分钟。
   - 无任何异常 → 正常。
7. 状态取优先级：迟到 > 早退 > 旷工 > 缺卡 > 正常；异常类型集合可同时含多项（用于明细标签与统计计数）。

各规则的时间参数：

| 规则 | `cutoff_min` | `required_out_min` | 早退判断 |
| --- | --- | --- | --- |
| `flex_time`（非主管） | 首段 `check_in_shift_time` 与 `late_grace_until`（10:30）取**较晚者**（通常 10:30） | `max(末段 check_out_shift_time（通常 19:00）, check_in_min + required_minutes 540)` | 有；从 `required_out_min` 起算 |
| `flex_time`（主管） | `start`（10:00） | `end`（19:00） | 有 |
| `fixed_time` | `start` | `end` | 有 |
| `monthly_buffer` | 首段 `check_in_shift_time` 分钟 | 末段 `check_out_shift_time` 分钟 | 有 |
| `hours_only` | 无（不判迟到早退） | 无 | 无 |

无班次时间时的回退：`monthly_buffer` 当天无班次时间但飞书原始结果有 `late`/`early_leave` 时，回退按原始异常类型判迟到/早退，分钟数取 0（仍计 1 次参与缓冲）；其他规则班次时间缺失同样回退到原始 `anomaly_types` 的 `late`/`early_leave`（`fixed_time` 有固定时间不依赖班次时间）。`shift_in is None` 或班次时间为 0（如直播部整日班次）不视为有效班次时间。

### 3.3 月度迟到缓冲

对规则显式带 `late_buffer` 的员工（含主管覆盖），在整月原始判定完成后按日期顺序遍历：
```
count = 0; minutes = 0; triggered = False
for day in month_days_sorted:
    if "late" not in day.raw_anomalies: continue
    count += 1; minutes += day.late_minutes
    if triggered: day.keep_late()
    elif count > max_count or minutes >= max_minutes:
        triggered = True; day.keep_late()
    else:
        day.waive_late()   # 移除 late；若因此无异常则状态回到正常；保留 late_waived_minutes 与缓冲说明
```

### 3.4 规则解析（员工 → 生效规则）

`resolve_employee_rule(employee, department, department_by_id, book) -> EffectiveRule`：
1. 沿 `employee.department_id`（及上级链）查找命中的部门绑定；服务层校验绑定部门之间不允许祖先/后代重叠（种子同样遵守），同一员工取最近祖先绑定。
2. 未命中 → `rule_type="legacy"`（调用方走原有逻辑）。
3. 命中后：
   - `is_leader` 按 §2「主管识别」路径判定。
   - 若 `is_leader and binding.leader_exempt` → `rule_type="exempt"`（免打卡）。
   - 若 `is_leader and rule_type == "flex_time"` → 替换为 `fixed_time {start=base start, end=base end}`，缓冲取 `config.leader_late_buffer`（种子 5 次/30 分钟）。
   - 普通员工只使用规则自身的 `config.late_buffer`；配置缺失即无月度缓冲（**不再默认注入**）。
   - `exempt` 规则不再叠加缓冲。

输出 `DayJudgment`：`status`（未排班/休息/请假/免打卡/待打卡/正常/迟到/早退/缺卡/旷工）、`anomaly_types`（生效后有序元组）、`late_minutes`、`early_minutes`、`late_waived_minutes: int`、`buffer_note: str`（如「迟到 8 分钟，缓冲期内不计」）、`work_hours`。

判定输入由一次 `load_rule_book(db)` 批量加载后传给所有消费方，避免逐员工查库（N+1）。

### 3.5 legacy（未配置部门）

`rule_type=="legacy"` 时引擎不产出判定，调用方保持现有代码路径（看板 `schedule_state` + `classify_attendance_status`；周期提醒 `no_shift` 分支与原始 `anomaly_types`；统计与证据读原始 `anomaly_types`）。

## 4. 数据模型与迁移 0058

新增迁移 `backend/migrations/versions/0058_attendance_department_rules.py`，`down_revision = "0057_attendance_period_notice"`，只新增、不改旧表。`config` 列用 `sa.JSON()`（SQLite/PostgreSQL 均兼容）。`Department.name` 无唯一约束，种子按「名称 + 父路径」唯一匹配，多个候选或缺失则跳过该绑定并记 warning。

### 4.1 `attendance_department_rule`
| 列 | 类型 | 说明 |
| --- | --- | --- |
| `id` | Integer PK autoincrement | |
| `rule_key` | String(64) unique not null | 稳定标识，如 `flex_office_ops` |
| `rule_name` | String(128) not null | 展示名 |
| `rule_type` | String(32) not null | `flex_time` / `fixed_time` / `monthly_buffer` / `hours_only` |
| `config` | JSON not null | 见 4.3 |
| `enabled` | Boolean not null default true | |
| `sort_order` | Integer not null default 0 | 展示排序 |
| `updated_by` | String(64) nullable | 最近修改人 employee id |
| `created_at` / `updated_at` | DateTime not null | |

### 4.2 `attendance_rule_department`
| 列 | 类型 | 说明 |
| --- | --- | --- |
| `id` | Integer PK autoincrement | |
| `rule_id` | Integer FK `attendance_department_rule.id` ondelete CASCADE not null | |
| `department_id` | String(64) not null unique | 绑定根部门（`Department.id`），生效含全部下级 |
| `leader_exempt` | Boolean not null default false | 该部门主管是否免打卡 |
| `created_at` | DateTime not null | |

索引：`ix_attendance_rule_department_rule_id(rule_id)`；`department_id` 唯一约束。`downgrade()` 先删 `attendance_rule_department` 再删 `attendance_department_rule`。

### 4.3 `config` JSON Schema

```jsonc
// flex_time
{"start": "10:00", "end": "19:00", "late_grace_until": "10:30",
 "required_minutes": 540,
 "leader_late_buffer": {"max_count": 5, "max_minutes": 30}}   // 主管覆盖用，可选
// fixed_time
{"start": "11:00", "end": "20:00",
 "late_buffer": {"max_count": 5, "max_minutes": 30}}          // 显式配置才生效
// monthly_buffer
{"late_buffer": {"max_count": 5, "max_minutes": 30}}
// hours_only
{}
// late_buffer 通用：{"max_count": 5, "max_minutes": 30, "trigger": "from_trigger"}
```

服务层校验：`rule_type` 合法；时间为 `HH:MM` 且 `start < end`；`late_grace_until >= start`；`required_minutes` 正整数；`max_count >= 0`、`max_minutes >= 0`；同一 `department_id` 只能绑定一条规则；绑定的 `department_id` 必须存在且任意两个绑定部门不能互为祖先/后代；`rule_key` 唯一；`hours_only` 不允许带缓冲/时间参数。

### 4.4 迁移种子数据（通过部门名+父路径查 `Department.id`，缺失则跳过并留 warning）

| `rule_key` | 名称 | 类型 | config | 绑定部门（leader_exempt） |
| --- | --- | --- | --- | --- |
| `flex_office_ops` | 职能与运营弹性班 | `flex_time` | 10:00/19:00/10:30/540 + `leader_late_buffer{5,30}` | 财务部、人事行政部、商务部（true）、运营部 |
| `buyers_fixed` | 买手部固定班 | `fixed_time` | 11:00/20:00 + `late_buffer{5,30}` | 买手部（true） |
| `short_video_fixed` | 短视频固定班 | `fixed_time` | 10:30/19:30 + `late_buffer{5,30}` | 短视频 |
| `customer_service_buffer` | 客服部排班缓冲 | `monthly_buffer` | `late_buffer{5,30}` | 客服部 |
| `pattern_room_buffer` | 版房排班缓冲 | `monthly_buffer` | `late_buffer{5,30}` | 版房 |
| `live_hours_only` | 直播部只看工时 | `hours_only` | `{}` | 直播部 |

种子绑定集合互不为祖先/后代（运营部不含商务部/直播部/短视频；运营中心不绑定），可被页面校验通过。仓储部不绑定，走 legacy。所有绑定默认 `leader_exempt=false`，仅商务部、买手部为 `true`。

## 5. 接口与服务

### 5.1 规则配置服务 `backend/app/services/attendance_rule_config.py`
- `load_rule_book(db) -> RuleBook`：读两张表 + 部门树，构建 `department_id → RuleBinding`，展开祖先/后代映射；进程内不缓存（配置改动即时生效，查询量小），调用方每次请求加载一次并向下传递。
- `resolve_employee_rule(employee, department, book) -> EffectiveRule`。
- `list_rules(db) -> list[dict]`：规则列表（含绑定部门 id/名称/是否主管免打卡/是否启用的下级展开预览）。
- `list_bindable_departments(db) -> list[dict]`：全部在用部门（id/name/parent_id/leader 姓名），供前端部门树选择。
- `replace_rules(db, payload, *, operator_id) -> None`：全量替换规则与绑定（页面保存即一次 PUT），先校验后事务写入。写入后用 `observability.safe_message` 记录一条日志：仅规则 key/类型/绑定部门数量/操作人 id（`request_id` 自动带上），不记正文。

### 5.2 路由 `backend/app/routes/v1/attendance.py`
- `GET /v1/attendance/rules`（`_require_management_permission`，仅 hr/admin）：返回 `{rules, departments, unassigned_departments, defaults}`。
- `PUT /v1/attendance/rules`（同上）：请求体 `{rules: [{rule_key, rule_name, rule_type, config, enabled, sort_order, departments: [{department_id, leader_exempt}]}]}`；校验失败返回 400（中文可读消息）；成功返回同 GET 的最新数据。
- `config.py` 的 `attendance_no_shift_departments` 保留并生效于**未配置规则**的部门（仓储部沿用）；`no_shift_department_ids(db)` 改为返回「环境变量名单中、且没有命中任何已启用规则绑定的部门」。直播部移出 no_shift 后走 `hours_only`，其缺卡/旷工进入次日异常提醒候选（见 §11.4 确认项），周期提醒 `no_shift` 分支不再覆盖它。

### 5.3 判定引擎 `backend/app/services/attendance_judgment.py`
对外提供：
- `EffectiveRule`、`DayJudgment`、`MonthJudgment`（`day(date)`）。
- `judge_month(records_by_date, shift_days_by_date, leave_dates, rule, *, year_month, today) -> MonthJudgment`：纯函数，完成每日原始判定 + 月度缓冲。
- 状态与异常常量沿用/新增：`STATUS_EXEMPT = "免打卡"`，其余复用 `attendance_management` 现有中文状态（常量迁移到引擎并保持字符串一致）。
- 辅助 `effective_anomaly_types(...)` 与 `tally_month(...)` 供只做统计的调用方使用。
- 统一请假加载器 `load_leave_dates(db, employee_ids, start, end)`（放本模块或 `attendance_management.py` 并导入）。

## 6. 消费方改造（逐处）

通用做法：各消费方用 `attendance_rule_config.load_rule_book(db)` 一次加载规则，按员工解析 `EffectiveRule`；`legacy` 员工保持原代码路径；其余员工按 (员工×自然月) 批量加载整月 `AttendanceRecord`（过滤 `task_shift_type != 1` 参与判定）与 `EmployeeShiftDay`、请假日期，调用 `judge_month`，再切片到展示区间/日期，避免逐人查询。

### 6.1 考勤管理看板 `attendance_management.build_management_dashboard`
- 查询扩展：加载 `target_date` 所在自然月整月的 `AttendanceRecord` 与 `EmployeeShiftDay`（仅涉及员工），按员工分组判定，取 `target_date` 的 `DayJudgment`。
- 顶部统计卡片、`department_attendance_stats`、`department_late_stats`、图表、`abnormal_employees`（按员工+日期聚合生效异常的并集，不再逐行并集原始值）、`work_hours_ranking`、9 组 `drilldowns` 全部改为读生效判定：迟到/早退/缺卡计数用生效 `anomaly_types`；`anomaly_detail` 用引擎给出的分钟数（迟到 N 分钟 / 早退 N 分钟 / 缺上班卡 / 缺下班卡 / 缺上下班卡）。
- 明细 `records`：`status` 用生效状态；`anomaly_types` 用生效异常类型；新增 `raw_anomaly_types` 保留飞书原始归类；新增 `late_waived_minutes` / `buffer_note`（前端在状态旁提示）。多段班次各行都展示该员工当日生效状态（与现有一致）。
- 免打卡主管：排班工作日进 `expected_count`、`actual_count`，不进 `abnormal_employees` 与任何异常计数；明细状态「免打卡」。
- 部门筛选 `department_id` 行为不变；CSV/导出同步使用生效字段。
- 未配置部门/未配置员工走 legacy 原逻辑。

### 6.2 周期提醒 `attendance_period_notice`
- `_day_status` / `build_employee_period` / `build_periods`：配置规则员工用引擎判定（整月上下文）。**按区间内每个日期 + `EmployeeShiftDay` 生成每日判定**：排班工作日即使完全没有 `AttendanceRecord` 也要生成一天并判旷工/待打卡（今天及未来日期不计异常）；排班休息日记为休息；无排班记录日期记未排班（不计应出勤）。
- `build_periods` 选人：legacy 员工沿用现有「区间内有记录」；配置规则部门额外纳入「在职且区间内有排班 `EmployeeShiftDay` 或记录」的员工（含免打卡主管），避免无记录漏出名单。区间相关月份逐个自然月计算缓冲（周报跨月时各自计算）。
- `EmployeePeriod.days` 的 `DayStatus.label` 用引擎标签（`迟到 N 分钟`、`早退 N 分钟`、`缺上班卡`、`缺下班卡`、`缺上下班卡`、`正常`、`休息`、`免打卡`、`缺卡` 按 kind 汇总），`counts` 用生效异常类型（`missing_punch → missing`）。
- `no_shift` 标志只对 legacy 部门为真；配置规则部门不再算 no_shift。免打卡主管不产异常卡片。
- 周报/月报/月度核对卡片模板 `feishu_card` 无需改字段，仅数据来源变化；核对 `attendance_reconcile._remind_card` 复用 `build_employee_period` 自动一致。

### 6.3 次日异常提醒 `attendance_anomaly_notice`
- `collect_candidates(db, work_date)`：对配置规则员工用引擎（work_date 所在自然月整月上下文）取当天的生效异常。**日级判定 → 班段条目的映射**：
  - 当天有 `AttendanceRecord` 行（非加班）→ 每个班段行生成一条 `NoticeEntry(shift_seq, task_shift_type, shift_label, effective_types)`，`types` 为当天生效异常类型；
  - 当天无记录且判定旷工 → 生成一条 `shift_seq=0` 的 `NoticeEntry`，`shift_label` 取排班标签（无则「未打卡」），`types` 为旷工标记（沿用现有旷工表示方式）；
  - 免打卡、休息、请假、未排班、缓冲期内迟到、当天待打卡 → 不生成候选，不写 `AttendanceAnomalyNoticeLog`。
- `_pre_sync` 保持现有同步窗口（仅同步当天及必要范围）；月度缓冲按库中已同步的当月数据计算，历史记录/排班未同步时缓冲可能偏乐观——这是已记录的已知限制，不改为每次全月重同步。
- `format_shift_time`、卡片结构不变；legacy 部门沿用现有逻辑。

### 6.4 考勤统计与调整分参考 `attendance_stats`
- `AttendanceStatisticsService.summarize` / `summarize_all`：查询区间内配置规则员工的异常聚合改用引擎生效判定（按自然月分组计算缓冲，再按区间汇总 `anomaly_counts` / `anomaly_days` / by_period）；legacy 保持读原始 `anomaly_types`。
- `GET /v1/attendance/summary`、`/adjustment` 及评分页 `AttendancePanel` 自动跟随，无需改前端。

### 6.5 绩效参考证据（扣分参考来源）
- **写入**：`attendance_sync.generate_evidence` 改为按 (employee, 自然月) 用引擎计算生效异常**天数**后写 `record_attendance_anomalies`，`count` 语义改为「该月该类型生效异常天数（每人每天每类型至多 1）」，同步更新相关测试与前端说明；仍为 `reference_only`，`add_metric_value` 拒绝考勤来源的红线不变。`generate_evidence` 仍按 `source_ref = {employee_id}|{period}|attendance|{atype}` 精确清理自动证据再写入。
- **同步报告口径**：`AttendanceSyncService._persist_tasks` 的 `report.anomaly_counts` 保持统计飞书原始同步结果（同步报告反映同步本身），不改引擎口径。
- **读取现算**：新增统一函数 `attendance_evidence_service.build_effective_attendance_view(db, employee_id, period)`：
  - 用引擎现算该员工该自然月的生效异常天数；
  - 同时读取库中已存考勤 `Evidence`（手工补充通过 `POST /api/attendance/anomalies` 写入，`summary` 标记「手工补充」）；
  - **合并规则**：按异常类型取 `max(引擎生效天数, 已存手工证据 count 合计)` 作为该类型 `count`；两方都没有的类型不输出（无证据时返回 `[]`，六类补零仍由前端 `AttendancePanel.vue` 完成，与现状一致）；`evidence_id` 取已存证据 id，没有则为空串；`as_of` 取读取时刻/月内最大记录日期；免责声明不变。
  - 调用方全部改用该函数：
    - `routes/v1/attendance.py` 的 `GET /v1/attendance/anomalies`（保留现有字段结构，兼容 `test_attendance_api.py:350` 手工证据用例）；
    - `routes/v1/assessment_records.py::get_assessment_record`（前端评分页实际调用，`:359` 的 `build_attendance_view` 改为现算结果）；
    - 旧并行路由 `main.py:1006-1050` 评估记录详情同步改；
    - `review_service._collect_evidence` / `build_draft_payload`（按任务 period 调用现算，送智能体的 `attendance_anomalies` 为生效口径）；
    - `agent_tool_service.load_evidence` 中 attendance 来源读现算结果（非 attendance 来源保持读库）。
- `POST /api/attendance/anomalies` 手工写入端点保持原状（人工补充证据，参与合并）。
- 规则保存（PUT）后无需批量重写历史 Evidence；旧自动 Evidence 仅作为历史留档，展示以现算为准。

### 6.6 工作台/明细接口
- `GET /v1/attendance/records`、`GET /v1/attendance/visible-records`：配置规则员工的每条记录返回生效后的 `anomaly_types`，并新增 `raw_anomaly_types`（原始飞书归类）；legacy 员工两字段一致。员工端 `AttendanceRecordsPanel.vue` 继续读 `anomaly_types`（生效值，口径统一为预期）；「原始结果」列 `rawResultDisplay` 保持按 `check_in_result/check_out_result` 字段展示，不改为 `raw_anomaly_types`，后者只作辅助字段/tooltip。

## 7. 前端

- `frontend/src/api/attendance.ts`：新增类型 `AttendanceRuleType`、`AttendanceRuleConfig`、`AttendanceRuleDepartment`、`AttendanceRule`、`AttendanceRulesResponse`；新增 `fetchAttendanceRules()`、`saveAttendanceRules(payload)`；`AttendanceManagementRecord` 增加 `raw_anomaly_types: string[]`、`late_waived_minutes: number`、`buffer_note: string`；`VisibleAttendanceRecord` 增加 `raw_anomaly_types`。部门列表直接用 `GET /v1/attendance/rules` 返回的 `departments`，不新增部门接口。
- `frontend/src/views/system/AttendanceManagement.vue`：
  - 顶部工具栏新增「考勤规则设置」按钮（仅 hr/admin 已有权限可见页面，同页按钮直接展示），打开 `el-drawer`。
  - 抽屉内容：规则列表（规则名、类型标签、参数表单：上下班时间 `el-time-select`、宽限时间、满岗时长、迟到缓冲次数/分钟、主管缓冲/主管免打卡）；每条规则绑定部门树选择（多选，`el-tree` 带下级提示，校验冲突时展示后端中文错误）；显示未绑定部门清单（提示「保持现状」）；新增/删除/启禁用/排序；保存校验错误展示；`updated_at` 展示；「保存」调 PUT 并刷新看板。
  - 看板明细状态列：`statusTagType/statusTagClass` 增加「免打卡」样式；`buffer_note` 非空时在状态旁以小字/提示展示；`rawResultDisplay` 保持读结果字段，新增 `raw_anomaly_types` 作 tooltip/辅助。
  - 统计卡片/异常名单/下钻不改模板，随接口数据自动一致。
- 样式复用现有 section-card / el-drawer 风格。

## 8. 测试计划

按 TDD 先写失败测试。

### 8.1 引擎单元测试 `backend/app/tests/test_attendance_judgment.py`
- 弹性班：10:30:00 / 10:30:59 不迟到；10:31:00 迟到 1 分钟；9:00 到 19:00 正常；10:20 到需 19:20 下班、19:19:59 早退 1 分钟、19:20 正常；缺一端缺卡；两端都缺旷工；当天待打卡；未来日期不计；普通员工无缓冲（迟到即计）。
- 固定班：买手 11:00 边界；短视频 10:30–19:30；早退严格。
- 排班缓冲：用飞书班次时间；`NoNeedCheck` 双端/单端（Normal+NoNeedCheck、Lack+NoNeedCheck 等）；无班次回退原始异常；跨午夜班次分钟计算。
- 月度缓冲：显式 `late_buffer` 才生效；≤5 次且 <30 分钟全部不记迟到（状态正常 + 缓冲注记）；第 6 次触发且从触发当次起计；累计恰好 30 分钟触发；跨月重置；缓冲不影响早退/缺卡；触发后后续迟到均计。
- 主管：路径上上级/兄弟部门 leader 命中（如员工在拼多多&淘宝小组、leader 跨部门）；弹性部门主管 10:00–19:00，10:05 迟到 5 分钟且享缓冲，10:31 迟到 31 分钟；主管早退严格；`leader_exempt` 主管免打卡（休息日/工作日/无排班三种）；版房 inactive leader 仍识别。
- 直播 `hours_only`：结果字段 `Normal/Normal` + 时间为空 → 正常；不判迟到早退；`Lack` 缺端判缺卡；两端缺旷工；当天待打卡。
- legacy 返回 legacy 标记，不产判定。
- 多段班次：首段上班、末段下班、中间段缺一端追加缺卡；加班班段 `task_shift_type=1` 不参与判定。
- 请假/NoNeedCheck/休息/未排班优先级；月中调部门/改规则按当前规则重算整月（预期语义）边界测试。

### 8.2 规则配置测试 `backend/app/tests/test_attendance_rule_config.py`
- 默认种子（迁移后）与页面列表一致，且种子本身通过 `PUT /v1/attendance/rules` 原样保存不报 400；祖先/后代重叠、重复部门、非法时间/数值/类型、`late_grace_until < start`、`hours_only` 带参数均 400；全量替换原子性；规则改名/改参数后判定立即变化；`no_shift_department_ids` 排除已配置部门、保留仓储部；GET/PUT 权限（普通员工 403）；迁移升降级幂等（SQLite + PG 兼容路径）。

### 8.3 消费方一致性测试
- `test_attendance_management_dashboard.py` 增补：弹性/固定/缓冲/直播/免打卡主管/leader 在 summary、department_attendance_stats、abnormal_employees、drilldowns、records 五处一致；缓冲期内迟到不出现在迟到卡片与异常名单；明细 `raw_anomaly_types` 保留原始；多段班次不重复计数。
- `test_attendance_period_notice_*.py`：配置规则部门周报/月报/核对计数按引擎；无记录排班工作日判旷工；免打卡主管有排班时出现且无异常；跨月周报缓冲分别计算；缓冲触发后周报计数变化。
- `test_attendance_anomaly_notice*.py`：缓冲期内不通知；触发日通知；免打卡不通知；客服部改按飞书班次且受缓冲；直播部缺卡进入候选；`test_attendance_anomaly_notice_candidates.py:91` 断言版房/客服不进提醒的用例更新为仅 legacy（仓储部）。
- `test_attendance_stats` / `adjustment`：summary 与看板一致；`/anomalies` 现算+手工证据合并（`test_attendance_api.py:350` 手工 count=3 保持通过）；`assessment_records.get_assessment_record`、`review_service.build_draft_payload`、`agent_tool_service.load_evidence` 与现算一致；`generate_evidence` count=异常天数；`add_metric_value` 仍拒绝考勤来源（回归）。
- `records` / `visible-records`：返回生效 `anomaly_types` + `raw_anomaly_types`；同步报告 `anomaly_counts` 保持原始口径。

### 8.4 前端
- `frontend/tests/attendance-rules-ui.test.ts`（源码契约，`npm run test:ci`）：AttendanceManagement.vue 存在规则设置抽屉、调用 `fetchAttendanceRules/saveAttendanceRules`、免打卡标签、`buffer_note`、`raw_anomaly_types`；api/attendance.ts 导出新函数与类型。
- Vitest 组件测试（`npm run test:component`）：规则抽屉打开/渲染/保存调用/错误提示；明细缓冲注记与免打卡样式渲染。

### 8.5 验证命令
```bash
python -m pytest -q
ruff check backend/app agent-service/app
cd frontend && npm run test:ci && npm run test:component && npm run build
```

## 9. 可观测性

- 不新增日志框架；规则保存路由通过现有 `RequestContextMiddleware` 自动带 `request_id`；服务层记录一条结构化日志：`attendance rule config updated rules=%d bindings=%d operator=%s`（只记数量与操作人 id，不记规则正文、姓名、手机号）。
- 引擎为纯函数不写日志；现有看板/提醒/同步的 `@observed_job`、`log_outbound` 保持不变。
- 迁移种子跳过缺失/歧义部门时记 warning（部门名，非敏感）。

## 10. 风险、兼容与回滚

- 仅新增两张表与一个迁移；不改 `attendance_record`、`evidence` 等既有表结构，飞书同步写入逻辑不变（除 `generate_evidence` 改读引擎）。
- 规则保存后即时影响所有消费方的读取口径（现算），无需重同步；**历史月份也按当前规则重算**，包括员工月中调部门、管理员改规则后的月初天数，这是「现算」的预期语义（测试覆盖）。
- legacy 部门完全走原路径，无行为变化。
- 回滚：`alembic downgrade` 删两张表 + 代码回退；已存 Evidence 不破坏。
- 性能：看板/周期提醒/证据现算整月查询按涉及员工批量取数，规则一次加载复用，纯函数内存计算无 IO；百人×31 天规模可接受，不引入缓存。

## 11. 待用户确认的假设

1. 弹性班（财务/人事/商务/运营部）**普通员工**不叠加月度迟到缓冲（原需求只给了 10:30 宽限；缓冲只确认给买手/短视频/客服/版房及主管）。如需普通员工也享缓冲，在规则配置里加 `late_buffer` 即可。
2. 免打卡主管无 `EmployeeShiftDay` 记录的日期按「未排班」不计应出勤（与现有看板一致）；有排班休息日计休息、有排班工作日计应出勤/实际出勤。
3. 月度缓冲按自然月全部已同步数据重算（查看历史某天也按整月口径），不是「截至当天」的快照；次日提醒前不补同步整月历史。
4. 直播部移出 `no_shift` 后，缺卡/旷工进入次日异常提醒候选（迟到/早退仍不判）。
5. 主管识别覆盖「员工所属部门到绑定根部门路径上任一部门的 leader_id」（含跨部门/上级负责人、inactive 的 leader 仍按 id 识别）；运营中心/总经办等绑定根之外的 leader 不纳入。
