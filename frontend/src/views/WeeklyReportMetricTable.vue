<template>
  <div class="weekly-report-metric-table">
    <small v-if="hint" class="hint">{{ hint }}</small>
    <el-table :data="rows" stripe :size="size" :empty-text="emptyText">
      <el-table-column label="指标" :min-width="compact ? 150 : 160">
        <template #default="{ row }">
          <span>{{ row.name }}</span>
          <el-tag v-if="row.active === false" type="info" size="small" class="inactive-tag">
            已下线
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="周目标" :width="compact ? 100 : 110">
        <template #default="{ row }">{{ row.target || '—' }}</template>
      </el-table-column>
      <el-table-column label="单位" :width="compact ? 80 : 90">
        <template #default="{ row }">{{ row.unit || '—' }}</template>
      </el-table-column>
      <el-table-column label="本周实际" :width="compact ? 140 : 150">
        <template #default="{ row }">
          <el-input
            v-model="row.actual"
            maxlength="64"
            :placeholder="actualPlaceholder"
            :disabled="readonly || row.active === false"
          />
        </template>
      </el-table-column>
      <el-table-column label="环比" :width="compact ? 120 : 130">
        <template #default="{ row }">
          <el-input
            v-model="row.mom"
            maxlength="32"
            :placeholder="momPlaceholder"
            :disabled="readonly || row.active === false"
          />
        </template>
      </el-table-column>
      <el-table-column label="说明" :min-width="compact ? 160 : 200">
        <template #default="{ row }">
          <el-input
            v-model="row.note"
            maxlength="2000"
            placeholder="口径 / 异常原因"
            :disabled="readonly || row.active === false"
          />
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<script setup lang="ts">
/**
 * 指标表（主管端 / 员工端共用）。
 *
 * 已下线（`active === false`）的指标只读并标「已下线」：这些行只用于
 * 展示历史值，保存时不会提交回去，避免用户输入了又静默丢失。
 */
import type { WeeklyReportMetricRow } from './weeklyReportForm'

withDefaults(
  defineProps<{
    rows: WeeklyReportMetricRow[]
    readonly?: boolean
    compact?: boolean
    size?: 'large' | 'default' | 'small'
    hint?: string
    emptyText?: string
    actualPlaceholder?: string
    momPlaceholder?: string
  }>(),
  {
    readonly: false,
    compact: false,
    size: 'default',
    hint: '',
    emptyText: '后台还没给本部门配置指标',
    actualPlaceholder: '填实际值',
    momPlaceholder: '如 +5%',
  },
)
</script>

<style scoped>
.hint {
  display: block;
  margin-bottom: 6px;
  color: var(--el-text-color-secondary, #909399);
}

.inactive-tag {
  margin-left: 6px;
}
</style>
