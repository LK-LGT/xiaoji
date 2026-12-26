import { http } from './http'

export interface HrLedgerTableMeta {
  tableId: string
  name: string
  sortOrder: number
  columns: string[]
  recordCount: number
  lastSyncedAt: string | null
  lastError: string
}

export interface HrLedgerRecordItem {
  recordId: string
  fields: Record<string, string>
}

export interface HrLedgerTableDetail {
  tableId: string
  name: string
  columns: string[]
  records: HrLedgerRecordItem[]
  total: number
  pageNo: number
  pageSize: number
  statusOptions: string[]
  statusCounts?: Record<string, number>
  lastSyncedAt: string | null
  lastError: string
}

export interface HrLedgerSyncSummary {
  status: 'ok' | 'partial' | 'error'
  syncedAt: string
  tableCount: number
  okCount: number
  failedCount: number
  totalRecords: number
  tables: Array<{
    tableId: string
    name: string
    status: string
    recordCount: number
    columnCount: number
    error: string
  }>
}

export const getHrLedgerTables = () =>
  http.get<unknown, { tables: HrLedgerTableMeta[] }>('/hr-ledger/tables')

export const getHrLedgerTable = (tableId: string, params: Record<string, unknown>) =>
  http.get<unknown, HrLedgerTableDetail>(`/hr-ledger/tables/${tableId}`, { params })

export const syncHrLedger = () =>
  http.post<unknown, HrLedgerSyncSummary>('/hr-ledger/sync', undefined, { timeout: 120000 })

export interface HrLedgerApprovalTask {
  nodeName: string
  approver: string
  approverOpenId?: string
  taskId?: string
  status: string
  statusLabel: string
  startTime: string
  endTime: string
  canDecide?: boolean
}

export interface HrLedgerApprovalFormItem {
  name: string
  value: string
}

export interface HrLedgerApprovalDetail {
  instanceCode: string
  approvalCode: string
  approvalName: string
  serialNumber: string
  status: string
  statusLabel: string
  applicant: string
  department: string
  startTime: string
  endTime: string
  form: HrLedgerApprovalFormItem[]
  tasks: HrLedgerApprovalTask[]
}

export const getHrLedgerApprovalDetail = (params: {
  tableId: string
  serial?: string
  instanceCode?: string
}) =>
  http.get<unknown, HrLedgerApprovalDetail>('/hr-ledger/approvals/detail', { params })

export interface ApprovalDecisionPayload {
  tableId: string
  action: 'approve' | 'reject'
  instanceCode?: string
  serial?: string
  comment?: string
}

export const decideHrLedgerApproval = (payload: ApprovalDecisionPayload) =>
  http.post<unknown, HrLedgerApprovalDetail>('/hr-ledger/approvals/decision', payload, {
    timeout: 120000,
  })

export interface HrAnalyticsBucket {
  label: string
  count: number
}

export interface HrAnalyticsDepartmentBucket {
  name: string
  count: number
}

export interface HrAnalyticsSummary {
  total: number
  active: number
  probation: number
  otherStatus: number
  male: number
  female: number
  genderUnknown: number
  averageAge: number | null
  averageTenureYears: number | null
  joinedLast90Days: number
  joinedThisYear: number
  topDepartmentCount: number
  subDepartmentCount: number
  knownBirthday: number
  missingBirthday: number
  knownEducation: number
  missingEducation: number
}

export interface HrAnalyticsData {
  source: {
    tableId: string
    tableName: string
    totalRecords: number
    lastSyncedAt: string | null
  }
  summary: HrAnalyticsSummary
  statusDistribution: HrAnalyticsBucket[]
  genderDistribution: HrAnalyticsBucket[]
  constellations: HrAnalyticsBucket[]
  ageRanges: HrAnalyticsBucket[]
  educationDistribution: HrAnalyticsBucket[]
  departments: HrAnalyticsDepartmentBucket[]
  departmentDetails: HrAnalyticsDepartmentBucket[]
}

export const getHrAnalytics = () =>
  http.get<unknown, HrAnalyticsData>('/hr-ledger/analytics')

export interface HrAnalyticsEmployee {
  recordId: string
  name: string
  position: string
  department: string
  status: string
  gender: string
  birthday: string
  age: number | null
  education: string
  joinedAt: string
  tenureYears: number | null
}

export interface HrAnalyticsEmployeePage {
  dimension: string
  value: string
  total: number
  pageNo: number
  pageSize: number
  employees: HrAnalyticsEmployee[]
}

export interface HrAnalyticsEmployeeQuery {
  dimension: string
  value?: string
  keyword?: string
  pageNo?: number
  pageSize?: number
}

export const getHrAnalyticsEmployees = (params: HrAnalyticsEmployeeQuery) =>
  http.get<unknown, HrAnalyticsEmployeePage>('/hr-ledger/analytics/employees', { params })
