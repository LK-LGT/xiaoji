import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import {
  REMINDER_WEEKDAYS,
  isReportTypeAllowed,
  reminderWeekdayLabel,
  resolveSettingsScope,
} from '../src/views/system/weeklyReportSettingsUi.ts'

function readSource(relativePath: string): string {
  return readFileSync(fileURLToPath(new URL(relativePath, import.meta.url)), 'utf8')
}

const apiSource = readSource('../src/api/weeklyReport.ts')
const viewSource = readSource('../src/views/system/WeeklyReportSettings.vue')
const editorSource = readSource('../src/views/system/WeeklyReportFieldEditor.vue')

function assertApiCallWithReportType(functionName: string): void {
  const pattern = new RegExp(
    `weeklyReportApi\\.${functionName}\\([\\s\\S]*?reportType\\.value\\)`,
  )
  assert.match(viewSource, pattern, `${functionName} 必须显式传当前模板类型`)
}

test('settings page has report type switch and passes reportType to api', () => {
  const scope = resolveSettingsScope(['system:weekly-report:manage'])
  assert.equal(scope.showTemplateTypeSwitch, true)
  assert.equal(scope.defaultReportType, 'department')
  assert.deepEqual(
    scope.reportTypeOptions.map((option) => option.value),
    ['department', 'employee'],
  )

  assert.match(viewSource, /v-model="reportType"/)
  assert.match(viewSource, /@change="handleReportTypeChange"/)

  assertApiCallWithReportType('getDepartments')
  assertApiCallWithReportType('getDepartmentConfig')
  assertApiCallWithReportType('saveDepartmentConfig')
  assertApiCallWithReportType('publishDepartment')
  assertApiCallWithReportType('getGeneralConfig')
  assertApiCallWithReportType('saveGeneralConfig')
  assertApiCallWithReportType('publishGeneralConfig')

  assert.equal(
    (apiSource.match(/reportType: WeeklyReportTemplateType = 'department'/g) ?? []).length,
    7,
    '设置类 API 的 reportType 默认值都应为 department',
  )
  assert.ok(
    (apiSource.match(/params: \{ reportType \}/g) ?? []).length >= 7,
    '设置类 API 请求必须带 reportType 查询参数',
  )
})

test('leader is pinned to employee type and cannot manage department template', () => {
  const leaderScope = resolveSettingsScope(['weekly-report:employee-template:manage'])
  assert.equal(leaderScope.canManage, false)
  assert.equal(leaderScope.canManageEmployeeTemplate, true)
  assert.equal(leaderScope.showTemplateTypeSwitch, false)
  assert.equal(leaderScope.defaultReportType, 'employee')
  assert.deepEqual(
    leaderScope.reportTypeOptions.map((option) => option.value),
    ['employee'],
  )
  assert.equal(isReportTypeAllowed(leaderScope, 'department'), false)
  assert.equal(isReportTypeAllowed(leaderScope, 'employee'), true)
  assert.equal(isReportTypeAllowed(resolveSettingsScope(['system:weekly-report:manage']), 'department'), true)

  // 主管只能看自己的部门，不能用 HR 的部门列表接口。
  assert.match(viewSource, /authStore\.user\?\.deptId/)
  assert.match(viewSource, /if \(!scope\.value\.canManage\)[\s\S]*?getDepartmentConfig/)
})

test('general fields are readonly for non-manager', () => {
  assert.match(editorSource, /readonly\?: boolean/)
  assert.match(editorSource, /:disabled="readonly/)
  assert.match(editorSource, /v-if="!readonly"/)
  assert.match(viewSource, /:readonly="!scope\.canManage"/)
  assert.match(viewSource, /由 HR 配置/)
})

test('settings page renders reminder section with weekday/time controls', () => {
  assert.deepEqual(
    REMINDER_WEEKDAYS.map((day) => day.value),
    [1, 2, 3, 4, 5, 6, 7],
  )
  assert.deepEqual(
    REMINDER_WEEKDAYS.map((day) => day.label),
    ['周一', '周二', '周三', '周四', '周五', '周六', '周日'],
  )
  assert.equal(reminderWeekdayLabel(3), '周三')

  assert.match(viewSource, /提醒设置/)
  assert.match(viewSource, /v-model="reminder\.enabled"/)
  assert.match(viewSource, /v-model="reminder\.firstWeekday"/)
  assert.match(viewSource, /v-model="reminder\.firstTime"/)
  assert.match(viewSource, /v-model="reminder\.secondEnabled"/)
  assert.match(viewSource, /v-model="reminder\.secondWeekday"/)
  assert.match(viewSource, /v-model="reminder\.secondTime"/)
  assert.match(viewSource, /v-model="reminder\.hrDigestEnabled"/)
  assert.match(viewSource, /@click="saveReminder"/)

  assert.match(apiSource, /getReminderConfig/)
  assert.match(apiSource, /updateReminderConfig/)
  assert.equal(
    (apiSource.match(/'\/weekly-report-reminder\/config'/g) ?? []).length,
    2,
    '提醒配置读写都必须走单数路径 /weekly-report-reminder/config',
  )
})

test('HR can switch both report types', () => {
  const scope = resolveSettingsScope([
    'system:weekly-report:manage',
    'weekly-report:employee-template:manage',
  ])
  assert.equal(scope.showTemplateTypeSwitch, true)
  assert.equal(scope.defaultReportType, 'department')
  assert.deepEqual(
    scope.reportTypeOptions.map((option) => option.value),
    ['department', 'employee'],
  )
  assert.deepEqual(
    scope.reportTypeOptions.map((option) => option.label),
    ['主管周报', '员工周报'],
  )
  assert.match(viewSource, /v-for="option in scope\.reportTypeOptions"/)
  assert.match(viewSource, /\{\{ option\.label \}\}/)
})
