/**
 * 考勤展示相关 API（阶段三 B-3）。
 *
 * 数据口径约定：
 * - 考勤证据**只作参考**，不自动扣分（后端硬约束：禁止进入 MetricValue 算分集）。
 * - 六个异常类别**全部展示**，没有真实数据时显示 0 并标注【暂无数据】，不隐藏。
 * - 周期格式：后端紧凑格式 `202611` 与带横杠格式 `2026-11` 等价。
 */
import { http } from './http'
import { toDashedPeriod as toDashedPeriodUtil } from '@/utils/period'

/** 六类异常（与后端 `AttendanceAnomalyType` 一一对应）。 */
export type AttendanceAnomalyType =
  | 'late'
  | 'early_leave'
  | 'missing_punch'
  | 'outside'
  | 'leave'
  | 'overtime'

/** 展示顺序固定为六类全量。 */
export const ATTENDANCE_ANOMALY_TYPES: AttendanceAnomalyType[] = [
  'late',
  'early_leave',
  'missing_punch',
  'leave',
  'overtime',
  'outside',
]

/** 六类异常的中文名。 */
export const ATTENDANCE_ANOMALY_LABELS: Record<AttendanceAnomalyType, string> = {
  late: '迟到',
  early_leave: '早退',
  missing_punch: '缺卡',
  leave: '请假',
  overtime: '加班',
  outside: '外勤',
}

/**
 * 暂无真实数据的类别（当前阶段飞书未返回这两类数据源）。
 * 仍然展示，值为 0，并标注【暂无数据】。
 */
export const ATTENDANCE_NO_DATA_TYPES: AttendanceAnomalyType[] = ['overtime', 'outside']

/** 考勤异常不自动扣分，仅作参考。 */
export const ATTENDANCE_DISCLAIMER = '考勤异常不自动扣分，仅作参考'

/** 考勤统计汇总。 */
export interface AttendanceSummary {
  employee_id: string
  period: string
  total_records: number
  worked_days: number
  absent_days: number
  anomaly_counts: Record<string, number>
  anomaly_days: Record<string, number>
  as_of: string | null
  by_period: Record<string, Record<string, unknown>>
}

/** 记录详情里的参考型考勤证据（后端 `build_attendance_view`）。 */
export interface AttendanceReferenceEvidence {
  evidence_id: string
  type: AttendanceAnomalyType | string
  count: number
  summary: string | null
  approved: boolean | null
  as_of: string | null
  disclaimer: string
}

/** 待评记录列表项。 */
export interface PendingAssessmentRecord {
  record_id: string
  task_id: string
  task_name: string | null
  period: string | null
  period_display: string | null
  employee: {
    id: string
    name: string
    position: string | null
    department_id: string | null
  } | null
  status: string
  confirmed_rating: string | null
  manager_comment: string | null
  created_at: string
  updated_at: string
}

/** 记录详情里的自评内容（后端 `AssessmentRecord.self_review_content`）。 */
export interface SelfReviewContent {
  performance_summary?: string
  achievements?: string[] | string
  challenges?: string[] | string
  improvements?: string
  submitted_at?: string
}

/** 考核记录详情（`GET /v1/assessment/records/{record_id}`）。 */
export interface AssessmentRecordDetail {
  record_id: string
  task_id: string
  status: string
  period: string | null
  period_display: string | null
  employee: {
    id: string
    name: string
    position: string | null
    department_id: string | null
  } | null
  submit_source: string | null
  confirmed_rating: string | null
  manager_comment: string | null
  self_review: SelfReviewContent | null
  score: {
    total: number
    per_metric: unknown
    computed_at: string
  } | null
  rating_draft: unknown
  comment_draft: unknown
  evidence: {
    scoring: Array<{ id: string; summary: string; impact: unknown; source: string }>
    reference_only: AttendanceReferenceEvidence[]
  }
  created_at: string
  updated_at: string
}

/** 待评记录列表响应。 */
export interface PendingRecordsResponse {
  items: PendingAssessmentRecord[]
  total: number
  pending_total: number
  period: string | null
  period_display: string | null
}

/** 可见周期列表项。 */
export interface VisiblePeriod {
  period: string
  period_display: string
  task_ids: string[]
  record_count: number
  pending_count: number
}

/**
 * 紧凑周期 `202611` → 带横杠 `2026-11`。
 * 后端两种格式都接受，这里统一输出带横杠用于展示和日期区间计算。
 *
 * ⚠️ **BUG-R6-26**：实现已收敛到 `@/utils/period`（唯一权威实现），
 * 这里只保留一个薄封装，避免前端出现两套周期换算逻辑。
 */
