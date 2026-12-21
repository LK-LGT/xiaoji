import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const read = (path: string) =>
  readFileSync(fileURLToPath(new URL(path, import.meta.url)), 'utf8')

const view = read('../src/views/system/HrLedger.vue')
const api = read('../src/api/hrLedger.ts')
const router = read('../src/router/index.ts')
const authPy = read('../../backend/app/routes/auth.py')
const menu = read('../src/navigation/workspaces.ts')

test('人事台账 API 与后端路由对齐', () => {
  assert.match(api, /getHrLedgerTables/)
  assert.match(api, /\/hr-ledger\/tables/)
  assert.match(api, /\/hr-ledger\/tables\/\$\{tableId\}/)
  assert.match(api, /\/hr-ledger\/sync/)
  assert.match(api, /timeout: 120000/)
})

test('人事台账页面按数据表页签展示、支持搜索分页与手动同步', () => {
  assert.match(view, /el-tabs/)
  assert.match(view, /el-tab-pane/)
  assert.match(view, /v-for="col in columns"/)
  assert.match(view, /row\.fields\[col\]/)
  assert.match(view, /getHrLedgerTable\(activeTableId\.value/)
  assert.match(view, /el-pagination/)
  assert.match(view, /syncHrLedger/)
  assert.match(view, /lastError/)
  assert.match(view, /身份证号、银行卡号已脱敏展示/)
})

test('转正/离职/招聘需求三张申请类台账支持按状态筛选', () => {
  assert.match(view, /statusOptions/)
  assert.match(view, /v-model="status"/)
  assert.match(view, /placeholder="全部状态"/)
  assert.match(view, /el-option v-for="item in statusOptions"/)
  assert.match(view, /status: status\.value \|\| undefined/)
  assert.match(view, /status\.value = ''/)
  assert.match(api, /statusOptions: string\[\]/)
  const route = read('../../backend/app/routes/v1/hr_ledger.py')
  const sync = read('../../backend/app/services/hr_ledger_sync.py')
  for (const tableId of ['tblU0LEJtUNzx3Rz', 'tblVFVdJqkOwXli8', 'tbl5rTyguQ6HCbGs']) {
    assert.match(sync, new RegExp(tableId))
  }
  for (const option of ['审批中', '已通过', '已拒绝', '已撤销', '已删除', '已终止', '超时关闭']) {
    assert.match(sync, new RegExp(option))
  }
  assert.match(route, /status: str \| None = Query/)
  assert.match(route, /STATUS_FILTER_FIELD/)
})

test('人事台账仅 HR / 管理员可访问，并挂载系统端菜单与路由', () => {
  assert.match(router, /import HrLedger from '@\/views\/system\/HrLedger\.vue'/)
  assert.match(router, /\/system\/hr-ledger', HrLedger, \{ permission: 'system:hr-ledger:view' \}/)
  assert.match(menu, /label: '人事台账', path: '\/system\/hr-ledger'/)
  assert.match(menu, /permission: 'system:hr-ledger:view'/)
  const employeeBlock = authPy.slice(authPy.indexOf('"employee": ['), authPy.indexOf('"hr": ['))
  const hrBlock = authPy.slice(authPy.indexOf('"hr": ['), authPy.indexOf('"admin": ['))
  const adminBlock = authPy.slice(authPy.indexOf('"admin": ['))
  assert.match(hrBlock, /system:hr-ledger:view/)
  assert.match(adminBlock, /system:hr-ledger:view/)
  assert.equal(employeeBlock.includes('system:hr-ledger:view'), false)
})
