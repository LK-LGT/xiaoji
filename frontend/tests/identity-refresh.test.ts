import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { buildIdentitySignature, identityChanged } from '../src/utils/identityRefresh.ts'

const BASE = {
  roles: ['employee'],
  modules: ['pan'],
  permissions: ['dashboard:view'],
}

test('同一身份、不同下发顺序生成相同指纹', () => {
  const a = buildIdentitySignature({
    roles: ['employee', 'manager'],
    modules: ['pan', 'short_video'],
    permissions: ['dashboard:view', 'leader:workbench:view'],
  })
  const b = buildIdentitySignature({
    roles: ['manager', 'employee'],
    modules: ['short_video', 'pan'],
    permissions: ['leader:workbench:view', 'dashboard:view'],
  })
  assert.equal(a, b)
})

test('角色变化会改变指纹（员工 → 部门负责人）', () => {
  const before = buildIdentitySignature(BASE)
  const after = buildIdentitySignature({
    ...BASE,
    roles: ['employee', 'department_leader'],
    permissions: [...BASE.permissions, 'department:dashboard:view'],
  })
  assert.notEqual(before, after)
})

test('部门板块变化会改变指纹（调入短视频部门）', () => {
  const before = buildIdentitySignature(BASE)
  const after = buildIdentitySignature({ ...BASE, modules: ['pan', 'short_video'] })
  assert.notEqual(before, after)
})

test('权限变化会改变指纹（被授予直属领导端）', () => {
  const before = buildIdentitySignature(BASE)
  const after = buildIdentitySignature({
    ...BASE,
    permissions: [...BASE.permissions, 'leader:workbench:view'],
  })
  assert.notEqual(before, after)
})

test('姓名、岗位、部门名变化不影响指纹（不触发工作台提示）', () => {
  const before = buildIdentitySignature(BASE)
  const after = buildIdentitySignature({
    ...BASE,
    realName: '新的名字',
    position: '新的岗位',
    departmentName: '新的部门',
  })
  assert.equal(before, after)
})

test('缺少可选字段时不报错', () => {
  assert.equal(buildIdentitySignature({ roles: ['employee'] }), 'employee||')
  assert.equal(buildIdentitySignature(null), '')
  assert.equal(buildIdentitySignature(undefined), '')
})

test('首次加载或接口失败不误报身份变化', () => {
  assert.equal(identityChanged('', 'employee||'), false)
  assert.equal(identityChanged('employee||', ''), false)
  assert.equal(identityChanged('', ''), false)
  assert.equal(identityChanged('employee||', 'employee||'), false)
  assert.equal(identityChanged('employee||', 'employee,manager||'), true)
})

test('AppShell 恢复多工作台切换器并在窗口聚焦时检查身份', () => {
  const source = readFileSync(new URL('../src/components/AppShell.vue', import.meta.url), 'utf8')

  // ① 切换器不能再被 `false &&` 关掉 —— 否则身兼多角色的人仍无法进入另一个工作台。
  assert.doesNotMatch(source, /v-if="false && userWorkspaces/)
  assert.match(source, /v-if="userWorkspaces\.length > 1"/)

  // ② 聚焦 / 页面重新可见时重拉 /auth/me，并在指纹变化时提示。
  assert.match(source, /addEventListener\('focus', handleWindowFocus\)/)
  assert.match(source, /addEventListener\('visibilitychange', handleVisibilityChange\)/)
  assert.match(source, /removeEventListener\('focus', handleWindowFocus\)/)
  assert.match(source, /removeEventListener\('visibilitychange', handleVisibilityChange\)/)
  assert.match(source, /buildIdentitySignature\(authStore\.user\)/)
  assert.match(source, /identityChanged\(previous, next\)/)
  assert.match(source, /ElNotification/)
})
