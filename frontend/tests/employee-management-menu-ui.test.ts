import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import {
  availableWorkspaces,
  canAccessPath,
  visibleWorkspaceEntries,
  visibleWorkspaceItems,
} from '../src/navigation/workspaces.ts'
import { resolveBreadcrumbNavigation } from '../src/navigation/breadcrumbs.ts'
import { roleLabel } from '../src/views/profile/profilePresentation.ts'

const employeeManagement = readFileSync(
  fileURLToPath(new URL('../src/views/system/EmployeeManagement.vue', import.meta.url)),
  'utf8',
)

const appShell = readFileSync(
  fileURLToPath(new URL('../src/components/AppShell.vue', import.meta.url)),
  'utf8',
)
const router = readFileSync(
  fileURLToPath(new URL('../src/router/index.ts', import.meta.url)),
  'utf8',
)

const HR_PERMISSIONS = [
  'system:dashboard:view',
  'system:employee:view',
  'system:employee:register',
  'system:headcount-request:view',
  'system:hr-ledger:view',
]

test('系统端「员工管理」收起为分组菜单，按顺序包含六个子菜单', () => {
  const system = availableWorkspaces(HR_PERMISSIONS)[0]
  assert.ok(system)

  const entries = visibleWorkspaceEntries(system, HR_PERMISSIONS)
  const group = entries.find((entry) => entry.label === '员工管理')
  assert.ok(group, '系统端应存在「员工管理」分组')
  assert.deepEqual(
    group.children?.map((child) => [child.label, child.path]),
    [
      ['增员需求', '/system/headcount-requests'],
      ['入职办理', '/system/employee-register'],
      ['转正/调岗', '/system/employee-transfers'],
      ['离职管理', '/system/employee-offboarding'],
      ['员工花名册', '/system/employees'],
      ['人事台账', '/system/hr-ledger'],
    ],
  )
  assert.equal(
    entries.some((entry) => entry.path === '/system/employees'),
    false,
    '员工管理相关入口不再平铺在顶层',
  )
  assert.equal(
    entries.some((entry) => entry.path === '/system/headcount-requests'),
    false,
    '增员需求应位于员工管理分组下',
  )
})

test('分组内子菜单按权限过滤，无任何可见子项时隐藏分组', () => {
  const system = availableWorkspaces(HR_PERMISSIONS)[0]
  assert.ok(system)

  const onlyDirectory = visibleWorkspaceEntries(system, ['system:employee:view'])
  const group = onlyDirectory.find((entry) => entry.label === '员工管理')
  assert.ok(group)
  assert.deepEqual(
    group.children?.map((child) => child.label),
    ['转正/调岗', '离职管理', '员工花名册'],
  )

  const noEmployeePermission = visibleWorkspaceEntries(system, ['system:dashboard:view'])
  assert.equal(noEmployeePermission.some((entry) => entry.label === '员工管理'), false)
  assert.equal(
    visibleWorkspaceItems(system, HR_PERMISSIONS).some((item) => item.path === '/system/headcount-requests'),
    true,
    '扁平菜单项仍包含分组内的可见子项',
  )
})

