<template>
  <div class="field-editor">
    <p v-if="readonly" class="field-editor-readonly">
      通用字段由 HR 配置，部门负责人不可修改。
    </p>

    <div class="field-row field-row-head">
      <span class="col-handle">拖动</span>
      <span>字段名</span>
      <span>类型</span>
      <span>选项（单选/多选）</span>
      <span>提示语</span>
      <span class="col-center">必填</span>
      <span class="col-center">表格列</span>
      <span class="col-center">操作</span>
    </div>

    <div
      v-for="(row, index) in rows"
      :key="row.key ?? `new-${index}`"
      class="field-row"
      :class="{ 'field-row-dragging': dragIndex === index }"
      :draggable="!readonly"
      @dragstart="startDrag(index)"
      @dragover.prevent
      @drop="dropAt(index)"
      @dragend="dragIndex = null"
    >
      <span class="col-handle" :title="isInherited(row) ? '继承自通用模板，不能删' : '可拖动排序'">
        {{ isInherited(row) ? '通用' : '⋮⋮' }}
      </span>

      <el-input
        v-model="row.title"
        maxlength="32"
        placeholder="例如：本周完成"
        :disabled="readonly"
      />

      <el-select
        v-model="row.type"
        :disabled="readonly || isInherited(row)"
        style="width: 100%"
      >
        <el-option
          v-for="option in FIELD_TYPE_OPTIONS"
          :key="option.value"
          :label="option.label"
          :value="option.value"
        />
      </el-select>

      <el-input
        v-model="row.optionsText"
        maxlength="500"
        :disabled="readonly || (row.type !== 'select' && row.type !== 'multiselect')"
        :placeholder="row.type === 'select' || row.type === 'multiselect' ? '优秀、良好、差' : '—'"
      />

      <el-input
        v-model="row.placeholder"
        maxlength="200"
        placeholder="输入框里的灰色提示"
        :disabled="readonly"
      />

      <span class="col-center">
        <el-switch v-model="row.required" :disabled="readonly" />
      </span>

      <span class="col-center">
        <el-switch
          v-model="row.sheetColumn"
          :disabled="readonly || row.type === 'metric_table' || general || isInherited(row)"
        />
      </span>

      <span class="col-center">
        <el-button
          link
          type="primary"
          :disabled="readonly || index === 0"
          @click="moveField(index, -1)"
        >
          ↑
        </el-button>
        <el-button
          link
          type="primary"
          :disabled="readonly || index === rows.length - 1"
          @click="moveField(index, 1)"
        >
          ↓
        </el-button>
        <el-button
          link
          type="danger"
          :disabled="readonly || isInherited(row)"
          @click="removeField(index)"
        >
          删除
        </el-button>
      </span>
    </div>

    <p v-if="!rows.length" class="field-editor-empty">
      {{ readonly ? '暂无通用字段。' : '还没有字段，点下面按钮加一个。' }}
    </p>

    <el-button v-if="!readonly" style="margin-top: 8px" @click="addField">
      {{ general ? '+ 添加通用字段' : '+ 添加部门字段' }}
    </el-button>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { FIELD_TYPE_OPTIONS } from '@/api/weeklyReportSettings'
import type { EditableField } from './weeklyReportFields'

const props = withDefaults(
  defineProps<{
    /** 直接改父组件里的数组元素（整表覆盖保存，不需要 emit）。 */
    rows: EditableField[]
    /** 通用模板编辑器：字段都是通用字段，没有「表格列」概念。 */
    general: boolean
    /** 部门负责人只能看通用字段，不能改（由 HR 统一配置）。 */
    readonly?: boolean
  }>(),
  { readonly: false },
)

const dragIndex = ref<number | null>(null)

function startDrag(index: number) {
  if (props.readonly) return
  dragIndex.value = index
}

/** 部门模板里继承来的通用字段：标题/必填/顺序可改，类型与删除不可改。 */
function isInherited(row: EditableField): boolean {
  return row.source === 'general'
}

function addField() {
  if (props.readonly) return
  props.rows.push({
    title: '',
    placeholder: '',
    required: false,
    type: 'text',
    optionsText: '',
    sheetColumn: false,
    source: props.general ? 'general' : 'department',
  })
}

function removeField(index: number) {
  if (props.readonly || isInherited(props.rows[index]!)) return
  props.rows.splice(index, 1)
}

function moveField(index: number, delta: number) {
  if (props.readonly) return
  const target = index + delta
  if (target < 0 || target >= props.rows.length) return
  const [row] = props.rows.splice(index, 1)
  props.rows.splice(target, 0, row!)
}

function dropAt(index: number) {
  if (props.readonly) return
  const from = dragIndex.value
  dragIndex.value = null
  if (from === null || from === index) return
  const [row] = props.rows.splice(from, 1)
  props.rows.splice(index, 0, row!)
}
</script>

<style scoped>
.field-row {
  display: grid;
  grid-template-columns:
    44px minmax(120px, 1fr) 104px minmax(130px, 1.1fr) minmax(140px, 1.3fr) 56px 56px 128px;
  gap: 8px;
  align-items: center;
  padding: 6px 0;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.field-row-head {
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-secondary);
}

.field-row-dragging {
  opacity: 0.5;
}

.col-handle {
  color: var(--el-text-color-placeholder);
  cursor: grab;
  font-size: 12px;
  user-select: none;
}

.col-center {
  display: flex;
  justify-content: center;
  align-items: center;
  gap: 2px;
}

.field-editor-empty {
  margin: 12px 0 0;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}

.field-editor-readonly {
  margin: 0 0 10px;
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--el-fill-color-light);
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
</style>
