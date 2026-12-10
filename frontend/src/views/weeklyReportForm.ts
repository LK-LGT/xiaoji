/**
 * 周报填报的共享表单逻辑（主管端 / 员工端共用，2026-12-10）。
 *
 * 两端页面只有「权限 / 只读快照 / 历史列表」不同，字段渲染、校验和
 * payload 组装必须走同一份实现，避免一边修了另一边漏。
 *
 * ⚠️ 指标行过滤：后端下发的指标 `id` 恒为 0（不是数据库主键），
 * 所以**不能**用 `id > 0` 判断是否有效；有效与否只看 `active !== false`。
 */
import type {
  SaveMyWeekPayload,
  WeeklyReportDetail,
  WeeklyReportItemInput,
  WeeklyReportMetricValue,
  WeeklyReportTextContent,
} from '@/api/weeklyReport'
import type {
  WeeklyReportDeptConfig,
  WeeklyReportField,
  WeeklyReportMetric,
} from '@/api/weeklyReportSettings'

export type WeeklyReportFormType = 'text' | 'sheet'

/** 指标行 = 模板指标 + 这一期填的值。 */
export interface WeeklyReportMetricRow extends WeeklyReportMetric {
  actual: string
  mom: string
  note: string
}

export interface WeeklyReportFormState {
  formType: WeeklyReportFormType
  text: WeeklyReportTextContent
  metricRows: WeeklyReportMetricRow[]
  itemRows: WeeklyReportItemInput[]
}

export function createEmptyWeeklyReportConfig(): WeeklyReportDeptConfig {
  return {
    departmentId: '',
    departmentName: '',
    enabled: true,
    extraColumns: [],
    fields: [],
    textSections: [],
    generalFields: [],
    metrics: [],
    publishedVersion: null,
    publishedAt: null,
    hasUnpublishedChanges: false,
    published: undefined,
  }
}

/** 最近 10 个 ISO 周（含本周）。 */
export function buildWeekOptions(now: Date = new Date()): Array<{ value: string; label: string }> {
  const options: Array<{ value: string; label: string }> = []
  const cursor = new Date(now)
  for (let i = 0; i < 10; i += 1) {
    const value = isoWeekKey(cursor)
    options.push({ value, label: i === 0 ? `${value}（本周）` : value })
    cursor.setDate(cursor.getDate() - 7)
  }
  return options
}

export function isoWeekKey(input: Date): string {
  const date = new Date(Date.UTC(input.getFullYear(), input.getMonth(), input.getDate()))
  const day = date.getUTCDay() || 7
  date.setUTCDate(date.getUTCDate() + 4 - day)
  const yearStart = new Date(Date.UTC(date.getUTCFullYear(), 0, 1))
  const week = Math.ceil(((date.getTime() - yearStart.getTime()) / 86400000 + 1) / 7)
  return `${date.getUTCFullYear()}-W${String(week).padStart(2, '0')}`
}

const WEEK_KEY_RE = /^\d{4}-W(0[1-9]|[1-4]\d|5[0-3])$/

/** 飞书提醒深链 `?weekKey=YYYY-Www`；非法值回退到本周。 */
export function normalizeWeekKey(value: unknown): string {
  const raw = Array.isArray(value) ? value[0] : value
  return typeof raw === 'string' && WEEK_KEY_RE.test(raw) ? raw : ''
}

