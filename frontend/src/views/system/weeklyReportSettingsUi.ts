import type { WeeklyReportTemplateType } from '@/api/weeklyReport'

export interface WeeklyReportTemplateOption {
  value: WeeklyReportTemplateType
  label: string
}

export interface WeeklyReportSettingsScope {
  /** HR / 系统管理员：主管 + 员工两类模板都能维护，也能列部门。 */
  canManage: boolean
  /** 部门负责人：只能维护本部门的员工模板。 */
  canManageEmployeeTemplate: boolean
  /** 只有 HR / 系统管理员看得到模板类型切换。 */
  showTemplateTypeSwitch: boolean
  /** 当前角色可选的模板类型（主管固定员工周报，只有一个选项）。 */
  reportTypeOptions: WeeklyReportTemplateOption[]
  /** 进页面时默认选中的模板类型。 */
  defaultReportType: WeeklyReportTemplateType
}

const DEPARTMENT_OPTION: WeeklyReportTemplateOption = {
  value: 'department',
  label: '主管周报',
}

const EMPLOYEE_OPTION: WeeklyReportTemplateOption = {
  value: 'employee',
  label: '员工周报',
}

export function resolveSettingsScope(
  permissions: readonly string[],
): WeeklyReportSettingsScope {
  const canManage = permissions.includes('system:weekly-report:manage')
  const canManageEmployeeTemplate =
    canManage || permissions.includes('weekly-report:employee-template:manage')

  return {
    canManage,
    canManageEmployeeTemplate,
    showTemplateTypeSwitch: canManage,
    reportTypeOptions: canManage
      ? [DEPARTMENT_OPTION, EMPLOYEE_OPTION]
      : canManageEmployeeTemplate
        ? [EMPLOYEE_OPTION]
        : [],
    defaultReportType: canManage ? 'department' : 'employee',
  }
}

export function isReportTypeAllowed(
  scope: WeeklyReportSettingsScope,
  reportType: WeeklyReportTemplateType,
): boolean {
  return scope.reportTypeOptions.some((option) => option.value === reportType)
}

/** `/auth/me` 里与部门相关的字段（无部门时后端返回 null）。 */
export interface SettingsUserIdentity {
  deptId?: string | null
  departmentName?: string | null
}

export interface OwnDepartment {
  departmentId: string
  departmentName: string
}

/**
 * 部门负责人只能维护「自己部门」的员工模板，但 `GET /departments` 对
 * 负责人是 403 ⇒ 必须从登录用户身上解析部门 id。
 */
export function resolveOwnDepartment(
  user: SettingsUserIdentity | null | undefined,
): OwnDepartment | null {
  const departmentId = user?.deptId?.trim()
  if (!departmentId) return null
  return {
    departmentId,
    departmentName: user?.departmentName?.trim() || '本部门',
  }
}

export type SettingsInitPlan =
  | { mode: 'manager'; reportType: 'department' }
  | {
      mode: 'leader'
      reportType: 'employee'
      departmentId: string
      departmentName: string
    }
  | { mode: 'no-department'; reportType: 'employee' }

/**
 * 页面初始化路径的唯一判定点：
 * - HR / 管理员 → 部门列表 + 通用模板；
 * - 负责人且有部门 → 只读本部门配置；
 * - 负责人但无部门 → 明确提示，不发任何部门列表请求。
 */
export function buildSettingsInitPlan(
  scope: WeeklyReportSettingsScope,
  user: SettingsUserIdentity | null | undefined,
): SettingsInitPlan {
  if (scope.canManage) return { mode: 'manager', reportType: 'department' }

  const ownDepartment = resolveOwnDepartment(user)
  if (!ownDepartment) return { mode: 'no-department', reportType: 'employee' }

  return {
    mode: 'leader',
    reportType: 'employee',
    departmentId: ownDepartment.departmentId,
    departmentName: ownDepartment.departmentName,
  }
}

export const REMINDER_WEEKDAYS: ReadonlyArray<{ value: number; label: string }> = [
  { value: 1, label: '周一' },
  { value: 2, label: '周二' },
  { value: 3, label: '周三' },
  { value: 4, label: '周四' },
  { value: 5, label: '周五' },
  { value: 6, label: '周六' },
  { value: 7, label: '周日' },
]

export function reminderWeekdayLabel(value: number): string {
  return REMINDER_WEEKDAYS.find((day) => day.value === value)?.label ?? ''
}
