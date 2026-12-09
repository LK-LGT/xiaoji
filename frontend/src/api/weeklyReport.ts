/**
 * 周报填报 API（2026-12-09）。
 *
 * 主管每周提交一次：文字版（字段由模板决定）或表格版（一行一件事 + 关键数据）。
 * 字段 / 指标 / 额外列都由后台「周报模板设置」的**已发布**版本下发，这里不写死。
 *
 * ⚠️ **路径不带 `/v1`** —— vite 代理会重写（见 `vite.config.ts`）。
 */
import { http } from './http'
import type { WeeklyReportDeptConfig } from './weeklyReportSettings'

/** 文字版内容：`{字段 key: 文本 或 选项数组}`；字段来自 `config.fields`。 */
export type WeeklyReportTextContent = Record<string, string | string[]>

export interface WeeklyReportMetricValue {
  metricKey: string
  name: string
  target: string
  unit: string
  actual: string
  mom: string
  note: string
}

export interface WeeklyReportItemInput {
  title: string
  owner: string
  plannedDate: string
  progress: string
  completion: string
  deliverable: string
  nextPlan: string
  risk: string
  extra: Record<string, string>
}

export interface WeeklyReportDetail {
  id: string
  departmentId: string
  reporterId: string
  reporterName: string
  weekKey: string
  formType: 'text' | 'sheet'
  status: 'DRAFT' | 'SUBMITTED'
  textContent: WeeklyReportTextContent
  /** 提交当时的字段模板快照 —— 之后后台改模板不影响这一期。 */
  templateSnapshot?: WeeklyReportDeptConfig['fields']
  submittedAt: string | null
  updatedAt: string | null
  metrics: WeeklyReportMetricValue[]
  items: Array<WeeklyReportItemInput & { seq: number }>
}

export interface MyWeekResponse {
  weekKey: string
  config: WeeklyReportDeptConfig
  report: WeeklyReportDetail | null
}

export interface SaveMyWeekPayload {
  weekKey: string
  formType: 'text' | 'sheet'
  textContent: WeeklyReportTextContent
  metrics: Array<Pick<WeeklyReportMetricValue, 'metricKey' | 'actual' | 'mom' | 'note'>>
  items: WeeklyReportItemInput[]
  submit: boolean
}

export interface WeeklyReportSummaryItem {
  departmentId: string
  departmentName: string
  submitted: boolean
  reporterName: string
  submittedAt: string | null
  formType: string
  reportId: string | null
  risks: string[]
}

export interface WeeklyReportSummary {
  weekKey: string
  items: WeeklyReportSummaryItem[]
  submittedCount: number
  totalCount: number
}

export const weeklyReportApi = {
  /** 主管端首屏：本部门配置 + 本期已有周报。 */
  getMy: (weekKey?: string) =>
    http.get<MyWeekResponse, MyWeekResponse>('/weekly-reports/my', {
      params: weekKey ? { weekKey } : undefined,
    }),

  /** 保存草稿（`submit=false`）或提交（`submit=true`）。 */
  saveMy: (payload: SaveMyWeekPayload) =>
    http.put<{ item: WeeklyReportDetail }, { item: WeeklyReportDetail }>(
      '/weekly-reports/my',
      payload,
    ),

  /** 上级汇总：谁交了、谁没交、需协调事项。 */
  getSummary: (weekKey?: string) =>
    http.get<WeeklyReportSummary, WeeklyReportSummary>('/weekly-reports/summary', {
      params: weekKey ? { weekKey } : undefined,
    }),

  getReport: (reportId: string) =>
    http.get<{ item: WeeklyReportDetail }, { item: WeeklyReportDetail }>(
      `/weekly-reports/${reportId}`,
    ),
}
