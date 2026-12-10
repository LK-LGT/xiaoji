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
