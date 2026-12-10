<template>
  <el-table :data="rows" stripe :empty-text="emptyText">
    <el-table-column label="序号" width="64" align="center">
      <template #default="{ $index }">{{ $index + 1 }}</template>
    </el-table-column>
    <el-table-column label="工作事项" min-width="200">
      <template #default="{ row }">
        <el-input v-model="row.title" maxlength="2000" :disabled="readonly" />
      </template>
    </el-table-column>
    <el-table-column label="负责人" width="120">
      <template #default="{ row }">
        <el-input v-model="row.owner" maxlength="64" :disabled="readonly" />
      </template>
    </el-table-column>
    <el-table-column label="计划完成日" width="150">
      <template #default="{ row }">
        <el-date-picker
          v-model="row.plannedDate"
          type="date"
          value-format="YYYY-MM-DD"
          :disabled="readonly"
          placeholder="选日期"
          style="width: 100%"
        />
      </template>
    </el-table-column>
    <el-table-column label="本周进展 / 结果" min-width="220">
      <template #default="{ row }">
        <el-input
          v-model="row.progress"
          type="textarea"
          :rows="2"
          maxlength="4000"
          :disabled="readonly"
        />
      </template>
    </el-table-column>
    <el-table-column label="完成度 %" width="110">
      <template #default="{ row }">
        <el-input
          v-model="row.completion"
          maxlength="16"
          placeholder="0-100"
          :disabled="readonly"
        />
      </template>
    </el-table-column>
    <el-table-column label="交付物 / 证据" min-width="170">
      <template #default="{ row }">
        <el-input
          v-model="row.deliverable"
          maxlength="4000"
          placeholder="链接 / 文件 / 数据"
          :disabled="readonly"
        />
      </template>
    </el-table-column>
    <el-table-column label="下周计划" min-width="170">
      <template #default="{ row }">
        <el-input v-model="row.nextPlan" maxlength="4000" :disabled="readonly" />
      </template>
    </el-table-column>
    <el-table-column label="风险 / 需协调" min-width="170">
      <template #default="{ row }">
        <el-input v-model="row.risk" maxlength="2000" :disabled="readonly" />
      </template>
    </el-table-column>
    <el-table-column
      v-for="col in extraColumns"
      :key="col"
      :label="col"
      min-width="130"
    >
      <template #default="{ row }">
        <el-input v-model="row.extra[col]" maxlength="500" :disabled="readonly" />
      </template>
    </el-table-column>
    <el-table-column v-if="!readonly" label="操作" width="80" fixed="right">
      <template #default="{ $index }">
        <el-button link type="danger" @click="rows.splice($index, 1)">删除</el-button>
      </template>
    </el-table-column>
  </el-table>
</template>

<script setup lang="ts">
/** 工作事项表（主管端 / 员工端共用）；额外列由部门模板决定。 */
import type { WeeklyReportItemInput } from '@/api/weeklyReport'

withDefaults(
  defineProps<{
    rows: WeeklyReportItemInput[]
    extraColumns?: string[]
    readonly?: boolean
    emptyText?: string
  }>(),
  {
    extraColumns: () => [],
    readonly: false,
    emptyText: '至少加一行：工作事项 + 本周进展',
  },
)
</script>
