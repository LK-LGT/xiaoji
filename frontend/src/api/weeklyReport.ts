/**
 * 周报填报 API（2026-12-09）。
 *
 * 主管每周提交一次：文字版（字段由模板决定）或表格版（一行一件事 + 关键数据）。
 * 字段 / 指标 / 额外列都由后台「周报模板设置」的**已发布**版本下发，这里不写死。
 *
 * ⚠️ **路径不带 `/v1`** —— vite 代理会重写（见 `vite.config.ts`）。
 */
import { http } from './http'
import type {
  SaveDeptConfigPayload,
  SaveFieldPayload,
  WeeklyReportDeptConfig,
  WeeklyReportDeptSummary,
  WeeklyReportGeneralConfig,
} from './weeklyReportSettings'

/** 模板类型：主管周报 / 员工周报（后端 query 参数 `reportType`）。 */
export type WeeklyReportTemplateType = 'department' | 'employee'

/** 员工周报提醒配置；星期 1=周一 … 7=周日，时间 `HH:mm`。 */
export interface WeeklyReportReminderConfig {
  enabled: boolean
  firstWeekday: number
  firstTime: string
  secondEnabled: boolean
  secondWeekday: number
  secondTime: string
  hrDigestEnabled: boolean
}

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

/** 汇总页：某部门本周主管周报的提交情况。 */
export interface WeeklyReportOverviewLeaderReport {
  submitted: boolean
  reporterName: string | null
  submittedAt: string | null
  riskCount: number
  reportId: string | null
}

/** 汇总页：本部门员工本周已交报告（仅统计有资格填报的人）。 */
export interface WeeklyReportOverviewEmployeeReport {
  employeeId: string
  name: string
  status: 'DRAFT' | 'SUBMITTED'
  submittedAt: string | null
  reportId: string
  formType: string
}

/** 汇总页：本部门员工周报的已交 / 未交情况。 */
export interface WeeklyReportOverviewEmployeeReports {
  total: number
  submitted: number
  pending: number
  reports: WeeklyReportOverviewEmployeeReport[]
  pendingEmployees: Array<{ employeeId: string; name: string }>
}

export interface WeeklyReportOverviewDepartment {
  departmentId: string
  departmentName: string
  leaderReport: WeeklyReportOverviewLeaderReport
  employeeReports: WeeklyReportOverviewEmployeeReports
}

/** `GET /weekly-reports/overview` 的响应（字段与后端 Task 6 一致）。 */
export interface WeeklyReportOverviewResponse {
  weekKey: string
  departments: WeeklyReportOverviewDepartment[]
}

type DeptConfigResponse = { item: WeeklyReportDeptConfig }
type GeneralConfigResponse = { item: WeeklyReportGeneralConfig }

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

  /** 汇总页：各部门主管交没交 + 员工周报已交 / 未交名单。 */
  getOverview: (weekKey?: string) =>
    http.get<WeeklyReportOverviewResponse, WeeklyReportOverviewResponse>(
      '/weekly-reports/overview',
      { params: weekKey ? { weekKey } : undefined },
    ),

  /** 后台左侧部门列表；HR 可按主管 / 员工模板类型分别查看。 */
  getDepartments: (reportType: WeeklyReportTemplateType = 'department') =>
    http.get<{ items: WeeklyReportDeptSummary[] }, { items: WeeklyReportDeptSummary[] }>(
      '/weekly-report-settings/departments',
      { params: { reportType } },
    ),

  /** 某部门的草稿配置；部门负责人只能读自己部门。 */
  getDepartmentConfig: (
    departmentId: string,
    reportType: WeeklyReportTemplateType = 'department',
  ) =>
    http.get<DeptConfigResponse, DeptConfigResponse>(
      `/weekly-report-settings/departments/${encodeURIComponent(departmentId)}`,
      { params: { reportType } },
    ),

  /** 整部门覆盖保存草稿（发布后才生效）。 */
  saveDepartmentConfig: (
    departmentId: string,
    payload: SaveDeptConfigPayload,
    reportType: WeeklyReportTemplateType = 'department',
  ) =>
    http.put<DeptConfigResponse, DeptConfigResponse>(
      `/weekly-report-settings/departments/${encodeURIComponent(departmentId)}`,
      payload,
      { params: { reportType } },
    ),

  /** 发布部门草稿；HR 可发主管 / 员工两类，负责人只发员工类型。 */
  publishDepartment: (
    departmentId: string,
    reportType: WeeklyReportTemplateType = 'department',
  ) =>
    http.post<DeptConfigResponse, DeptConfigResponse>(
      `/weekly-report-settings/departments/${encodeURIComponent(departmentId)}/publish`,
      {},
      { params: { reportType } },
    ),

  /** 通用字段模板（全局一份）。 */
  getGeneralConfig: (reportType: WeeklyReportTemplateType = 'department') =>
    http.get<GeneralConfigResponse, GeneralConfigResponse>(
      '/weekly-report-settings/general',
      { params: { reportType } },
    ),

  /** 保存通用字段草稿（不生效，要再调 publishGeneralConfig）。 */
  saveGeneralConfig: (
    fields: SaveFieldPayload[],
    reportType: WeeklyReportTemplateType = 'department',
  ) =>
    http.put<GeneralConfigResponse, GeneralConfigResponse>(
      '/weekly-report-settings/general',
      { fields },
      { params: { reportType } },
    ),

  /** 发布通用字段；所有部门下一屏都会带上这次改动。 */
  publishGeneralConfig: (reportType: WeeklyReportTemplateType = 'department') =>
    http.post<GeneralConfigResponse, GeneralConfigResponse>(
      '/weekly-report-settings/general/publish',
      {},
      { params: { reportType } },
    ),

  /** 员工周报提醒配置（仅 HR / 系统管理员）。 */
  getReminderConfig: () =>
    http.get<WeeklyReportReminderConfig, WeeklyReportReminderConfig>(
      '/weekly-report-reminder/config',
    ),

  /** 保存员工周报提醒配置。 */
  updateReminderConfig: (payload: WeeklyReportReminderConfig) =>
    http.put<WeeklyReportReminderConfig, WeeklyReportReminderConfig>(
      '/weekly-report-reminder/config',
      payload,
    ),
}