export function toDashedPeriod(period: string | null | undefined): string | null {
  const dashed = toDashedPeriodUtil(period)
  return dashed || null
}

/**
 * 周期 → 该月的起止日期（含首尾）。
 * 用于调用考勤统计接口。
 */
export function periodDateRange(period: string | null | undefined) {
  const dashed = toDashedPeriod(period)
  if (!dashed) return null
  const [yearText, monthText] = dashed.split('-')
  const year = Number(yearText)
  const month = Number(monthText)
  if (!year || !month || month < 1 || month > 12) return null
  const lastDay = new Date(year, month, 0).getDate()
  return {
    startDate: `${yearText}-${monthText}-01`,
    endDate: `${yearText}-${monthText}-${String(lastDay).padStart(2, '0')}`,
  }
}

/** 待评记录列表。 */
export async function fetchPendingRecords(params: {
  period?: string | null
  taskId?: string | null
  includeAllStatuses?: boolean
} = {}) {
  const query: Record<string, string> = {}
  if (params.period) query.period = params.period
  if (params.taskId) query.task_id = params.taskId
  if (params.includeAllStatuses) query.include_all_statuses = 'true'
  return http.get<PendingRecordsResponse, PendingRecordsResponse>(
    '/assessment/records/pending',
    { params: query },
  )
}

/** 可见考核周期列表。 */
export async function fetchVisiblePeriods() {
  return http.get<{ items: VisiblePeriod[]; total: number }, { items: VisiblePeriod[]; total: number }>(
    '/assessment/records/periods',
  )
}

/** 考勤统计汇总。 */
export async function fetchAttendanceSummary(params: {
  employeeId: string
  startDate: string
  endDate: string
}) {
  return http.get<AttendanceSummary, AttendanceSummary>('/attendance/summary', {
    params: {
      employee_id: params.employeeId,
      start_date: params.startDate,
      end_date: params.endDate,
    },
  })
}

/** 考核记录详情（评分页主数据源）。 */
export async function fetchAssessmentRecord(recordId: string) {
  return http.get<AssessmentRecordDetail, AssessmentRecordDetail>(
    `/assessment/records/${recordId}`,
  )
}

// ---------------------------------------------------------------------------
// 考勤同步（HR / 管理员）
// ---------------------------------------------------------------------------

/** 一次考勤同步的结果（后端 `AttendanceSyncReport.as_dict()`）。 */
export interface AttendanceSyncResult {
  start_date: string
  end_date: string
  employee_count: number
  task_count: number
  inserted: number
  updated: number
  anomaly_counts: Record<string, number>
  skipped_users: string[]
  errors: string[]
}

/** 每日考勤同步调度器运行态（`GET /attendance/scheduler`）。 */
export interface AttendanceSchedulerStatus {
  enabled: boolean
  running: boolean
  hour: number
  minute: number
  lookbackDays: number
  started: boolean
  lastRunAt: string | null
  lastFinishedAt: string | null
  lastResult: unknown
  lastError: string
  lastRunDate: string | null
  runCount: number
  skipCount: number
  consecutiveFailures: number
}

/**
 * 触发一次考勤同步。
 *
 * ⚠️ 同步是**同步执行**的：后端要逐个窗口调飞书，30 天 × 上百人可能超过
 * 默认 15s 超时 ⇒ 这里单独放宽到 3 分钟，避免浏览器先断开、后端仍在写库。
 */
export async function triggerAttendanceSync(params: {
  startDate: string
  endDate: string
}) {
  return http.post<AttendanceSyncResult, AttendanceSyncResult>(
    '/attendance/sync',
    {
      start_date: params.startDate,
      end_date: params.endDate,
      generate_evidence: true,
      need_overtime_result: true,
    },
    { timeout: 180_000 },
  )
}

/** 查询每日考勤同步调度器状态。 */
export async function fetchAttendanceSchedulerStatus() {
  return http.get<AttendanceSchedulerStatus, AttendanceSchedulerStatus>(
    '/attendance/scheduler',
  )
}

// ---------------------------------------------------------------------------
// 工作台「考勤记录」板块（需求 2026-12-07）
// ---------------------------------------------------------------------------

/** 当前用户能看到的数据范围。 */
export type AttendanceScope = 'self' | 'team' | 'all'

