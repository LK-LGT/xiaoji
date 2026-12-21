import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const read = (path: string) =>
  readFileSync(fileURLToPath(new URL(path, import.meta.url)), 'utf8')

const api = read('../src/api/hrLedger.ts')
const view = read('../src/views/system/HrAnalytics.vue')
const router = read('../src/router/index.ts')

test('统计分析 API 对接后端花名册聚合接口', () => {
  assert.match(api, /export interface HrAnalyticsData/)
  assert.match(api, /\/hr-ledger\/analytics/)
  assert.match(api, /export const getHrAnalytics/)
})

test('统计分析 4 个页面挂载 HrAnalytics 真实数据组件，不再使用占位页', () => {
  assert.match(router, /import HrAnalytics from '@\/views\/system\/HrAnalytics\.vue'/)
  assert.match(router, /'\/system\/analytics\/dashboard', HrAnalytics, \{[^}]*analyticsView: 'dashboard'/)
  assert.match(router, /'\/system\/analytics\/constellations', HrAnalytics, \{[^}]*analyticsView: 'constellations'/)
  assert.match(router, /'\/system\/analytics\/departments', HrAnalytics, \{[^}]*analyticsView: 'departments'/)
  assert.match(router, /'\/system\/analytics\/employment-status', HrAnalytics, \{[^}]*analyticsView: 'employment-status'/)
  assert.equal(/\/system\/analytics\/[a-z-]+', HrModulePlaceholder/.test(router), false)
})

test('统计分析页面覆盖数据看板、星座、部门与在职状态四类展示', () => {
  assert.match(view, /getHrAnalytics/)
  assert.match(view, /analyticsView/)
  assert.match(view, /data\.source\.tableName/)
  assert.match(view, /data\.summary\.total/)
  assert.match(view, /暂无花名册数据，请先到人事台账同步/)
  assert.match(view, /员工状态分布/)
  assert.match(view, /性别分布/)
  assert.match(view, /一级部门人数分布/)
  assert.match(view, /年龄区间/)
  assert.match(view, /学历分布/)
  assert.match(view, /sortedConstellations/)
  assert.match(view, /按出生日期（公历）计算/)
  assert.match(view, /departmentDetails/)
  assert.match(view, /employment-status/)
})

test('统计分析各板块可点击下钻查看员工明细', () => {
  assert.match(api, /export interface HrAnalyticsEmployee/)
  assert.match(api, /export const getHrAnalyticsEmployees/)
  assert.match(api, /\/hr-ledger\/analytics\/employees/)
  assert.match(view, /openDrilldown\(/)
  assert.match(view, /getHrAnalyticsEmployees/)
  assert.match(view, /el-drawer/)
  assert.match(view, /员工明细/)
  assert.match(view, /@row-click="openDepartmentDetail"/)
  assert.match(view, /@row-click="openStatusRow"/)
  for (const dimension of [
    'active',
    'probation',
    'otherStatus',
    'status',
    'gender',
    'department',
    'departmentDetail',
    'constellation',
    'birthdayKnown',
    'birthdayMissing',
    'ageRange',
    'education',
    'joinedLast90Days',
  ]) {
    assert.match(view, new RegExp(`['"]${dimension}['"]`), dimension)
  }
  assert.match(view, /class="analytics-metric[^"]*is-clickable/)
  assert.match(view, /class="analytics-bar-row is-clickable"/)
})
