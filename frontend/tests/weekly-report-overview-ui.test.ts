import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

import {
  availableWorkspaces,
  resolveActiveWorkspace,
  visibleWorkspaceItems,
  workspaceForPath,
} from '../src/navigation/workspaces.ts'

/**
 * 周报汇总页契约（2026-12-10，Task 11）。
 *
 * 口径：
 * 1. 路由 `/weekly-report-summary` **不在** `/leader/` 下 —— HR / 管理员与
 *    部门主管共用同一页；权限位 `weekly-report:summary:view`。
 * 2. 页面按部门一行：主管周报（交没交 / 汇报人 / 时间 / 详情）+ 员工周报
 *    （已交 x / 总 y，展开看已交报告与未交名单）。
 * 3. 汇总接口 `GET /v1/weekly-reports/overview`（前端路径不带 `/v1`）。
 */

const ROUTE_PATH = '/weekly-report-summary'
const PERMISSION = 'weekly-report:summary:view'

const router = readFileSync(
  fileURLToPath(new URL('../src/router/index.ts', import.meta.url)),
  'utf8',
)
const workspaces = readFileSync(
  fileURLToPath(new URL('../src/navigation/workspaces.ts', import.meta.url)),
  'utf8',
)
const api = readFileSync(
  fileURLToPath(new URL('../src/api/weeklyReport.ts', import.meta.url)),
  'utf8',
)
const viewPath = fileURLToPath(
  new URL('../src/views/leader/WeeklyReportOverview.vue', import.meta.url),
)
const authPy = readFileSync(
  fileURLToPath(new URL('../../backend/app/routes/auth.py', import.meta.url)),
  'utf8',
)

// ─────────────────────────────────────────────────────────────
// 1. 路由：路径 + 权限
// ─────────────────────────────────────────────────────────────

test('overview route requires weekly-report:summary:view', () => {
  assert.match(
    router,
    /import WeeklyReportOverview from '@\/views\/leader\/WeeklyReportOverview\.vue'/,
    'router 必须静态 import 周报汇总页面',
  )
  assert.match(
    router,
    new RegExp(
      `withAppShell\\('${ROUTE_PATH}',\\s*WeeklyReportOverview,\\s*\\{\\s*permission:\\s*'${PERMISSION}'\\s*\\}\\)`,
    ),
    `汇总路由必须是 ${ROUTE_PATH}，并使用 ${PERMISSION} 权限`,
  )
  // 汇总页不在 /leader/ 下：HR 与主管共用
  assert.doesNotMatch(router, /'\/leader\/weekly-report-summary'/)
})

// ─────────────────────────────────────────────────────────────
// 2. 主管 / 系统（HR、管理员）两个工作区都要有「周报汇总」入口
// ─────────────────────────────────────────────────────────────

test('leader and system workspaces expose 周报汇总 menu item', () => {
  const leaderPermissions = ['leader:workbench:view', PERMISSION]
  const leader = availableWorkspaces(leaderPermissions).find((item) => item.id === 'leader')
  assert.ok(leader, '主管应能看到直属领导端')
  assert.ok(
    visibleWorkspaceItems(leader, leaderPermissions).some(
      (item) => item.label === '周报汇总' && item.path === ROUTE_PATH,
    ),
    '直属领导端必须有「周报汇总」入口',
  )
  assert.ok(
    !visibleWorkspaceItems(leader, ['leader:workbench:view']).some(
      (item) => item.path === ROUTE_PATH,
    ),
    `没有 ${PERMISSION} 权限时主管端不应显示汇总入口`,
  )

  const systemPermissions = ['system:dashboard:view', PERMISSION]
  const system = availableWorkspaces(systemPermissions).find((item) => item.id === 'system')
  assert.ok(system, 'HR / 管理员应能看到系统管理端')
  assert.ok(
    visibleWorkspaceItems(system, systemPermissions).some(
      (item) => item.label === '周报汇总' && item.path === ROUTE_PATH,
    ),
    '系统管理端必须有「周报汇总」入口',
  )
  assert.ok(
    !visibleWorkspaceItems(system, ['system:dashboard:view']).some(
      (item) => item.path === ROUTE_PATH,
    ),
    `没有 ${PERMISSION} 权限时系统端不应显示汇总入口`,
  )

  // 源码里两处菜单都必须绑定汇总权限，防止被改成提交权限位
  const itemPattern = new RegExp(
    `label:\\s*'周报汇总',\\s*path:\\s*'${ROUTE_PATH}',[^}]*permission:\\s*'${PERMISSION}'`,
  )
  assert.match(workspaces, itemPattern)
  assert.equal(
    (workspaces.match(new RegExp(`path:\\s*'${ROUTE_PATH}'`, 'g')) ?? []).length,
    2,
    '「周报汇总」必须同时出现在主管端与系统端菜单',
  )
})

// ─────────────────────────────────────────────────────────────
// 3. API 封装：/weekly-reports/overview，无 /v1 前缀
// ─────────────────────────────────────────────────────────────

