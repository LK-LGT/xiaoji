import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const read = (path: string) => readFileSync(fileURLToPath(new URL(path, import.meta.url)), 'utf8')

const flow = read('../src/components/EmployeeLifecycleFlow.vue')
const pages = {
  roster: read('../src/views/system/EmployeeManagement.vue'),
  headcount: read('../src/views/system/HeadcountRequests.vue'),
  register: read('../src/views/system/EmployeeRegister.vue'),
  transfers: read('../src/views/system/EmployeeTransfers.vue'),
  offboarding: read('../src/views/system/EmployeeOffboarding.vue'),
  ledger: read('../src/views/system/HrLedger.vue'),
}

test('员工全生命周期闭环导航串联 1 增员需求 → 2 入职办理 → 3 转正/调岗 → 4 离职管理 → 5 花名册', () => {
  assert.match(flow, /增员需求/)
  assert.match(flow, /入职办理/)
  assert.match(flow, /转正\/调岗/)
  assert.match(flow, /离职管理/)
  assert.match(flow, /员工花名册/)
  assert.match(flow, /\/system\/headcount-requests/)
  assert.match(flow, /\/system\/employee-register/)
  assert.match(flow, /\/system\/employee-transfers/)
  assert.match(flow, /\/system\/employee-offboarding/)
  assert.match(flow, /\/system\/employees/)
  assert.match(flow, /\/system\/hr-ledger/)
  assert.match(flow, /人事台账 · 留痕/)
})

test('各员工管理页面挂载闭环导航并高亮当前环节', () => {
  for (const [active, source] of Object.entries(pages)) {
    assert.match(source, /EmployeeLifecycleFlow/, `${active} 页面需要引入闭环导航`)
    assert.match(source, new RegExp(`<EmployeeLifecycleFlow active="${active}"`), `${active} 页面需要高亮当前环节`)
  }
})
