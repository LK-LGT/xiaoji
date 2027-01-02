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

// ── 员工生命周期工作流（入职-试用-转正-离职）──────────────────────────

export interface LifecycleOnboardingPayload {
  pendingRecordId?: string
  realName?: string
  mobile?: string
  positionName?: string
  deptId?: string
  directLeaderId?: string
  roleId?: string
  hireDate?: string
  probationMonths?: number
}

export interface LifecycleOnboardingRosterResult {
  status: 'created' | 'updated' | 'skipped' | 'failed'
  action: 'create' | 'update'
  recordId: string | null
  updatedFields: string[]
  warnings: string[]
  error: string | null
}

export interface LifecycleOnboardingResult {
  employeeId: string
  accountCreated: boolean
  username: string
  employeeNo: string
  initialPassword: string | null
  realName: string
  departmentName: string
  positionName: string
  directLeaderName?: string
  hireDate: string
  probationMonths: number
  probationEndDate: string
  lifecycleStage: string
  roster: LifecycleOnboardingRosterResult
}

export const completeLifecycleOnboarding = (payload: LifecycleOnboardingPayload) =>
  http.post<unknown, LifecycleOnboardingResult>('/hr-ledger/lifecycle/onboarding', payload, {
    timeout: 120000,
  })

export type ProbationStatus = 'overdue' | 'due_soon' | 'normal' | 'unset'

export interface ProbationRecord {
  id: string
  name: string
  loginAccount: string
  position: string
  departmentId: string | null
  departmentName: string
  managerId: string | null
  managerName: string
  joinedAt: string | null
  probationMonths: number | null
  probationEndDate: string | null
  daysLeft: number | null
  status: ProbationStatus
  rosterRecordId: string | null
  onboardingRecordId: string | null
  feishuBound: boolean
  lastRemindedAt?: string | null
  lastMilestone?: string | null
}

export interface ProbationListResult {
  records: ProbationRecord[]
  total: number
  pageNo: number
  pageSize: number
  today: string
}

export const getLifecycleProbations = (params: {
  keyword?: string
  status?: string
  pageNo?: number
  pageSize?: number
}) => http.get<unknown, ProbationListResult>('/hr-ledger/lifecycle/probations', { params })

export interface ProbationReminderRecipientResult {
  employeeId: string
  kind: 'hr' | 'manager'
  status: string
}

export interface ProbationReminderSummary {
  status: 'ok'
  date: string
  dryRun: boolean
  candidates: number
  reminders: Array<{
    employeeId: string
    name: string
    milestone: string
    daysRemaining: number
    probationEndDate: string
    recipients: ProbationReminderRecipientResult[]
  }>
  sent: number
  failed: number
  skipped: number
  durationMs: number
}

export const runLifecycleReminders = (dryRun = false) =>
  http.post<unknown, ProbationReminderSummary>(
    '/hr-ledger/lifecycle/reminders/run',
    undefined,
    { params: { dryRun }, timeout: 120000 },
  )

// ── 飞书花名册 → 本地员工档案对账 ─────────────────────────────────────

export interface RosterSyncChange {
  recordId: string
  employeeId: string
  name: string
  matchedBy: string
  changes: Record<string, unknown>
}

export interface RosterSyncSummary {
  status: 'ok' | 'partial' | 'error'
  runId: string
  dryRun: boolean
  syncedAt: string
  rosterRows: number
  matched: number
  updated: number
  unchanged: number
  unmatched: Array<{ recordId: string; name: string; status: string; reason: string }>
  changes: RosterSyncChange[]
  warnings: string[]
  errors: number
  durationMs: number
}

export const syncRosterToLocalEmployees = (dryRun = false) =>
  http.post<unknown, RosterSyncSummary>(
    '/hr-ledger/lifecycle/roster-sync',
    undefined,
    { params: { dryRun }, timeout: 120000 },
  )