/** 可见范围内的员工（用于筛选下拉）。 */
export interface VisibleAttendanceEmployee {
  id: string
  name: string
  position: string | null
  department_name: string | null
  is_self: boolean
}

/** 一条考勤明细。 */
export interface VisibleAttendanceRecord {
  id: string
  employee_id: string
  employee_name: string
  department_name: string
  work_date: string
  shift_seq: number
  task_shift_type: number
  /** 班次时间段，如 `09:00-18:00`；无排班/未配置为 null */
  shift_time: string | null
  check_in_result: string | null
  check_out_result: string | null
  check_in_time: number | null
  check_out_time: number | null
  check_in_location: string | null
  check_out_location: string | null
  is_field: boolean
  anomaly_types: string[]
  as_of: string | null
}

/** `GET /attendance/visible-records` 的返回体。 */
export interface VisibleAttendancePage {
  scope: AttendanceScope
  scope_label: string
  can_view_all: boolean
  employees: VisibleAttendanceEmployee[]
  records: VisibleAttendanceRecord[]
  total: number
  page: number
  page_size: number
  date_range: { start: string; end: string }
  disclaimer: string
}

/**
 * 工作台考勤明细（按角色限定可见范围）。
 *
 * 权限由后端判定：员工本人 / 汇报线下属 / HR 与管理员全部。
 * 前端**不**自行拼 employee_id 越权查询，只展示后端返回的范围。
 */
export async function fetchVisibleAttendanceRecords(params: {
  startDate: string
  endDate: string
  employeeId?: string
  page?: number
  pageSize?: number
}) {
  return http.get<VisibleAttendancePage, VisibleAttendancePage>(
    '/attendance/visible-records',
    {
      params: {
        start_date: params.startDate,
        end_date: params.endDate,
        employee_id: params.employeeId || undefined,
        page: params.page ?? 1,
        page_size: params.pageSize ?? 50,
      },
    },
  )
}

// ---------------------------------------------------------------------------
// 考勤异常次日提醒（2026-12-11）
// ---------------------------------------------------------------------------

export type AttendanceNoticeStatusValue =
  | 'pending'
  | 'sending'
  | 'sent'
  | 'failed'
  | 'skipped_no_open_id'
  | 'skipped_corrected'

export interface AttendanceNoticeStatus {
  enabled: boolean
  running: boolean
  hour: number
  minute: number
  catchupDays: number
  maxAttempts: number
  started: boolean
  lastRunAt: string | null
  lastFinishedAt: string | null
  lastResult: string | null
  lastError: string
  lastWorkDate: string | null
  lastSummary: {
    candidates?: number
    sent?: number
    failed?: number
    skipped?: number
  }
  consecutiveFailures: number
  runCount: number
  skipCount: number
}

export interface AttendanceNoticeAnomalyEntry {
  shiftSeq: number
  taskShiftType: number
  shift: string | null
  types: string[]
}

export interface AttendanceNoticeLogItem {
  id: number
  workDate: string
  employeeId: string
  employeeName: string
  departmentName: string
  status: AttendanceNoticeStatusValue
  attempts: number
  sentAt: string | null
  lastError: string | null
  anomalyDetail: AttendanceNoticeAnomalyEntry[]
}

export interface AttendanceNoticeLogs {
  items: AttendanceNoticeLogItem[]
  total: number
  page: number
  pageSize: number
}

export async function fetchAttendanceNoticeStatus() {
  return http.get<AttendanceNoticeStatus, AttendanceNoticeStatus>(
    '/attendance/anomaly-notice/status',
  )
}

export async function fetchAttendanceNoticeLogs(
  params: {
    workDate?: string
    status?: string
    page?: number
    pageSize?: number
  } = {},
) {
  return http.get<AttendanceNoticeLogs, AttendanceNoticeLogs>(
    '/attendance/anomaly-notice/logs',
    {
      params: {
        workDate: params.workDate || undefined,
        status: params.status || undefined,
        page: params.page ?? 1,
        pageSize: params.pageSize ?? 20,
      },
    },
  )
}

// ── 周期提醒 / 月度核对（2026-12-14）─────────────────────────

export interface AttendancePeriodNoticeStatus {
  enabled: boolean
  running: boolean
  hour: number
  weeklyWeekday: number
  monthlyDay: number
  reconcileDay: number
  deadlineDay: number
  lockAfterDays: number
  catchupDays: number
  started: boolean
  lastRunAt: string | null
  lastFinishedAt: string | null
  lastResult: string | null
}

