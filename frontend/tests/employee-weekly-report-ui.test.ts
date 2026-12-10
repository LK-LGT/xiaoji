import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

import {
  availableWorkspaces,
  visibleWorkspaceItems,
  workspaceForPath,
} from '../src/navigation/workspaces.ts'

/**
 * 员工端周报页面契约（2026-12-10，Task 10）。
 *
 * ⚠️ **路由路径固定为 `/employee/weekly-reports`**
 * 飞书提醒卡片的「去网页填写」链接（`backend/app/services/weekly_report_reminder.py`）
 * 直接拼这个路径 —— 改名会让员工从提醒卡片点进去 404。
 *
 * ⚠️ 员工周报与主管周报的权限位不同：
 * 员工端 `weekly-report:employee:submit`，主管端 `weekly-report:submit`。
 */

const ROUTE_PATH = '/employee/weekly-reports'
const PERMISSION = 'weekly-report:employee:submit'

const router = readFileSync(
  fileURLToPath(new URL('../src/router/index.ts', import.meta.url)),
  'utf8',
)
const workspaces = readFileSync(
  fileURLToPath(new URL('../src/navigation/workspaces.ts', import.meta.url)),
  'utf8',
)
const api = readFileSync(
  fileURLToPath(new URL('../src/api/employeeWeeklyReport.ts', import.meta.url)),
  'utf8',
)
const viewPath = fileURLToPath(
  new URL('../src/views/employee/EmployeeWeeklyReports.vue', import.meta.url),
)
const view = readFileSync(viewPath, 'utf8')
const formUtils = readFileSync(
  fileURLToPath(new URL('../src/views/weeklyReportForm.ts', import.meta.url)),
  'utf8',
)
const leaderView = readFileSync(
  fileURLToPath(new URL('../src/views/leader/WeeklyReport.vue', import.meta.url)),
  'utf8',
)
const metricTable = readFileSync(
  fileURLToPath(new URL('../src/views/WeeklyReportMetricTable.vue', import.meta.url)),
  'utf8',
)
const authPy = readFileSync(
  fileURLToPath(new URL('../../backend/app/routes/auth.py', import.meta.url)),
  'utf8',
)

// ─────────────────────────────────────────────────────────────
// 1. 路由：路径 + 权限
// ─────────────────────────────────────────────────────────────

test('employee weekly report route uses employee permission', () => {
  assert.match(
    router,
    /import EmployeeWeeklyReports from '@\/views\/employee\/EmployeeWeeklyReports\.vue'/,
    'router 必须静态 import 员工周报页面',
  )
  assert.match(
    router,
    new RegExp(
      `withAppShell\\('${ROUTE_PATH}',\\s*EmployeeWeeklyReports,\\s*\\{\\s*permission:\\s*'${PERMISSION}'\\s*\\}\\)`,
    ),
    `员工周报路由必须是 ${ROUTE_PATH}，并使用 ${PERMISSION} 权限`,
  )
})

// ─────────────────────────────────────────────────────────────
// 2. 员工工作区菜单入口
// ─────────────────────────────────────────────────────────────

test('employee workspace exposes 周报 menu item', () => {
  const permissions = ['dashboard:view', PERMISSION]
  const employee = availableWorkspaces(permissions).find((item) => item.id === 'employee')
  assert.ok(employee, '员工应能看到员工工作台')

  assert.ok(
    visibleWorkspaceItems(employee, permissions).some(
      (item) => item.label === '周报' && item.path === ROUTE_PATH,
    ),
    '员工工作台必须有「周报」入口',
  )
  // 没有员工周报权限的人（例如纯其他角色）不应看到入口
  assert.ok(
    !visibleWorkspaceItems(employee, ['dashboard:view']).some(
      (item) => item.path === ROUTE_PATH,
    ),
    `没有 ${PERMISSION} 权限时不应显示周报入口`,
  )
  // 路径归属必须是员工工作区，否则侧边栏会跳到别的层级
  assert.equal(workspaceForPath(ROUTE_PATH)?.id, 'employee')
  // 源码里明确「周报」入口权限，防止被改成主管权限位
  assert.match(
    workspaces,
    new RegExp(`label:\\s*'周报',\\s*path:\\s*'${ROUTE_PATH}',[^}]*permission:\\s*'${PERMISSION}'`),
  )
})

// ─────────────────────────────────────────────────────────────
// 3. API 封装：员工命名空间、无 /v1 前缀
// ─────────────────────────────────────────────────────────────

