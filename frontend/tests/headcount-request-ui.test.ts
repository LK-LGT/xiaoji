import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const view = readFileSync(
  fileURLToPath(new URL('../src/views/system/HeadcountRequests.vue', import.meta.url)),
  'utf8',
)
const api = readFileSync(
  fileURLToPath(new URL('../src/api/headcount.ts', import.meta.url)),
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
const breadcrumbs = readFileSync(
  fileURLToPath(new URL('../src/navigation/breadcrumbs.ts', import.meta.url)),
  'utf8',
)

test('仅系统管理端菜单新增「增员需求」入口，部门端不显示', () => {
  assert.match(workspaces, /label: '增员需求', path: '\/system\/headcount-requests'/)
  assert.match(workspaces, /permission: 'system:headcount-request:view'/)
  assert.doesNotMatch(workspaces, /department\/headcount-requests/)
  assert.doesNotMatch(workspaces, /department:headcount-request/)
  assert.match(breadcrumbs, /'\/system\/headcount-requests': '增员需求'/)
  assert.doesNotMatch(breadcrumbs, /department\/headcount-requests/)
})

test('路由仅挂载系统管理端增员需求页面并做 HR / 管理员权限守卫', () => {
  assert.match(router, /import HeadcountRequests from '@\/views\/system\/HeadcountRequests.vue'/)
  assert.match(router, /\/system\/headcount-requests', HeadcountRequests, \{ permission: 'system:headcount-request:view' \}/)
  assert.doesNotMatch(router, /department\/headcount-requests/)
})

test('前端 API 对接增员需求列表、创建、审批、驳回与撤销接口', () => {
  assert.match(api, /'\/headcount-requests\/options'/)
  assert.match(api, /'\/headcount-requests'/)
  assert.match(api, /\/headcount-requests\/\$\{id\}\/approve/)
  assert.match(api, /\/headcount-requests\/\$\{id\}\/reject/)
  assert.match(api, /\/headcount-requests\/\$\{id\}\/cancel/)
  for (const name of [
    'getHeadcountRequestOptions',
    'listHeadcountRequests',
    'createHeadcountRequest',
    'approveHeadcountRequest',
    'rejectHeadcountRequest',
    'cancelHeadcountRequest',
  ]) {
    assert.match(api, new RegExp(`export const ${name}`))
  }
})

test('页面包含申请表单、需求列表、状态展示与审批流转', () => {
  for (const text of [
    '增员需求',
    '新建增员需求',
    '申请部门',
    '增员岗位',
    '增员人数',
    '增员原因',
    '任职要求',
    '期望到岗',
    '紧急程度',
    '待审批',
    '已通过',
    '已驳回',
    '已撤销',
    '审批流程',
    '审批通过',
    '驳回',
    '撤销申请',
  ]) {
    assert.match(view, new RegExp(text))
  }
  assert.match(view, /el-table/)
  assert.match(view, /el-dialog/)
  assert.match(view, /el-drawer/)
  assert.match(view, /el-timeline/)
  assert.match(view, /el-pagination/)
  assert.match(view, /createHeadcountRequest/)
  assert.match(view, /approveHeadcountRequest/)
  assert.match(view, /rejectHeadcountRequest/)
  assert.match(view, /cancelHeadcountRequest/)
})
