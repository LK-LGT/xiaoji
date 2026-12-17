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