export interface AttendancePeriodNoticeLogItem {
  id: number
  noticeType: 'weekly' | 'monthly' | 'reconcile'
  periodKey: string
  periodStart: string | null
  periodEnd: string | null
  employeeId: string
  employeeName: string
  status: AttendanceNoticeStatusValue
  attempts: number
  sentAt: string | null
  lastError: string | null
  absentDays: number | null
  totalDays: number | null
}

export interface AttendancePeriodNoticeLogs {
  items: AttendancePeriodNoticeLogItem[]
  total: number
  page: number
  pageSize: number
}

export type AttendanceReconcileStatusValue =
  | 'pending'
  | 'confirmed'
  | 'disputed'
  | 'reminded'
  | 'locked'

export interface AttendanceReconcileItem {
  employeeId: string
  employeeName: string
  departmentName: string
  status: AttendanceReconcileStatusValue
  confirmedAt: string | null
  remindSentAt: string | null
  lockedAt: string | null
  disputeCount: number
}

export interface AttendanceReconcileSummary {
  pending: number
  confirmed: number
  disputed: number
  reminded: number
  locked: number
}

export interface AttendanceReconcileResult {
  periodKey: string
  summary: AttendanceReconcileSummary
  items: AttendanceReconcileItem[]
}

export interface AttendanceDisputeItem {
  id: number
  employeeId: string
  employeeName: string
  workDate: string
  reason: string
  note: string | null
  source: 'card' | 'chat'
  status: 'pending' | 'handled' | 'rejected'
  handledAt: string | null
}

export interface AttendanceDisputeList {
  items: AttendanceDisputeItem[]
  total: number
  page: number
  pageSize: number
}

export async function fetchAttendancePeriodNoticeStatus() {
  return http.get<AttendancePeriodNoticeStatus, AttendancePeriodNoticeStatus>(
    '/attendance/period-notice/status',
  )
}

export async function fetchAttendancePeriodNoticeLogs(
  params: {
    noticeType?: string
    periodKey?: string
    page?: number
    pageSize?: number
  } = {},
) {
  return http.get<AttendancePeriodNoticeLogs, AttendancePeriodNoticeLogs>(
    '/attendance/period-notice/logs',
    {
      params: {
        noticeType: params.noticeType || undefined,
        periodKey: params.periodKey || undefined,
        page: params.page ?? 1,
        pageSize: params.pageSize ?? 20,
      },
    },
  )
}

export async function fetchAttendanceReconcile(periodKey: string) {
  return http.get<AttendanceReconcileResult, AttendanceReconcileResult>(
    '/attendance/reconcile',
    { params: { periodKey } },
  )
}

export async function remindAttendanceReconcile(periodKey: string) {
  return http.post<{ sent: number; failed: number; skipped: number }, { sent: number; failed: number; skipped: number }>(
    '/attendance/reconcile/remind',
    { periodKey },
  )
}

export async function lockAttendanceReconcile(periodKey: string) {
  return http.post<{ locked: number }, { locked: number }>('/attendance/reconcile/lock', {
    periodKey,
  })
}

export async function fetchAttendanceDisputes(
  params: { periodKey: string; status?: string; page?: number; pageSize?: number },
) {
  return http.get<AttendanceDisputeList, AttendanceDisputeList>(
    '/attendance/reconcile/disputes',
    {
      params: {
        periodKey: params.periodKey,
        status: params.status || undefined,
        page: params.page ?? 1,
        pageSize: params.pageSize ?? 50,
      },
    },
  )
}

// ---------------------------------------------------------------------------
// 【考勤管理】独立板块（需求 2026-12-17，仅 HR / 管理员）
// ---------------------------------------------------------------------------

/** 考勤管理看板顶部统计。 */
export interface AttendanceManagementSummary {
  expected_count: number
  actual_count: number
  attendance_rate: number
  absence_rate: number
  late_count: number
  early_leave_count: number
  absent_count: number
  missing_punch_count: number
  total_work_hours: number
  /** 当日休假总人数 = 休息日 + 事假 + 年假 */
  leave_count: number
  rest_day_count: number
  personal_leave_count: number
  annual_leave_count: number
}

/** 各部门工时分布 / 迟到统计。 */
export interface AttendanceDepartmentStat {
  department_id: string | null
  department_name: string
  total_hours?: number
  late_count?: number
  employee_count: number
}

