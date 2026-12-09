/**
 * 周报字段编辑用的共享类型与纯函数（2026-12-09）。
 *
 * 「通用字段模板」和「部门模板」用的是同一套字段结构，编辑表格也共用
 * `WeeklyReportFieldEditor.vue`，所以把行结构、选项解析、payload 构造放这里，
 * 避免两个页面各写一份导致口径不一致。
 */
import {
  FIELD_TYPE_OPTIONS,
  type SaveFieldPayload,
  type WeeklyReportField,
  type WeeklyReportFieldType,
} from '@/api/weeklyReportSettings'

/** 编辑态的一行字段：选项用文本编辑，提交时再拆成数组。 */
export interface EditableField {
  /** 空 = 新字段；已有字段的 key 改名不换，历史内容不断。 */
  key?: string
  title: string
  placeholder: string
  required: boolean
  type: WeeklyReportFieldType
  /** 单选 / 多选的可选项，界面上用顿号或逗号分隔编辑。 */
  optionsText: string
  /** 表格版里是否作为额外列（后端只认部门字段）。 */
  sheetColumn: boolean
  /** 后端合并后返回：通用字段 / 部门字段。 */
  source?: 'general' | 'department'
}

/** 顿号 / 逗号 / 分号 / 换行都当分隔符。 */
export function splitOptions(text: string): string[] {
  return text
    .split(/[、,，;；\n]+/)
    .map((item) => item.trim())
    .filter(Boolean)
}

export function typeLabel(type: WeeklyReportFieldType): string {
  return FIELD_TYPE_OPTIONS.find((item) => item.value === type)?.label ?? '长文本'
}

export function toEditableField(field: WeeklyReportField): EditableField {
  return {
    key: field.key,
    title: field.title,
    placeholder: field.placeholder,
    required: field.required,
    type: field.type,
    optionsText: (field.options ?? []).join('、'),
    sheetColumn: Boolean(field.sheetColumn),
    source: field.source,
  }
}

/** 原地替换（保持引用不变，父组件的 reactive / computed 才不会断）。 */
export function applyFields(target: EditableField[], fields: WeeklyReportField[]) {
  target.splice(0, target.length, ...fields.map(toEditableField))
}

export function buildFieldPayload(rows: EditableField[]): SaveFieldPayload[] {
  return rows
    .filter((row) => row.title.trim())
    .map((row, index) => {
      const options =
        row.type === 'select' || row.type === 'multiselect' ? splitOptions(row.optionsText) : []
      return {
        // 已有字段带 key ⇒ 改名不换 key，历史文字不断
        key: row.key,
        title: row.title.trim(),
        placeholder: row.placeholder.trim(),
        required: row.required,
        type: row.type,
        options,
        sortOrder: index,
        sheetColumn: row.type === 'metric_table' ? false : row.sheetColumn,
      }
    })
}
