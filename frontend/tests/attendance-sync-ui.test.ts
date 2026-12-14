import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const view = readFileSync(
  fileURLToPath(
    new URL('../src/views/system/AttendanceSyncManagement.vue', import.meta.url),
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

test('考勤同步页调用同步与调度器状态两个后端接口', () => {
  assert.match(api, /'\/attendance\/sync'/)
  assert.match(api, /'\/attendance\/scheduler'/)
  assert.match(view, /triggerAttendanceSync/)
  assert.match(view, /fetchAttendanceSchedulerStatus/)
})

test('手动同步必须放宽超时，避免 30 天区间被默认 15s 截断', () => {
  assert.match(api, /timeout: 180_000/)
  assert.match(api, /start_date: params\.startDate/)
  assert.match(api, /end_date: params\.endDate/)
})

test('日期范围限制为 31 天且不能选未来日期', () => {
  assert.match(view, /MAX_RANGE_DAYS = 31/)
  assert.match(view, /disableFutureDate/)
  assert.match(view, /单次最多同步/)
})

test('页面明确考勤只作参考、不自动扣分', () => {
  assert.match(view, /reference_only/)
  assert.match(view, /不会进入算分集/)
  assert.match(view, /不自动扣分/)
})

test('调度器状态区分配置开关与线程运行态', () => {
  assert.match(view, /status\.enabled/)
  assert.match(view, /status\.running/)
  assert.match(view, /调度线程未运行/)
  assert.match(view, /consecutiveFailures/)
  assert.match(view, /lastError/)
})

test('路由与菜单都挂了考勤同步页，并复用 HR/管理员权限位', () => {
  assert.match(router, /AttendanceSyncManagement/)
  assert.match(router, /\/system\/attendance-sync/)
  assert.match(workspaces, /label: '考勤同步'/)
  assert.match(workspaces, /\/system\/attendance-sync/)
})

test('考勤异常提醒区块调用状态与日志两个后端接口', () => {
  assert.match(api, /'\/attendance\/anomaly-notice\/status'/)
  assert.match(api, /'\/attendance\/anomaly-notice\/logs'/)
  assert.match(view, /fetchAttendanceNoticeStatus/)
  assert.match(view, /fetchAttendanceNoticeLogs/)
  assert.match(view, /异常提醒/)
  assert.match(view, /skipped_corrected/)
})
