import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const view = readFileSync(
  fileURLToPath(
    new URL('../src/views/system/AttendanceManagement.vue', import.meta.url),
  ),
  'utf8',
)
const api = readFileSync(
  fileURLToPath(new URL('../src/api/attendance.ts', import.meta.url)),
  'utf8',
)
const router = readFileSync(
  fileURLToPath(new URL('../src/router/index.ts', import.meta.url)),
  'utf8',
)
const workspaces = readFileSync(
  fileURLToPath(new URL('../src/navigation/workspaces.ts', import.meta.url)),
  'utf8',
)

test('菜单新增「考勤管理」，与飞书同步 / 考勤同步同级且使用独立权限位', () => {
  assert.match(workspaces, /label: '考勤管理'/)
  assert.match(workspaces, /path: '\/system\/attendance-management'/)
  assert.match(workspaces, /permission: 'system:attendance-management:view'/)
})

test('路由挂载考勤管理页并做权限守卫', () => {
  assert.match(router, /AttendanceManagement/)
  assert.match(router, /\/system\/attendance-management/)
  assert.match(router, /system:attendance-management:view/)
})

test('前端 API 对接考勤管理看板接口', () => {
  assert.match(api, /'\/attendance\/management\/dashboard'/)
  assert.match(api, /export (async )?function fetchAttendanceManagementDashboard/)
})

test('看板包含顶部统计、指标卡片、三类图表、筛选与明细', () => {
  assert.match(view, /应出勤人数/)
  assert.match(view, /实际出勤人数/)
  assert.match(view, /出勤率/)
  assert.match(view, /迟到/)
  assert.match(view, /早退/)
  assert.match(view, /旷工/)
  assert.match(view, /缺卡/)
  assert.match(view, /各部门工时分布/)
  assert.match(view, /各部门迟到统计/)
  assert.match(view, /工时排行榜/)
  assert.match(view, /el-date-picker/)
  assert.match(view, /el-select/)
  assert.match(view, /el-table/)
  assert.match(view, /刷新/)
})

test('看板展示各部门出勤率 / 缺勤率以及异常员工清单', () => {
  assert.match(view, /缺勤率/)
  assert.match(view, /异常员工/)
  assert.match(view, /department_attendance_stats/)
  assert.match(view, /abnormal_employees/)
})

test('看板提供「同步并刷新」按钮，同步当前日期后重新加载数据', () => {
  assert.match(view, /同步并刷新/)
  assert.match(view, /triggerAttendanceSync/)
  assert.match(view, /syncAndRefresh/)
})

test('考勤明细列表新增「班次」列：显示 HH:MM-HH:MM，无排班显示「未排班」', () => {
  assert.match(view, /label="班次"/)
  assert.match(view, /row\.shift_time/)
  assert.match(view, /未排班/)
  // 列宽固定且足够完整显示 09:00-18:00，避免被截断
  const shiftCol = view.match(/<el-table-column label="班次"[^>]*>/)
  assert.ok(shiftCol, '应存在班次列')
  const width = shiftCol[0].match(/width="(\d+)"/)
  assert.ok(width && Number(width[1]) >= 100, '班次列宽应不少于 100px')
  // 班次列位于明细表（含「上班打卡」的表格）且排在部门列之后
  const detailTable = view.slice(view.indexOf('考勤明细记录'))
  assert.match(detailTable, /label="班次"/)
  assert.ok(detailTable.indexOf('label="班次"') > detailTable.indexOf('label="部门"'))
  assert.match(api, /shift_time:\s*string \| null/)
})

test('统计指标卡片全部可点击下钻，弹窗展示名单、搜索、部门筛选与导出', () => {
  // 8 张卡片均绑定 openDrilldown
  const metricBlock = view.slice(view.indexOf('<!-- 指标卡片 -->'), view.indexOf('<!-- 各部门出勤率'))
  const clicks = metricBlock.match(/@click="openDrilldown\('/g) ?? []
  assert.equal(clicks.length, 8, '8 张指标卡片应全部可点击')
  for (const key of [
    'attendance_rate',
    'absence_rate',
    'expected_count',
    'actual_count',
    'late_count',
    'early_leave_count',
    'absent_count',
    'missing_punch_count',
  ]) {
    assert.match(metricBlock, new RegExp(`openDrilldown\\('${key}'\\)`))
  }
  // 可点击视觉提示
  assert.match(view, /class="[^"]*clickable/)
  assert.match(view, /ArrowRight|TopRight/)
  // 抽屉与字段
  assert.match(view, /el-drawer/)
  assert.match(view, /drilldowns/)
  assert.match(view, /搜索姓名/)
  assert.match(view, /导出名单/)
  assert.match(view, /暂无相关记录/)
  for (const label of ['姓名', '部门', '岗位', '班次时间', '上班打卡', '下班打卡', '异常说明']) {
    assert.match(view, new RegExp(`label="${label}"`))
  }
  // 数量汇总（例如「迟到 1 人」）
  assert.match(view, /人/)
  // 类型定义
  assert.match(api, /drilldowns:/)
  assert.match(api, /AttendanceDrilldownRow/)
})