/** 部门出勤率 / 缺勤率统计。 */
export interface AttendanceDepartmentAttendanceStat {
  department_id: string | null
  department_name: string
  expected_count: number
  actual_count: number
  absent_count: number
  attendance_rate: number
  absence_rate: number
  late_count: number
  early_leave_count: number
  missing_punch_count: number
  total_hours: number
}

/** 当日考勤异常员工。 */
export interface AttendanceAbnormalEmployee {
  employee_id: string
  employee_name: string
  department_id: string | null
  department_name: string
  work_date: string
  status: string
  anomaly_types: string[]
  check_in_time: number | null
  check_out_time: number | null
  work_hours: number
}

/** 工时排行榜条目。 */
export interface AttendanceRankingItem {
  employee_id: string
  employee_name: string
  department_id: string | null
  department_name: string
  work_hours: number
}

/** 明细考勤记录。 */
export interface AttendanceManagementRecord {
  id: string
  employee_id: string
  employee_name: string
  department_id: string | null
  department_name: string
  work_date: string
  shift_seq: number
  task_shift_type: number
  /** 班次时间段，如 `09:00-18:00`；无排班/未配置为 null */
  shift_time: string | null
  check_in_result: string | null
  check_out_result: string | null
  check_in_time: number | null
  check_out_time: number | null
  check_in_location: string | null
  check_out_location: string | null
  is_field: boolean
  anomaly_types: string[]
  work_hours: number
  status: string
}

/** 指标卡片下钻名单行。 */
export interface AttendanceDrilldownRow {
  employee_id: string
  employee_name: string
  department_id: string | null
  department_name: string
  position: string
  shift_time: string | null
  check_in_time: number | null
  check_out_time: number | null
  anomaly_detail: string
  /** 仅「当日休假」名单：休息日 / 事假 / 年假 */
  leave_type?: string
  leave_time?: string
}

/** 指标卡片下钻指标 key（与 summary 字段一致）。 */
export type AttendanceDrilldownMetric =
  | 'attendance_rate'
  | 'absence_rate'
  | 'expected_count'
  | 'actual_count'
  | 'late_count'
  | 'early_leave_count'
  | 'absent_count'
  | 'missing_punch_count'
  | 'leave_count'

/** 【考勤管理】看板响应。 */
export interface AttendanceManagementDashboard {
  date: string
  department_id: string | null
  departments: { id: string; name: string }[]
  summary: AttendanceManagementSummary
  department_hours: AttendanceDepartmentStat[]
  department_late_stats: AttendanceDepartmentStat[]
  department_attendance_stats: AttendanceDepartmentAttendanceStat[]
  abnormal_employees: AttendanceAbnormalEmployee[]
  work_hours_ranking: AttendanceRankingItem[]
  records: AttendanceManagementRecord[]
  drilldowns: Record<AttendanceDrilldownMetric, AttendanceDrilldownRow[]>
  schedule_fallback: boolean
  schedule_fallback_employee_count: number
  schedule_fallback_notice: string | null
  disclaimer: string
}

/** 查询某天 / 某部门的考勤管理看板。 */
export async function fetchAttendanceManagementDashboard(params: {
  date?: string
  departmentId?: string | null
}) {
  return http.get<AttendanceManagementDashboard, AttendanceManagementDashboard>(
    '/attendance/management/dashboard',
    {
      params: {
        date: params.date || undefined,
        department_id: params.departmentId || undefined,
      },
    },
  )
}

// ---------------------------------------------------------------------------
// 【多部门差异化考勤规则】配置（2026-12-18）
// ---------------------------------------------------------------------------

export type AttendanceRuleType =
  | 'flex_time'
  | 'fixed_time'
  | 'monthly_buffer'
  | 'hours_only'
  | 'exempt'
  | 'shift_flex'

export interface AttendanceLateBuffer {
  max_count: number
  max_minutes: number
}

export interface AttendanceRuleDepartmentBinding {
  department_id: string
  department_name?: string
  leader_exempt: boolean
}

export interface AttendanceDepartmentRuleItem {
  id?: number
  rule_key: string
  rule_name: string
  rule_type: AttendanceRuleType
  config: {
    start?: string
    end?: string
    late_grace_until?: string
    required_minutes?: number
    late_buffer?: AttendanceLateBuffer
    leader_late_buffer?: AttendanceLateBuffer
    early_buffer?: { threshold_minutes: number }
    position_shifts?: Record<string, { start: string; end: string }>
    positions?: string[]
    [key: string]: unknown
  }
  enabled: boolean
  sort_order: number
  departments: AttendanceRuleDepartmentBinding[]
}

