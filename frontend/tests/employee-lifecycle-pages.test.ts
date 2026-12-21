import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const read = (path: string) =>
  readFileSync(fileURLToPath(new URL(path, import.meta.url)), 'utf8')

const component = read('../src/components/HrLedgerTableView.vue')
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
  assert.match(register, /registerEmployee\(/)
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
