import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

import {
  availableWorkspaces,
  hasAnyPermission,
  resolveActiveWorkspace,
  visibleWorkspaceItems,
  workspaceForPath,
} from '../src/navigation/workspaces.ts'

/**
 * 员工周报模板页可达性（Task 12 fix round）。
 *
 * 部门负责人持有 `weekly-report:employee-template:manage`，但没有
 * `system:weekly-report:manage`。路由和侧边栏都必须对两种权限做「任一命中」，
 * 同时不能把员工 / 普通主管放进来。
 */

const ROUTE_PATH = '/system/weekly-report-settings'
const HR_PERMISSION = 'system:weekly-report:manage'
const LEADER_PERMISSION = 'weekly-report:employee-template:manage'
const ROUTE_PERMISSIONS = [HR_PERMISSION, LEADER_PERMISSION]

const router = readFileSync(
  fileURLToPath(new URL('../src/router/index.ts', import.meta.url)),
  'utf8',
)

test('weekly-report settings route accepts HR and department leader permissions', () => {
  assert.match(
    router,
    /withAppShell\(\s*'\/system\/weekly-report-settings',\s*WeeklyReportSettings,\s*\{\s*permissions:\s*\[\s*'system:weekly-report:manage',\s*'weekly-report:employee-template:manage',?\s*\]\s*,?\s*\}\s*\)/,
    '路由必须同时接受 HR 与部门负责人的模板维护权限',
  )
  assert.match(router, /to\.meta\.permissions/, '路由守卫必须支持 permissions 数组')
  assert.match(router, /hasAnyPermission\(permissions,/, '守卫必须使用任一命中语义')
})

test('any-of permission check keeps string compatibility and rejects non-owners', () => {
  assert.equal(hasAnyPermission([HR_PERMISSION], ROUTE_PERMISSIONS), true)
  assert.equal(hasAnyPermission([LEADER_PERMISSION], ROUTE_PERMISSIONS), true)
  assert.equal(hasAnyPermission(['*'], ROUTE_PERMISSIONS), true)

  assert.equal(hasAnyPermission(['dashboard:view'], ROUTE_PERMISSIONS), false, '员工不能进入')
  assert.equal(
    hasAnyPermission(['department:dashboard:view', 'leader:workbench:view'], ROUTE_PERMISSIONS),
    false,
    '普通主管不能维护员工模板',
  )

  // 旧的单字符串行为必须保持不变。
  assert.equal(hasAnyPermission([HR_PERMISSION], HR_PERMISSION), true)
  assert.equal(hasAnyPermission([LEADER_PERMISSION], HR_PERMISSION), false)
  assert.equal(hasAnyPermission([], undefined), true)
})

test('leader workspace exposes 员工周报模板 but employee workspace does not', () => {
  const leaderPermissions = ['leader:workbench:view', LEADER_PERMISSION]
  const leader = availableWorkspaces(leaderPermissions).find((item) => item.id === 'leader')
  assert.ok(leader)
  assert.ok(
    visibleWorkspaceItems(leader, leaderPermissions).some(
      (item) => item.label === '员工周报模板' && item.path === ROUTE_PATH,
    ),
    '直属领导端必须有「员工周报模板」入口',
  )
  assert.ok(
    !visibleWorkspaceItems(leader, ['leader:workbench:view']).some(
      (item) => item.path === ROUTE_PATH,
    ),
    '没有员工模板权限时不应显示入口',
  )

  const employee = availableWorkspaces(['dashboard:view']).find((item) => item.id === 'employee')
  assert.ok(employee)
  assert.ok(
    !visibleWorkspaceItems(employee, ['dashboard:view', LEADER_PERMISSION]).some(
      (item) => item.path === ROUTE_PATH,
    ),
    '员工工作区不应出现员工周报模板入口',
  )
})

test('shared settings path resolves to leader for leaders and system for HR', () => {
  // 纯前缀匹配仍会命中 system；工作区归属由菜单项 + 有权限的工作区决定。
  assert.equal(workspaceForPath(ROUTE_PATH)?.id, 'system')

  const leaderPermissions = ['leader:workbench:view', LEADER_PERMISSION]
  const leaderWorkspaces = availableWorkspaces(leaderPermissions)
  assert.equal(
    resolveActiveWorkspace(ROUTE_PATH, [], leaderWorkspaces, 'leader')?.id,
    'leader',
  )

  const hrPermissions = ['system:dashboard:view', HR_PERMISSION]
  const hrWorkspaces = availableWorkspaces(hrPermissions)
  assert.equal(resolveActiveWorkspace(ROUTE_PATH, [], hrWorkspaces)?.id, 'system')
})
