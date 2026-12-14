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

test('周期提醒页对接三个后端接口', () => {
  assert.match(api, /'\/attendance\/period-notice\/status'/)
  assert.match(api, /'\/attendance\/period-notice\/logs'/)
  assert.match(view, /fetchAttendancePeriodNoticeStatus/)
  assert.match(view, /fetchAttendancePeriodNoticeLogs/)
})

test('月度核对页对接核对、催办、锁定、异议四个接口', () => {
  assert.match(api, /'\/attendance\/reconcile'/)
  assert.match(api, /'\/attendance\/reconcile\/remind'/)
  assert.match(api, /'\/attendance\/reconcile\/lock'/)
  assert.match(api, /'\/attendance\/reconcile\/disputes'/)
  assert.match(view, /remindAttendanceReconcile/)
  assert.match(view, /lockAttendanceReconcile/)
})

test('两个 tab：周期提醒与月度核对', () => {
  assert.match(view, /label="周期提醒"/)
  assert.match(view, /label="月度核对"/)
  assert.match(view, /periodTab = ref<'notice' \| 'reconcile'>\('notice'\)/)
})

test('催办与锁定按钮在没有待处理人时禁用', () => {
  assert.match(view, /:disabled="!reconcileUnconfirmedCount"/)
  assert.match(view, /:disabled="!reconcileLockableCount"/)
  assert.match(view, /summary\.pending \+ summary\.disputed/)
})

test('核对周期必须是 YYYY-MM，默认上一个月', () => {
  assert.match(view, /\^\\d\{4\}-\\d\{2\}\$/)
  assert.match(view, /defaultPeriodKey/)
  assert.match(view, /now\.getMonth\(\) - 1/)
})

test('页面说明无排班部门只判正常上下班、不印时间', () => {
  assert.match(view, /无排班部门只判断有没有正常上下班，不印具体时间/)
})

test('异议表展示来源（对话/卡片）', () => {
  assert.match(view, /row\.source === 'chat' \? '对话' : '卡片'/)
})
