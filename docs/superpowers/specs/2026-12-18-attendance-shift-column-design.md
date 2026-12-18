# 考勤管理明细列表新增「班次」列 — 设计（2026-12-18）

## 目标
在「考勤管理」看板的考勤明细记录列表中新增「班次」列，展示员工当天班次时间段（如 `09:00-18:00`），按日期、部门筛选后同步显示。

## 非目标
- 不改动汇总指标、图表、异常员工清单、权限（仍仅 hr/admin 可见）与现有筛选逻辑。
- 不新增实时飞书排班接口调用，不新增数据库迁移。

## 数据来源
`attendance_record` 表已由考勤同步写入飞书班次规定上下班时间：
- `check_in_shift_time`、`check_out_shift_time`（epoch 秒，来源 `attendance_sync.py`）。

## 方案
- 后端 `build_management_dashboard` 明细 `records` 每条新增 `shift_time` 字段：复用 `attendance_anomaly_notice.format_shift_time()` 转本地 `HH:MM`，起止齐全返回 `"HH:MM-HH:MM"`，任一缺失返回 `null`。
- 前端明细表在「部门」列后新增「班次」列：固定宽度 110px 保证时间格式完整显示；`null` 显示灰色「未排班」。
- 休息日记录（`NoNeedCheck`）通常无班次时间，同样显示「未排班」，不额外加备注。
- 同一员工同一天多班段（正常班段 + 加班班段）沿用现有逻辑每班段一行，各显示对应班次。

## 验证
- 后端：`test_attendance_management_dashboard.py` 新增班次格式化、缺失返回 null、部门筛选测试。
- 前端：`frontend/tests/attendance-management-ui.test.ts` 契约测试断言列名、字段、「未排班」与列宽；`npm run test:ci`、`npm run build`。

---

# 考勤管理指标卡片下钻名单 — 设计（2026-12-18）

## 目标
8 张指标卡片全部可点击，打开右侧抽屉展示对应员工名单；名单人数与卡片数字严格一致。

## 方案
- 后端在 `build_management_dashboard` 的同一次聚合中生成 `drilldowns`（按 `summary` 字段名 key）：
  `attendance_rate`(=实际出勤名单)、`absence_rate`(=缺勤名单)、`expected_count`、`actual_count`、`late_count`、`early_leave_count`、`absent_count`、`missing_punch_count`。
  每个名单每员工一行，字段：employee_id、employee_name、department_id、department_name、position、shift_time、check_in_time、check_out_time、anomaly_detail。
- `anomaly_detail`：迟到 X 分钟 / 早退 X 分钟 / 缺上班卡 / 缺下班卡 / 缺上下班卡 / 旷工 / 正常，按 `attendance_period_notice._scheduled_labels` 同口径计算。
- 多班段按员工合并一行：班次时间去重拼接、异常说明合并、取最早上班卡与最晚下班卡。
- 前端：卡片 hover 高亮 + 右上角箭头；点击打开 `el-drawer`，顶部显示「指标名 N 人」，支持姓名搜索、部门筛选、导出 CSV（UTF-8 BOM）；数据取当前看板响应，沿用日期/部门筛选；0 人时显示「暂无相关记录」。权限不变。
