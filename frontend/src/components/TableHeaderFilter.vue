<template>
  <el-popover
    v-model:visible="visible"
    trigger="click"
    placement="bottom-start"
    :width="248"
    popper-class="table-header-filter-popper"
    @show="onShow"
  >
    <template #reference>
      <button
        type="button"
        class="header-filter-trigger"
        :class="{ 'is-active': selectedCount !== null, 'is-open': visible }"
        :aria-label="`筛选${label}`"
        :title="`筛选${label}`"
      >
        <span class="header-filter-label">{{ label }}</span>
        <el-icon class="header-filter-arrow"><ArrowDown /></el-icon>
      </button>
    </template>

    <div class="header-filter-panel">
      <div class="header-filter-panel-head">
        <span class="header-filter-panel-title">筛选 · {{ label }}</span>
        <span class="header-filter-panel-state">
          {{ selectedCount === null ? `全部 ${options.length} 项` : `已选 ${selectedCount} 项` }}
        </span>
      </div>
      <el-input
        v-if="options.length > searchThreshold"
        v-model="keyword"
        size="small"
        clearable
        placeholder="搜索选项"
        :prefix-icon="Search"
      />
      <div class="header-filter-panel-actions">
        <el-button link type="primary" size="small" :disabled="selectedCount === null" @click="resetFilter">
          恢复全部
        </el-button>
        <span class="header-filter-hint">勾选即过滤，可多选</span>
      </div>
      <div class="header-filter-panel-list">
        <el-checkbox-group
          v-if="filteredOptions.length"
          :model-value="effectiveSelected"
          class="header-filter-checkboxes"
          @update:model-value="onSelectionChange"
        >
          <el-checkbox
            v-for="option in filteredOptions"
            :key="option"
            :value="option"
            class="header-filter-checkbox"
          >
            <span class="header-filter-option-text">{{ option }}</span>
          </el-checkbox>
        </el-checkbox-group>
        <p v-else class="header-filter-empty">无匹配选项</p>
      </div>
    </div>
  </el-popover>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowDown, Search } from '@element-plus/icons-vue'

const props = withDefaults(
  defineProps<{
    label: string
    options: string[]
    /** null 表示未筛选（全部）；数组表示仅保留所列值 */
    modelValue: string[] | null
    searchThreshold?: number
  }>(),
  { searchThreshold: 8 },
)

const emit = defineEmits<{
  (event: 'update:modelValue', value: string[] | null): void
}>()

const visible = ref(false)
const keyword = ref('')

const selectedCount = computed(() =>
  props.modelValue === null ? null : props.modelValue.length,
)

const effectiveSelected = computed(() => props.modelValue ?? [])

const filteredOptions = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  if (!text) return props.options
  return props.options.filter((option) => option.toLowerCase().includes(text))
})

function onShow() {
  keyword.value = ''
}

function onSelectionChange(values: (string | number | boolean)[]) {
  const next = values.filter((value): value is string => typeof value === 'string')
  emit('update:modelValue', next.length ? next : null)
}

function resetFilter() {
  keyword.value = ''
  emit('update:modelValue', null)
}
</script>

<style scoped>
.header-filter-trigger {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  max-width: 100%;
  padding: 0;
  border: none;
  background: transparent;
  color: inherit;
  font: inherit;
  font-weight: 600;
  line-height: 1.2;
  cursor: pointer;
}
.header-filter-trigger:hover,
.header-filter-trigger:focus-visible {
  color: #2f6f8f;
  outline: none;
}
.header-filter-trigger.is-active {
  color: #1f6f95;
}
.header-filter-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.header-filter-arrow {
  flex: none;
  font-size: 11px;
  opacity: 0.55;
  transition: transform 0.15s ease, opacity 0.15s ease;
}
.header-filter-trigger:hover .header-filter-arrow,
.header-filter-trigger.is-open .header-filter-arrow {
  opacity: 1;
}
.header-filter-trigger.is-open .header-filter-arrow {
  transform: rotate(180deg);
}
.header-filter-trigger.is-active .header-filter-arrow {
  opacity: 1;
  color: #1f6f95;
}
.header-filter-panel {
  display: grid;
  gap: 8px;
  font-size: 13px;
}
.header-filter-panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.header-filter-panel-title {
  font-weight: 600;
  color: #2b3a33;
}
.header-filter-panel-state {
  color: #7a857f;
  font-size: 12px;
  white-space: nowrap;
}
.header-filter-panel-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.header-filter-hint {
  color: #8b948f;
  font-size: 11px;
}
.header-filter-panel-list {
  max-height: 240px;
  overflow: auto;
  padding-right: 2px;
}
.header-filter-checkboxes {
  display: grid;
  gap: 2px;
}
.header-filter-checkbox {
  height: 28px;
  margin-right: 0;
}
.header-filter-option-text {
  display: inline-block;
  max-width: 178px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: bottom;
}
.header-filter-empty {
  margin: 8px 0;
  color: #8b948f;
  text-align: center;
}
</style>
