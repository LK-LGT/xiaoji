/**
 * 员工周报 API（2026-12-10）。
 *
 * 员工本人每周填一份自己的周报，与主管周报**同表不同命名空间**
 * （后端 `report_type=employee` 隔离）：
 * - 一周一份，只能读写自己的报告；
 * - 模板来自部门**员工模板**的已发布快照；
 * - 未发布时提交返回 400，但草稿仍可先保存。
 *
 * ⚠️ **路径不带 `/v1`** —— vite 代理会重写（见 `vite.config.ts`）。
 * ⚠️ `/employee/weekly-reports/my` 只对「员工本人」开放（主管 / HR 走主管端）。
 */
import { http } from './http'
import type {
  MyWeekResponse,
  SaveMyWeekPayload,
  WeeklyReportDetail,
} from './weeklyReport'

/** 历史列表里的一行（后端只返回列表需要的摘要字段）。 */
export interface EmployeeWeeklyReportHistoryItem {
  reportId: string
  weekKey: string
  status: 'DRAFT' | 'SUBMITTED'
  submittedAt: string | null
  formType: string
}

export interface EmployeeWeeklyReportHistory {
  items: EmployeeWeeklyReportHistoryItem[]
}

type ReportResponse = { item: WeeklyReportDetail }

export const employeeWeeklyReportApi = {
  /** 员工首屏：本人某周的员工模板 + 已填内容。 */
  getMy: (weekKey?: string) =>
    http.get<MyWeekResponse, MyWeekResponse>('/employee/weekly-reports/my', {
      params: weekKey ? { weekKey } : undefined,
    }),

  /** 保存草稿（`submit=false`）或提交（`submit=true`）。 */
  saveMy: (payload: SaveMyWeekPayload) =>
    http.put<ReportResponse, ReportResponse>('/employee/weekly-reports/my', payload),

  /** 本人历史周报（按周倒序）。 */
  history: (limit?: number) =>
    http.get<EmployeeWeeklyReportHistory, EmployeeWeeklyReportHistory>(
      '/employee/weekly-reports/history',
      { params: limit ? { limit } : undefined },
    ),

  /** 本人单份详情；别人的报告后端返回 403。 */
  getReport: (reportId: string) =>
    http.get<ReportResponse, ReportResponse>(
      `/employee/weekly-reports/${encodeURIComponent(reportId)}`,
    ),
}
