import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const dashboardPath = fileURLToPath(
  new URL('../src/views/employee/EmployeeDashboard.vue', import.meta.url),
)
const panelPath = fileURLToPath(
  new URL('../src/views/employee/components/AttendanceRecordsPanel.vue', import.meta.url),
)
const apiPath = fileURLToPath(new URL('../src/api/attendance.ts', import.meta.url))

const dashboard = readFileSync(dashboardPath, 'utf8')
const panel = readFileSync(panelPath, 'utf8')
const api = readFileSync(apiPath, 'utf8')

test('employee workbench embeds the attendance records panel', () => {
  assert.match(dashboard, /import AttendanceRecordsPanel from '\.\/components\/AttendanceRecordsPanel\.vue'/)
  assert.match(dashboard, /<AttendanceRecordsPanel \/>/)
})

test('attendance panel loads the role-scoped endpoint instead of trusting a client employee id', () => {
  assert.match(panel, /fetchVisibleAttendanceRecords/)
  assert.match(panel, /employeeId: employeeId\.value \|\| undefined/)
  // 可见范围以后端返回的 scope 为准，前端不自行推导角色
  assert.match(panel, /scope\.value = data\.scope/)
  assert.match(panel, /scopeLabel\.value = data\.scope_label/)
  assert.match(panel, /showEmployeeColumn = computed\(\(\) => scope\.value !== 'self'/)
})

test('attendance panel supports date range filtering and pagination', () => {
  assert.match(panel, /type="daterange"/)
  assert.match(panel, /value-format="YYYY-MM-DD"/)
  assert.match(panel, /startDate: dateRange\.value\[0\]/)
  assert.match(api, /start_date: params\.startDate/)
  assert.match(api, /end_date: params\.endDate/)
  assert.match(panel, /el-pagination/)
  assert.match(panel, /handlePageChange/)
})

test('attendance panel keeps the reference-only performance disclaimer', () => {
  assert.match(panel, /ATTENDANCE_ANOMALY_LABELS/)
  assert.match(panel, /考勤异常不自动扣分/)
  assert.match(panel, /绩效依据/)
  // 红线：前端不得用考勤计算分数
  assert.doesNotMatch(panel, /score\s*[+*\-/]=/)
  assert.doesNotMatch(panel, /anomaly.*\*\s*[0-9]/)
})

test('attendance api exposes the visible-records contract', () => {
  assert.match(api, /'\/attendance\/visible-records'/)
  assert.match(api, /export interface VisibleAttendancePage/)
  assert.match(api, /scope: AttendanceScope/)
  assert.match(api, /disclaimer: string/)
})