test('分组子菜单路由可被访问守卫和面包屑识别', () => {
  assert.equal(canAccessPath('/system/employee-transfers'), true)
  assert.equal(resolveBreadcrumbNavigation({ path: '/system/employees' }).title, '员工花名册')
  assert.equal(resolveBreadcrumbNavigation({ path: '/system/headcount-requests' }).title, '增员需求')
  assert.equal(resolveBreadcrumbNavigation({ path: '/system/hr-ledger' }).title, '人事台账')
  assert.equal(resolveBreadcrumbNavigation({ path: '/system/employee-register' }).title, '入职办理')
  assert.equal(resolveBreadcrumbNavigation({ path: '/system/employee-transfers' }).title, '转正/调岗')
  assert.equal(resolveBreadcrumbNavigation({ path: '/system/employee-offboarding' }).title, '离职管理')
  assert.match(router, /import EmployeeTransfers from '@\/views\/system\/EmployeeTransfers\.vue'/)
  assert.match(router, /import EmployeeOffboarding from '@\/views\/system\/EmployeeOffboarding\.vue'/)
  assert.match(router, /\/system\/employee-transfers', EmployeeTransfers, \{ permission: 'system:employee:view' \}/)
  assert.match(router, /\/system\/employee-offboarding', EmployeeOffboarding, \{ permission: 'system:employee:view' \}/)
})

test('侧边栏渲染嵌套分组标题与缩进子菜单', () => {
  assert.match(appShell, /visibleWorkspaceEntries/)
  assert.match(appShell, /nav-group--sub/)
  assert.match(appShell, /nav-link--sub/)
  assert.match(appShell, /item\.children\?\.length/)
})

test('员工花名册角色列使用中文角色标签', () => {
  assert.match(employeeManagement, /import \{ roleLabel \} from '@\/views\/profile\/profilePresentation'/)
  assert.match(employeeManagement, /roleLabel\(name\)/)
  assert.equal(roleLabel('employee'), '员工')
  assert.equal(roleLabel('manager'), '主管')
  assert.equal(roleLabel('department_leader'), '部门负责人')
})

test('系统管理端菜单按业务分组收纳，不再大量平铺', () => {
  const allPermissions = [
    'system:dashboard:view',
    'performance:schemes:manage',
    'system:employee:view',
    'system:headcount-request:view',
    'system:hr-ledger:view',
    'system:employee:register',
    'system:org:view',
    'system:department-module:manage',
    'system:weekly-report:manage',
    'weekly-report:summary:view',
    'system:workday:view',
    'system:audit:view',
    'system:knowledge:view',
    'system:feishu-sync:manage',
    'system:attendance-management:view',
    'system:pan-verification:manage',
  ]
  const system = availableWorkspaces(allPermissions).find((workspace) => workspace.id === 'system')
  assert.ok(system)

  const entries = visibleWorkspaceEntries(system, allPermissions)
  assert.equal(entries[0].label, '工作台首页')
  assert.equal(entries[0].path, '/system/dashboard')
  assert.equal(entries[1].label, '今日待办')
  assert.equal(entries[1].path, '/system/todo')

  assert.deepEqual(
    entries.map((entry) => [entry.label, entry.path, entry.children?.map((child) => child.label)]),
    [
      ['工作台首页', '/system/dashboard', undefined],
      ['今日待办', '/system/todo', undefined],
      ['统计分析', '', ['数据看板', '星座分布', '性格测试', '部门人数分布', '在职状态统计']],
      ['人事日历', '/system/hr-calendar', undefined],
      ['员工管理', '', ['增员需求', '入职办理', '转正/调岗', '离职管理', '员工花名册', '人事台账']],
      ['考勤与同步', '', ['考勤管理', '考勤设置', '考勤同步', '飞书同步', '工作日规则']],
      ['学历资质', '', ['学历档案', '学历智能识别', '学历验证']],
      ['薪酬绩效', '', ['薪酬管理', '绩效管理', '考核方案管理', '绩效分析', '周报维度设置', '周报汇总', 'OKR']],
      ['行政事务', '', ['审批中心', '社保公积金']],
      ['组织管理', '', ['部门/项目组', '部门功能板块']],
      ['系统管理', '', ['AI 配置', '企业知识', '网盘校验', '审计日志']],
    ],
  )

  const paths = visibleWorkspaceItems(system, allPermissions).map((item) => item.path)
  assert.deepEqual(new Set(paths), new Set([
    '/system/dashboard',
    '/system/todo',
    '/system/analytics/dashboard',
    '/system/analytics/constellations',
    '/system/analytics/personality',
    '/system/analytics/departments',
    '/system/analytics/employment-status',
    '/system/hr-calendar',
    '/system/employees',
    '/system/headcount-requests',
    '/system/hr-ledger',
    '/system/employee-register',
    '/system/employee-transfers',
    '/system/employee-offboarding',
    '/system/attendance-management',
    '/system/attendance-settings',
    '/system/attendance-sync',
    '/system/feishu-sync',
    '/system/workday-rules',
    '/system/education/records',
    '/system/education/ocr',
    '/system/education/verification',
    '/system/compensation/salary',
    '/system/performance-management',
    '/system/performance-schemes',
    '/system/performance-analytics',
    '/system/weekly-report-settings',
    '/weekly-report-summary',
    '/system/okr',
    '/system/approval-center',
    '/system/social-insurance',
    '/system/orgs',
    '/system/department-modules',
    '/system/ai',
    '/system/knowledge',
    '/system/pan-verification',
    '/system/audits',
  ]))
  const scheme = visibleWorkspaceItems(system, allPermissions).find((item) => item.path === '/system/performance-schemes')
  assert.ok(scheme?.icon, '「考核方案管理」也应有图标，避免行首错位')
})

test('新增人事菜单均有路由与面包屑标题', () => {
  assert.equal(resolveBreadcrumbNavigation({ path: '/system/todo' }).title, '今日待办')
  assert.equal(resolveBreadcrumbNavigation({ path: '/system/approval-center' }).title, '审批中心')
  assert.equal(resolveBreadcrumbNavigation({ path: '/system/education/records' }).title, '学历档案')
  assert.equal(resolveBreadcrumbNavigation({ path: '/system/compensation/salary' }).title, '薪酬管理')
  assert.equal(resolveBreadcrumbNavigation({ path: '/system/performance-management' }).title, '绩效管理')
  assert.match(router, /\/system\/todo', TodayTodo, \{ permission: 'system:dashboard:view' \}/)
  assert.match(router, /\/system\/approval-center', ApprovalCenter, \{ permission: 'system:dashboard:view' \}/)
  assert.match(router, /\/system\/performance-management', PerformanceManagement, \{ permission: 'system:dashboard:view' \}/)
})