export function formatTime(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

export function emptyWeeklyReportItem(): WeeklyReportItemInput {
  return {
    title: '',
    owner: '',
    plannedDate: '',
    progress: '',
    completion: '',
    deliverable: '',
    nextPlan: '',
    risk: '',
    extra: {},
  }
}

export function normalizeTextContent(
  raw: Record<string, unknown> | null | undefined,
): WeeklyReportTextContent {
  const out: WeeklyReportTextContent = {}
  for (const [key, value] of Object.entries(raw ?? {})) {
    if (typeof value === 'string') out[key] = value
    else if (Array.isArray(value)) out[key] = value.map((item) => String(item))
  }
  return out
}

/** 已提交按提交当时快照；草稿 / 新填报按当前生效模板。 */
export function resolveWeeklyReportFields(
  config: WeeklyReportDeptConfig,
  detail: WeeklyReportDetail | null,
): WeeklyReportField[] {
  const snapshot = detail?.templateSnapshot
  if (snapshot?.length) return snapshot
  return config.fields?.length ? config.fields : (config.textSections ?? [])
}

function mergeMetricValue(
  metric: WeeklyReportMetric,
  value: WeeklyReportMetricValue | undefined,
): WeeklyReportMetricRow {
  return {
    ...metric,
    actual: value?.actual ?? '',
    mom: value?.mom ?? '',
    note: value?.note ?? '',
  }
}

export function buildWeeklyReportMetricRows(
  config: WeeklyReportDeptConfig,
  detail: WeeklyReportDetail | null,
  options: { submittedSnapshot?: boolean } = {},
): WeeklyReportMetricRow[] {
  const useSnapshot =
    options.submittedSnapshot === true && detail?.status === 'SUBMITTED'
  if (useSnapshot) {
    // 只读快照：按提交时的指标值展示，后台后来改模板不影响这一期。
    return detail.metrics.map((metric, index) => ({
      id: index + 1,
      metricKey: metric.metricKey,
      name: metric.name,
      target: metric.target,
      unit: metric.unit,
      sortOrder: index,
      active: true,
      actual: metric.actual,
      mom: metric.mom,
      note: metric.note,
    }))
  }

  const saved = new Map((detail?.metrics ?? []).map((metric) => [metric.metricKey, metric]))
  const rows = (config.metrics ?? []).map((metric) =>
    mergeMetricValue(metric, saved.get(metric.metricKey)),
  )
  // 已停用 / 已从模板移除的指标若这一期有值，也展示出来（标「已下线」，
  // 不允许编辑，保存时不会提交回去），避免用户以为数据丢了。
  for (const value of detail?.metrics ?? []) {
    if (rows.some((row) => row.metricKey === value.metricKey)) continue
    rows.push({
      id: -1,
      metricKey: value.metricKey,
      name: value.name,
      target: value.target,
      unit: value.unit,
      sortOrder: 99,
      active: false,
      actual: value.actual,
      mom: value.mom,
      note: value.note,
    })
  }
  return rows
}

export function applyWeeklyReportState(
  config: WeeklyReportDeptConfig,
  detail: WeeklyReportDetail | null,
  options: { submittedSnapshot?: boolean } = {},
): WeeklyReportFormState {
  if (!detail) {
    return {
      formType: 'text',
      text: {},
      metricRows: buildWeeklyReportMetricRows(config, null),
      itemRows: [emptyWeeklyReportItem()],
    }
  }
  return {
    formType: detail.formType,
    text: normalizeTextContent(detail.textContent),
    metricRows: buildWeeklyReportMetricRows(config, detail, options),
    itemRows: detail.items.length
      ? detail.items.map((item) => ({ ...item, extra: { ...item.extra } }))
      : [emptyWeeklyReportItem()],
  }
}

function isFilled(value: string | string[] | undefined): boolean {
  if (Array.isArray(value)) return value.some((item) => item.trim())
  return Boolean((value ?? '').trim())
}

/** 只有仍在模板里的指标参与校验与提交；已下线行只读展示。 */
export function isActiveMetricRow(row: WeeklyReportMetricRow): boolean {
  return row.active !== false
}

export interface ValidateWeeklyReportInput {
  config: WeeklyReportDeptConfig
  formType: WeeklyReportFormType
  fields: WeeklyReportField[]
  text: WeeklyReportTextContent
  metricRows: WeeklyReportMetricRow[]
  itemRows: WeeklyReportItemInput[]
}

export function validateWeeklyReportForm(input: ValidateWeeklyReportInput): string | null {
  const { config, formType, fields, text, metricRows, itemRows } = input
  if (config.published === false) {
    return '本部门周报模板尚未发布，请联系 HR 或管理员发布后再提交'
  }
  // 二选一：按当前所选形态校验，与后端同口径。
  if (formType === 'text') {
    for (const field of fields) {
      if (field.type === 'metric_table') continue
      const value = text[field.key]
      if (!isFilled(value)) {
        if (field.required) return `「${field.title}」不能为空`
        continue
      }
      if (field.type === 'number') {
        const raw = String(value).replace(/[%,]/g, '').trim()
        if (Number.isNaN(Number(raw))) return `「${field.title}」请填数字`
      }
      if (field.type === 'select' && !field.options.includes(String(value))) {
        return `「${field.title}」请从选项里选一个`
      }
      if (
        field.type === 'multiselect' &&
        (Array.isArray(value) ? value : []).some((item) => !field.options.includes(item))
      ) {
        return `「${field.title}」有不在选项里的值`
      }
    }
    const hasText = Object.values(text).some(isFilled)
    const hasMetric = metricRows.some(
      (row) => isActiveMetricRow(row) && row.actual.trim(),
    )
    if (!hasText && !hasMetric) return '文字版至少要写一段内容'
    return null
  }

  if (
    !metricRows.some((row) => isActiveMetricRow(row) && row.actual.trim())
  ) {
    return '表格版至少要填一个指标的本周实际值'
  }
  const complete = itemRows.filter((row) => row.title.trim() && row.progress.trim())
  if (!complete.length) return '表格版至少要有一行事项（工作事项 + 本周进展）'
  for (const row of itemRows) {
    const value = row.completion.trim().replace(/%$/, '')
    if (!value) continue
    const number = Number(value)
    if (Number.isNaN(number) || number < 0 || number > 100) {
      return `「${row.title || '未命名事项'}」的完成度必须是 0-100 的数字`
    }
  }
  return null
}

export interface BuildWeeklyReportPayloadInput {
  weekKey: string
  formType: WeeklyReportFormType
  text: WeeklyReportTextContent
  metricRows: WeeklyReportMetricRow[]
  itemRows: WeeklyReportItemInput[]
  submit: boolean
}

export function buildWeeklyReportPayload(
  input: BuildWeeklyReportPayloadInput,
): SaveMyWeekPayload {
  const { weekKey, formType, text, metricRows, itemRows, submit } = input
  return {
    weekKey,
    // 记下这次选的形态；另一边已填的内容也一并带上，切回去还在
    formType,
    textContent: { ...text },
    metrics: metricRows
      .filter(isActiveMetricRow)
      .map((row) => ({
        metricKey: row.metricKey,
        actual: row.actual.trim(),
        mom: row.mom.trim(),
        note: row.note.trim(),
      })),
    items: itemRows.map((row) => ({
      ...row,
      completion: row.completion.trim().replace(/%$/, ''),
      extra: { ...row.extra },
    })),
    submit,
  }
}
