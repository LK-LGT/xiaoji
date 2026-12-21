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
]

test('系统端「员工管理」收起为分组菜单，按顺序包含五个子菜单', () => {
  const system = availableWorkspaces(HR_PERMISSIONS)[0]
  assert.ok(system)

  const entries = visibleWorkspaceEntries(system, HR_PERMISSIONS)
  const group = entries.find((entry) => entry.label === '员工管理')
  assert.ok(group, '系统端应存在「员工管理」分组')
  assert.deepEqual(
    group.children?.map((child) => [child.label, child.path]),
    [
      ['员工花名册', '/system/employees'],
      ['增员需求', '/system/headcount-requests'],
      ['入职办理', '/system/employee-register'],
      ['转正/调动', '/system/employee-transfers'],
      ['离职管理', '/system/employee-offboarding'],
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
    ['员工花名册', '转正/调动', '离职管理'],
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
  assert.equal(resolveBreadcrumbNavigation({ path: '/system/employee-register' }).title, '入职办理')
  assert.equal(resolveBreadcrumbNavigation({ path: '/system/employee-transfers' }).title, '转正/调动')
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
  assert.equal(entries[0].label, '管理工作台')
  assert.equal(entries[0].path, '/system/dashboard')

  const groups = entries.slice(1)
  assert.deepEqual(
    groups.map((group) => [group.label, group.path, group.children?.map((child) => child.label)]),
    [
      ['员工管理', '', ['员工花名册', '增员需求', '入职办理', '转正/调动', '离职管理']],
      ['考勤与同步', '', ['考勤管理', '考勤同步', '飞书同步', '工作日规则']],
      ['绩效与周报', '', ['考核方案管理', '绩效分析', '周报维度设置', '周报汇总']],
      ['组织管理', '', ['部门/项目组', '部门功能板块']],
      ['系统管理', '', ['AI 配置', '企业知识', '网盘校验', '审计日志']],
    ],
  )

  const paths = visibleWorkspaceItems(system, allPermissions).map((item) => item.path)
  assert.deepEqual(new Set(paths), new Set([
    '/system/dashboard',
    '/system/employees',
    '/system/headcount-requests',
    '/system/employee-register',
    '/system/employee-transfers',
    '/system/employee-offboarding',
    '/system/attendance-management',
    '/system/attendance-sync',
    '/system/feishu-sync',
    '/system/workday-rules',
    '/system/performance-schemes',
    '/system/performance-analytics',
    '/system/weekly-report-settings',
    '/weekly-report-summary',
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