test('employee weekly api uses /employee/weekly-reports paths and no /v1 prefix', () => {
  // ⚠️ 前端路径**不带 `/v1`** —— vite 代理会 rewrite 到后端 `/v1`
  assert.doesNotMatch(api, /['"`]\/v1\//, 'API 路径不能带 /v1 前缀')
  assert.match(api, /\/employee\/weekly-reports\/my/, '必须使用 /employee/weekly-reports/my')
  assert.match(api, /\/employee\/weekly-reports\/history/, '必须有历史列表端点')
  assert.match(api, /\/employee\/weekly-reports\/\$\{/, '详情端点必须带 report id')
  assert.match(api, /getMy:/)
  assert.match(api, /saveMy:/)
  assert.match(api, /history:/)
  assert.match(api, /getReport:/)
})

// ─────────────────────────────────────────────────────────────
// 4. 页面文件存在且具备完整功能（不是占位页）
// ─────────────────────────────────────────────────────────────

test('employee weekly report page exists and implements the full flow', () => {
  assert.equal(existsSync(viewPath), true, 'EmployeeWeeklyReports.vue 必须存在')
  assert.doesNotMatch(view, /\bTODO\b|\bFIXME\b|占位/, '页面不能留 TODO / 占位实现')

  // 页面能力：周次选择、二选一、草稿/提交、未发布提示、历史列表、只读
  assert.match(view, /weekKey/)
  assert.match(view, /formType/)
  assert.match(view, /保存草稿/)
  assert.match(view, /提交周报/)
  assert.match(view, /config\.published === false/)
  assert.match(view, /metric_table/)
  assert.match(view, /employeeWeeklyReportApi/)
  assert.match(view, /history/)
  assert.match(view, /readonly/)
  // 飞书提醒深链：?weekKey=YYYY-Www 必须作为首屏周次
  assert.match(view, /route\.query\.weekKey/)
  // getMy 403 等错误要保留错误态，不能留一个可点但必失败的提交按钮
  assert.match(view, /loadError/)
})

// ─────────────────────────────────────────────────────────────
// 4b. 主管端 / 员工端共用表单逻辑（防止再次复制粘贴）
// ─────────────────────────────────────────────────────────────

test('leader and employee pages share form helpers and metric/item tables', () => {
  for (const page of [view, leaderView]) {
    assert.match(page, /from '\.\.\/weeklyReportForm'/, '两端都必须使用共享表单逻辑')
    assert.match(page, /WeeklyReportMetricTable/, '指标表必须复用共享组件')
    assert.match(page, /WeeklyReportItemTable/, '工作事项表必须复用共享组件')
  }

  // 后端指标 id 恒为 0：有效与否只能看 active，绝不能按 id 过滤。
  assert.doesNotMatch(view, /row\.id > 0/, '员工端不能用 id > 0 过滤指标')
  assert.match(formUtils, /row\.active !== false/, '共享逻辑必须按 active 判断指标有效性')
  assert.match(formUtils, /filter\(isActiveMetricRow\)/, 'payload 必须复用有效指标过滤')
  assert.match(metricTable, /已下线/, '已停用指标必须标「已下线」且禁用输入')
  assert.match(metricTable, /readonly \|\| row\.active === false/)
  // 历史详情兜底与当前编辑区一致（fields 为空时回退 textSections）
  assert.match(formUtils, /config\.textSections/, '共享字段兜底必须包含 textSections')

  // 汇总页 / 提醒深链 ?weekKey=YYYY-Www：主管端也必须作为首屏周次
  assert.match(leaderView, /import \{ useRoute \} from 'vue-router'/)
  assert.match(
    leaderView,
    /normalizeWeekKey\(route\.query\.weekKey\)/,
    '主管端首屏周次必须读取 route.query.weekKey 并归一化',
  )
})

// ─────────────────────────────────────────────────────────────
// 5. 员工角色 UI 权限
// ─────────────────────────────────────────────────────────────

test('employee role grants weekly-report:employee:submit ui permission', () => {
  const anchor = authPy.indexOf('ROLE_UI_PERMISSIONS')
  assert.notEqual(anchor, -1, 'auth.py 必须有 ROLE_UI_PERMISSIONS')
  const roleBlock = authPy.slice(anchor, anchor + 4000)
  const employeeMatch = roleBlock.match(/"employee":\s*\[([\s\S]*?)\]/)
  assert.ok(employeeMatch, 'ROLE_UI_PERMISSIONS 必须有 employee 角色')
  assert.match(
    employeeMatch[1],
    new RegExp(`"${PERMISSION.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}"`),
    `employee 角色必须包含 ${PERMISSION}`,
  )
})
