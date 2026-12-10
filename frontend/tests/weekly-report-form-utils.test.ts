import assert from 'node:assert/strict'
import test from 'node:test'

import {
  applyWeeklyReportState,
  buildWeekOptions,
  buildWeeklyReportPayload,
  createEmptyWeeklyReportConfig,
  emptyWeeklyReportItem,
  normalizeWeekKey,
  resolveWeeklyReportFields,
  validateWeeklyReportForm,
  type WeeklyReportMetricRow,
} from '../src/views/weeklyReportForm.ts'

/**
 * 周报共享表单逻辑（主管端 / 员工端，2026-12-10）。
 *
 * 回归重点：后端下发的指标 `id` 恒为 0，**不是**数据库主键。
 * 旧实现用 `row.id > 0` 过滤，会把所有有效指标丢掉，导致：
 * - 表格版提交永远 400（没有指标实际值）；
 * - 文字版指标静默丢失；
 * - 保存草稿清空已有指标值。
 */

const config = createEmptyWeeklyReportConfig()

function metricRow(overrides: Partial<WeeklyReportMetricRow> = {}): WeeklyReportMetricRow {
  return {
    id: 0,
    metricKey: 'contract-amount',
    name: '签约金额',
    target: '100',
    unit: '万',
    sortOrder: 0,
    active: true,
    actual: '12',
    mom: '+5%',
    note: '正常',
    ...overrides,
  }
}

function itemRow(overrides: Record<string, unknown> = {}) {
  return { ...emptyWeeklyReportItem(), title: '事项 A', progress: '完成 80%', completion: '80%', ...overrides }
}

test('build payload keeps active metrics whose id is 0 (text and sheet)', () => {
  for (const formType of ['text', 'sheet'] as const) {
    const payload = buildWeeklyReportPayload({
      weekKey: '2026-W50',
      formType,
      text: formType === 'text' ? { summary: '本周完成签约' } : {},
      metricRows: [metricRow()],
      itemRows: formType === 'sheet' ? [itemRow()] : [emptyWeeklyReportItem()],
      submit: true,
    })

    assert.deepEqual(
      payload.metrics,
      [{ metricKey: 'contract-amount', actual: '12', mom: '+5%', note: '正常' }],
      `${formType} 版必须提交 id=0 的有效指标`,
    )
  }
})

test('build payload excludes inactive metric rows and trims values', () => {
  const payload = buildWeeklyReportPayload({
    weekKey: '2026-W50',
    formType: 'sheet',
    text: {},
    metricRows: [
      metricRow({ actual: ' 12 ', mom: ' +5% ', note: ' 正常 ' }),
      metricRow({ id: -1, metricKey: 'retired', active: false, actual: '99' }),
    ],
    itemRows: [itemRow()],
    submit: true,
  })

  assert.deepEqual(payload.metrics, [
    { metricKey: 'contract-amount', actual: '12', mom: '+5%', note: '正常' },
  ])
})

test('validate text: inactive metric does not count as content', () => {
  const message = validateWeeklyReportForm({
    config,
    formType: 'text',
    fields: [],
    text: {},
    metricRows: [metricRow({ active: false })],
    itemRows: [],
  })
  assert.equal(message, '文字版至少要写一段内容')

  assert.equal(
    validateWeeklyReportForm({
      config,
      formType: 'text',
      fields: [],
      text: {},
      metricRows: [metricRow()],
      itemRows: [],
    }),
    null,
    'active 指标有实际值时应通过文字版校验',
  )
})

test('validate sheet: active metric + item + 0-100 completion', () => {
  const base = {
    config,
    formType: 'sheet' as const,
    fields: [],
    text: {},
    metricRows: [metricRow()],
    itemRows: [itemRow()],
  }
  assert.equal(validateWeeklyReportForm(base), null)
  assert.equal(
    validateWeeklyReportForm({ ...base, metricRows: [metricRow({ active: false })] }),
    '表格版至少要填一个指标的本周实际值',
  )
  assert.equal(
    validateWeeklyReportForm({ ...base, itemRows: [itemRow({ completion: '101' })] }),
    '「事项 A」的完成度必须是 0-100 的数字',
  )
})

test('apply state: submitted employee report uses metric snapshot; leader keeps editable config rows', () => {
  const submitted = {
    id: 'r1',
    status: 'SUBMITTED',
    formType: 'sheet',
    textContent: { summary: 'ok' },
    metrics: [
      {
        metricKey: 'retired',
        name: '旧指标',
        target: '10',
        unit: '个',
        actual: '8',
        mom: '',
        note: '快照',
      },
    ],
    items: [],
  }
  const currentConfig = {
    ...config,
    metrics: [
      {
        id: 0,
        metricKey: 'new',
        name: '新指标',
        target: '20',
        unit: '个',
        sortOrder: 0,
        active: true,
      },
    ],
  }

  const employeeState = applyWeeklyReportState(currentConfig, submitted as never, {
    submittedSnapshot: true,
  })
  assert.deepEqual(
    employeeState.metricRows.map((row) => [row.metricKey, row.actual]),
    [['retired', '8']],
    '员工端已提交必须展示提交时快照',
  )
  assert.equal(employeeState.itemRows.length, 1, '没有事项时仍给一行空行')

  const leaderState = applyWeeklyReportState(currentConfig, submitted as never)
  assert.deepEqual(
    leaderState.metricRows.map((row) => [row.metricKey, row.actual]),
    [
      ['new', ''],
      ['retired', '8'],
    ],
    '主管端保留当前模板行，并把已下线指标以只读行展示',
  )
  assert.equal(leaderState.metricRows[1].active, false)
})

test('week options and Feishu deep-link week key', () => {
  const options = buildWeekOptions(new Date('2026-12-10T12:00:00'))
  assert.equal(options.length, 10)
  assert.equal(options[0].value, '2026-W50')
  assert.match(options[0].label, /本周/)
  assert.equal(options[1].value, '2026-W49')

  assert.equal(normalizeWeekKey('2026-W50'), '2026-W50')
  assert.equal(normalizeWeekKey(['2026-W49', '2026-W50']), '2026-W49')
  assert.equal(normalizeWeekKey('2026-50'), '')
  assert.equal(normalizeWeekKey('2026-W99'), '')
  assert.equal(normalizeWeekKey(undefined), '')
})

test('field fallback uses textSections when fields is empty', () => {
  const section = {
    key: 'summary',
    title: '本周总结',
    placeholder: '',
    required: false,
    type: 'text' as const,
    options: [],
    sortOrder: 0,
    sheetColumn: false,
  }
  const fields = resolveWeeklyReportFields(
    { ...config, fields: [], textSections: [section] },
    null,
  )
  assert.deepEqual(fields, [section])
})

test('payload strips % from item completion', () => {
  const payload = buildWeeklyReportPayload({
    weekKey: '2026-W50',
    formType: 'sheet',
    text: {},
    metricRows: [metricRow()],
    itemRows: [itemRow({ completion: '80%' })],
    submit: false,
  })
  assert.equal(payload.items[0].completion, '80')
})