export interface AttendanceRuleDepartmentOption {
  id: string
  name: string
  parent_id?: string | null
}

export interface AttendanceRulesResponse {
  rules: AttendanceDepartmentRuleItem[]
  departments: AttendanceRuleDepartmentOption[]
  unassigned_departments: AttendanceRuleDepartmentOption[]
}

export async function fetchAttendanceRules() {
  return http.get<AttendanceRulesResponse, AttendanceRulesResponse>(
    '/attendance/rules',
  )
}

export async function saveAttendanceRules(payload: {
  rules: AttendanceDepartmentRuleItem[]
}) {
  return http.put<AttendanceRulesResponse, AttendanceRulesResponse>(
    '/attendance/rules',
    payload,
  )
}

export interface AttendanceRestRule {
  id: number
  scopeType: 'department' | 'position' | 'employee'
  scopeId: string
  scopeName: string
  restMode: 'weekly' | 'alternating' | 'schedule' | 'fixed'
  restWeekday: number
  bigRestWeekdays: number[]
  smallRestWeekdays: number[]
  fixedRestDays: number
  anchorDate: string | null
  anchorBig: boolean
}

export interface AttendanceSettings {
  restMode: 'weekly' | 'schedule' | 'fixed'
  restWeekday: number
  fixedRestDays: number
  defaultDailyHours: number
  noShiftDepartmentIds: string[]
  noShiftDepartmentNames: Record<string, string>
  noShiftFromEnv: boolean
  restRules: AttendanceRestRule[]
  updatedBy: string | null
  updatedAt: string | null
}

export async function fetchAttendanceSettings() {
  return http.get<AttendanceSettings, AttendanceSettings>('/attendance/settings')
}

export async function saveAttendanceSettings(payload: {
  restMode: AttendanceSettings['restMode']
  restWeekday: number
  fixedRestDays: number
  defaultDailyHours: number
  noShiftDepartmentIds: string[]
}) {
  return http.put<AttendanceSettings, AttendanceSettings>('/attendance/settings', payload)
}

export async function saveAttendanceRestRule(payload: {
  scopeType: 'department' | 'position' | 'employee'
  scopeId: string
  restMode: AttendanceRestRule['restMode']
  restWeekday: number
  bigRestWeekdays: number[]
  smallRestWeekdays: number[]
  fixedRestDays: number
  anchorDate: string
  anchorBig: boolean
}) {
  return http.post<AttendanceSettings, AttendanceSettings>('/attendance/settings/rest-rules', payload)
}

export async function deleteAttendanceRestRule(ruleId: number) {
  return http.delete<AttendanceSettings, AttendanceSettings>(`/attendance/settings/rest-rules/${ruleId}`)
}

// ── 余休结转（2027-01-02）：月度核对审核通过后，余休天数按每日工时换算为小时结转到次月 ──

export interface AttendanceRestBalanceItem {
  employee_id: string
  employee_name: string
  department_id: string | null
  department_name: string
  source_period_key: string
  period_key: string
  carry_days: number
  daily_hours: number
  carry_hours: number
  leave_days: number
  deducted_hours: number
  remaining_hours: number
  approved_by: string
  approved_at: string | null
}

export interface AttendanceRestBalanceList {
  periodKey: string
  items: AttendanceRestBalanceItem[]
  total: number
}

export interface AttendanceRestCarryApproveResult {
  period_key: string
  target_period_key: string
  approved: number
  skipped_unconfirmed: number
  skipped_existing: number
  skipped_inactive: number
}

export async function approveAttendanceReconcile(periodKey: string) {
  return http.post<AttendanceRestCarryApproveResult, AttendanceRestCarryApproveResult>(
    '/attendance/reconcile/approve',
    { periodKey },
  )
}

export async function fetchAttendanceRestBalances(periodKey: string) {
  return http.get<AttendanceRestBalanceList, AttendanceRestBalanceList>(
    '/attendance/rest-balances',
    { params: { periodKey } },
  )
}

/** 由周期键取次月周期键（2026-12 → 2027-01）。 */
export function nextPeriodKey(periodKey: string): string {
  const [year, month] = periodKey.split('-').map((part) => Number(part))
  if (!year || !month) return periodKey
  return month === 12 ? `${year + 1}-01` : `${year}-${String(month + 1).padStart(2, '0')}`
}
