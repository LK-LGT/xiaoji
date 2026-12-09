/**
 * 周报模板设置 API（2026-12-09）。
 *
 * 管理员在后台配置「周报模板」：
 * - **通用字段**：所有部门继承，部门可改标题/提示语/必填/顺序，不能删；
 * - **部门字段**：部门自己加，可作表格版额外列；
 * - **指标**：表格版「本周实际」的那几行。
 *
 * ⚠️ 两态：**保存草稿**只写库不下发，点**发布**才生成新版本、主管端才生效
 * （2026-12-09 用户口径：「应该是发布才生效」）。
 *
 * ⚠️ **路径不带 `/v1`** —— vite 代理会重写（见 `vite.config.ts`）。
 */
import { http } from './http'

/** 字段类型：长文本 / 数字 / 单选 / 多选 / 指标表格。 */
export type WeeklyReportFieldType =
  | 'text'
  | 'number'
  | 'select'
  | 'multiselect'
  | 'metric_table'

export const FIELD_TYPE_OPTIONS: Array<{
  value: WeeklyReportFieldType
  label: string
}> = [
  { value: 'text', label: '长文本' },
  { value: 'number', label: '数字' },
  { value: 'select', label: '单选' },
  { value: 'multiselect', label: '多选' },
  { value: 'metric_table', label: '指标表格' },
]

export interface WeeklyReportMetric {
  id: number
  /** 稳定 ID：改名 / 调目标都不换，历史趋势按它对齐。 */
  metricKey: string
  name: string
  target: string
  unit: string
  sortOrder: number
  active: boolean
}

/** 周报模板里的一个字段（管理员可增删、改标题/类型/选项/必填/顺序）。 */
export interface WeeklyReportField {
  /** 空 = 新字段；已有字段的 key 改名不换。 */
  key: string
  title: string
  placeholder: string
  required: boolean
  type: WeeklyReportFieldType
  /** 单选 / 多选的可选项。 */
  options: string[]
  sortOrder: number
  /** 表格版里是否作为额外列（如直播部「场次/主播」）。 */
  sheetColumn: boolean
  /** 后端合并后返回：通用字段 / 部门字段。 */
  source?: 'general' | 'department'
}

/** 兼容旧名字（旧代码按「文字版段落」理解）。 */
export type WeeklyReportTextSection = WeeklyReportField

export interface WeeklyReportDeptConfig {
  departmentId: string
  departmentName: string
  enabled: boolean
  /** 部门额外列，如直播部的 ["场次", "主播"]。 */
  extraColumns: string[]
  /** 合并后的字段表（通用字段 + 部门字段，主管端看到的就是这串）。 */
  fields: WeeklyReportField[]
  /** 兼容旧字段名，内容同 fields。 */
  textSections: WeeklyReportField[]
  /** 通用字段（只读，提示「继承自通用模板」）。 */
  generalFields: WeeklyReportField[]
  metrics: WeeklyReportMetric[]
  /** 最新发布版本号；null = 从未发布。 */
  publishedVersion: number | null
  publishedAt: string | null
  /** 草稿与最新发布版本不一致（改完没发布）。 */
  hasUnpublishedChanges: boolean
  /** 主管端读的配置才有：是否已有发布版本。 */
  published?: boolean
}

export interface WeeklyReportDeptSummary {
  departmentId: string
  departmentName: string
  enabled: boolean
  extraColumns: string[]
  metricCount: number
  fieldCount: number
  publishedVersion: number | null
  hasUnpublishedChanges: boolean
}

/** 通用字段模板（所有部门继承的那一层）。 */
export interface WeeklyReportGeneralConfig {
  fields: WeeklyReportField[]
  publishedVersion: number | null
  publishedAt: string | null
  hasUnpublishedChanges: boolean
}

export interface SaveFieldPayload {
  key?: string
  title: string
  placeholder?: string
  required?: boolean
  type?: WeeklyReportFieldType
  options?: string[]
  sortOrder?: number
  sheetColumn?: boolean
}

export interface SaveDeptConfigPayload {
  extraColumns: string[]
  fields: SaveFieldPayload[]
  metrics: Array<{
    metricKey?: string
    name: string
    target?: string
    unit?: string
    active?: boolean
  }>
  enabled?: boolean
}

type DeptConfigResponse = { item: WeeklyReportDeptConfig }
type GeneralConfigResponse = { item: WeeklyReportGeneralConfig }

export const weeklyReportSettingsApi = {
  /** 所有部门的配置概览（后台左侧列表）。 */
  listDepartments: () =>
    http.get<{ items: WeeklyReportDeptSummary[] }, { items: WeeklyReportDeptSummary[] }>(
      '/weekly-report-settings/departments',
    ),

  /** 某部门的完整配置（草稿内容 + 发布状态）。 */
  getDepartment: (departmentId: string) =>
    http.get<DeptConfigResponse, DeptConfigResponse>(
      `/weekly-report-settings/departments/${encodeURIComponent(departmentId)}`,
    ),

  /** 整部门覆盖保存**草稿**（不生效，要再调 publishDepartment）。 */
  saveDepartment: (departmentId: string, payload: SaveDeptConfigPayload) =>
    http.put<DeptConfigResponse, DeptConfigResponse>(
      `/weekly-report-settings/departments/${encodeURIComponent(departmentId)}`,
      payload,
    ),

  /** 把草稿发布成新版本 —— 主管端这时才看到新维度。 */
  publishDepartment: (departmentId: string) =>
    http.post<DeptConfigResponse, DeptConfigResponse>(
      `/weekly-report-settings/departments/${encodeURIComponent(departmentId)}/publish`,
      {},
    ),

  /** 通用字段模板（全局一份）。 */
  getGeneral: () =>
    http.get<GeneralConfigResponse, GeneralConfigResponse>(
      '/weekly-report-settings/general',
    ),

  /** 保存通用字段**草稿**（不生效，要再调 publishGeneral）。 */
  saveGeneral: (fields: SaveFieldPayload[]) =>
    http.put<GeneralConfigResponse, GeneralConfigResponse>(
      '/weekly-report-settings/general',
      { fields },
    ),

  /** 发布通用字段 —— 所有部门下一屏都会带上这次的改动。 */
  publishGeneral: () =>
    http.post<GeneralConfigResponse, GeneralConfigResponse>(
      '/weekly-report-settings/general/publish',
      {},
    ),

  /** 主管端：读自己部门的**已发布**配置（登录即可）。 */
  getMyConfig: () =>
    http.get<DeptConfigResponse, DeptConfigResponse>('/weekly-report-settings/my'),
}