test('overview api calls /weekly-reports/overview', () => {
  assert.doesNotMatch(api, /['"`]\/v1\//, 'API 路径不能带 /v1 前缀')
  assert.match(api, /getOverview:/)
  assert.match(api, /\/weekly-reports\/overview/)
  assert.match(api, /WeeklyReportOverviewResponse/)
  assert.match(api, /params: weekKey \? \{ weekKey \} : undefined/)
})

// ─────────────────────────────────────────────────────────────
// 4. 页面：两栏 + 展开名单 + 空/错误态
// ─────────────────────────────────────────────────────────────

test('overview renders leader and employee columns', () => {
  assert.equal(existsSync(viewPath), true, 'WeeklyReportOverview.vue 必须存在')
  const view = readFileSync(viewPath, 'utf8')
  assert.doesNotMatch(view, /\bTODO\b|\bFIXME\b|占位/, '页面不能留 TODO / 占位实现')

  assert.match(view, /周报汇总/)
  assert.match(view, /weekKey/)
  assert.match(view, /buildWeekOptions|normalizeWeekKey/)

  // 两栏：主管周报 / 员工周报
  assert.match(view, /主管周报/)
  assert.match(view, /员工周报/)
  assert.match(view, /leaderReport/)
  assert.match(view, /employeeReports/)
  assert.match(view, /reporterName/)
  assert.match(view, /submittedAt/)
  assert.match(view, /reportId/)
  // 员工已交 x / 总 y，展开看报告与未交名单
  assert.match(view, /\.submitted\b/)
  assert.match(view, /\.total\b/)
  assert.match(view, /pendingEmployees/)
  assert.match(view, /已交/)
  assert.match(view, /未交/)
  // 失败 / 空数据
  assert.match(view, /el-alert/)
  assert.match(view, /el-empty/)
  assert.match(view, /loadError/)
  // 报告链接走详情
  assert.match(view, /getReport/)

  // 展开区必须真的渲染 pendingEmployees，而不是只把字段名留在类型里
  const expandBlock = view.slice(
    view.indexOf('type="expand"'),
    view.indexOf('</el-table-column>', view.indexOf('type="expand"')),
  )
  assert.ok(expandBlock.length > 0, '页面必须有展开列')
  assert.match(expandBlock, /pendingEmployees/, '未交名单必须在展开区渲染')
  assert.match(expandBlock, /pending\b/, '展开区必须展示未交人数')

  // 后端 reports 含草稿 ⇒ 已交列表必须按 SUBMITTED 过滤
  assert.match(
    view,
    /function submittedReports[\s\S]*?status === 'SUBMITTED'/,
    'submittedReports 必须只保留 status === SUBMITTED 的报告',
  )
})

// ─────────────────────────────────────────────────────────────
// 4b. 详情加载失败不能影响整页汇总
// ─────────────────────────────────────────────────────────────

test('detail load failure does not wipe the overview table', () => {
  const view = readFileSync(viewPath, 'utf8')
  const start = view.indexOf('async function openReport')
  assert.notEqual(start, -1, '页面必须有 openReport')
  const end = view.indexOf('\nonMounted', start)
  assert.notEqual(end, -1, 'openReport 之后应有 onMounted')
  const openReportBlock = view.slice(start, end)

  assert.match(openReportBlock, /detailError/, '详情失败必须写独立的 detailError')
  assert.doesNotMatch(
    openReportBlock,
    /loadError/,
    '详情失败不能写页面级 loadError，否则一张报告 403 会把整张汇总表隐藏',
  )
  assert.match(view, /v-if="detailError"/, '详情弹层必须渲染 detailError 提示')
})

// ─────────────────────────────────────────────────────────────
// 4c. 共享路径的工作区归属
// ─────────────────────────────────────────────────────────────

test('weekly-report-summary resolves to the authorized workspace', () => {
  assert.ok(
    workspaceForPath(ROUTE_PATH),
    'workspaceForPath 必须能识别 /weekly-report-summary（刷新/深链不落到第一个工作区）',
  )

  const leaderPermissions = ['leader:workbench:view', PERMISSION]
  const leader = resolveActiveWorkspace(
    ROUTE_PATH,
    [],
    availableWorkspaces(leaderPermissions),
  )
  assert.equal(leader?.id, 'leader', '主管打开汇总页必须留在直属领导端')

  const systemPermissions = ['system:dashboard:view', PERMISSION]
  const system = resolveActiveWorkspace(
    ROUTE_PATH,
    [],
    availableWorkspaces(systemPermissions),
  )
  assert.equal(system?.id, 'system', 'HR / 管理员打开汇总页必须留在系统管理端')
})

// ─────────────────────────────────────────────────────────────
// 5. 角色 UI 权限：主管 / HR / 管理员都有汇总权限
// ─────────────────────────────────────────────────────────────

test('department_leader, hr and admin roles grant weekly-report:summary:view', () => {
  const anchor = authPy.indexOf('ROLE_UI_PERMISSIONS')
  assert.notEqual(anchor, -1, 'auth.py 必须有 ROLE_UI_PERMISSIONS')
  const roleBlock = authPy.slice(anchor, anchor + 5000)
  for (const role of ['department_leader', 'hr', 'admin']) {
    const match = roleBlock.match(new RegExp(`"${role}":\\s*\\[([\\s\\S]*?)\\]`))
    assert.ok(match, `ROLE_UI_PERMISSIONS 必须有 ${role} 角色`)
    assert.match(
      match[1],
      new RegExp(`"${PERMISSION.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}"`),
      `${role} 角色必须包含 ${PERMISSION}`,
    )
  }
})
