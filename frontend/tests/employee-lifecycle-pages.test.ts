import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const read = (path: string) =>
  readFileSync(fileURLToPath(new URL(path, import.meta.url)), 'utf8')

const component = read('../src/components/HrLedgerTableView.vue')
const ledgerApi = read('../src/api/hrLedger.ts')
const management = read('../src/views/system/EmployeeManagement.vue')
const register = read('../src/views/system/EmployeeRegister.vue')
const transfers = read('../src/views/system/EmployeeTransfers.vue')
const offboarding = read('../src/views/system/EmployeeOffboarding.vue')
const menu = read('../src/navigation/workspaces.ts')
const router = read('../src/router/index.ts')

test('入职办理页面展示待入职信息与入职资料台账', () => {
  assert.match(register, /HrLedgerTableView/)
  assert.match(register, /tblMyl24BprzaeL7/)
  assert.match(register, /tbl8H3Un0b7Ymybl/)
  assert.match(register, /待入职信息/)
  assert.match(register, /入职资料台账/)
  assert.match(register, /completeLifecycleOnboarding\(/)
  assert.match(register, /pendingRecordId/)
  assert.match(register, /试用期（月）/)
  assert.match(register, /入职日期/)
  assert.match(register, /rowActions/)
  assert.match(ledgerApi, /\/hr-ledger\/lifecycle\/onboarding/)
})

test('入职办理不再只调用旧的建号接口', () => {
  assert.equal(register.includes('registerEmployee('), false)
})

test('转正/调动页面展示试用期名单与提醒检查', () => {
  assert.match(transfers, /getLifecycleProbations/)
  assert.match(transfers, /runLifecycleReminders/)
  assert.match(transfers, /试用期员工/)
  assert.match(transfers, /立即检查提醒/)
  assert.match(transfers, /转正到期日/)
  assert.match(ledgerApi, /\/hr-ledger\/lifecycle\/probations/)
  assert.match(ledgerApi, /\/hr-ledger\/lifecycle\/reminders\/run/)
})

test('员工花名册展示生命周期阶段列与筛选', () => {
  assert.match(management, /生命周期/)
  assert.match(management, /lifecycleStage/)
  assert.match(management, /lifecycleStageLabel/)
  assert.match(management, /probation/)
})

test('转正/调动页面展示转正申请台账而非占位空页', () => {
  assert.match(transfers, /HrLedgerTableView/)
  assert.match(transfers, /tblU0LEJtUNzx3Rz/)
  assert.match(transfers, /转正申请/)
  assert.equal(transfers.includes('功能建设中'), false)
  assert.equal(transfers.includes('敬请期待'), false)
})

test('离职管理页面展示离职申请与员工离职台账而非占位空页', () => {
  assert.match(offboarding, /HrLedgerTableView/)
  assert.match(offboarding, /tblVFVdJqkOwXli8/)
  assert.match(offboarding, /tblnS3ZcbgvysBqi/)
  assert.match(offboarding, /离职申请/)
  assert.match(offboarding, /员工离职/)
  assert.equal(offboarding.includes('功能建设中'), false)
  assert.equal(offboarding.includes('敬请期待'), false)
})

test('公共台账表格组件复用 hr-ledger 接口并支持搜索分页与状态筛选', () => {
  assert.match(component, /getHrLedgerTable/)
  assert.match(component, /getHrLedgerTables/)
  assert.match(component, /row\.fields\[col\]/)
  assert.match(component, /el-pagination/)
  assert.match(component, /el-select/)
  assert.match(component, /statusOptions/)
  assert.match(component, /lastError/)
})

test('三个生命周期页面仍挂在员工管理菜单与路由下', () => {
  for (const route of [
    '/system/employee-register',
    '/system/employee-transfers',
    '/system/employee-offboarding',
  ]) {
    assert.match(menu, new RegExp(route))
    assert.match(router, new RegExp(route))
  }
})

test('员工花名册页支持从飞书花名册同步本地员工', () => {
  assert.match(ledgerApi, /syncRosterToLocalEmployees/)
  assert.match(ledgerApi, /\/hr-ledger\/lifecycle\/roster-sync/)
  assert.match(management, /syncRosterToLocalEmployees/)
  assert.match(management, /同步花名册/)
})

test('入职办理预填兼容飞书待入职信息真实列名', () => {
  assert.match(register, /待入职姓名-自动/)
  assert.match(register, /待入职岗位-自动/)
  assert.match(register, /待入职时间-自动/)
})
