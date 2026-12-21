<template>
  <div class="hr-ledger-view" v-loading="loading">
    <el-tabs v-model="activeTableId" class="ledger-tabs" @tab-change="handleTabChange">
      <el-tab-pane v-for="table in visibleTables" :key="table.tableId" :name="table.tableId">
        <template #label>
          <span class="ledger-tab-label">
            {{ table.label || table.name }}
            <span class="ledger-tab-count">{{ table.recordCount }}</span>
          </span>
        </template>
      </el-tab-pane>
    </el-tabs>

    <el-alert
      v-if="activeMeta?.lastError"
      type="error"
      :closable="false"
      show-icon
      :title="`最近一次同步失败：${activeMeta.lastError}`"
      class="ledger-alert"
    />
    <el-alert
      v-else-if="activeMeta && !activeMeta.lastSyncedAt"
      type="info"
      :closable="false"
      show-icon
      title="该数据表尚未同步，请前往「人事台账」点击「立即同步」。"
      class="ledger-alert"
    />

    <div class="filter-bar">
      <el-input
        v-model="keyword"
        clearable
        placeholder="搜索当前表任意字段内容"
        @keyup.enter="search"
        @clear="search"
      />
      <el-button type="primary" @click="search">查询</el-button>
      <el-button @click="resetSearch">重置</el-button>
      <label v-if="statusOptions.length" class="ledger-status-filter">
        <span>状态</span>
        <el-select
          v-model="status"
          clearable
          placeholder="全部状态"
          class="ledger-status-select"
          @change="search"
        >
          <el-option v-for="item in statusOptions" :key="item" :label="item" :value="item" />
        </el-select>
      </label>
      <span v-if="activeMeta" class="muted-text ledger-meta">
        共 {{ detail.total }} 条 · 最近同步：{{ formatTime(activeMeta.lastSyncedAt) || '尚未同步' }}
      </span>
    </div>

    <div class="table-card ledger-table-wrap">
      <el-table :data="detail.records" :empty-text="emptyText" stripe border>
        <el-table-column type="index" label="#" width="60" fixed="left" />
        <el-table-column
          v-for="col in columns"
          :key="col"
          :label="col"
          :min-width="colWidth(col)"
          show-overflow-tooltip
        >
          <template #default="{ row }">{{ row.fields[col] ?? '' }}</template>
        </el-table-column>
      </el-table>
    </div>
    <div class="pagination-row">
      <span>共 {{ detail.total }} 条记录</span>
      <el-pagination
        v-model:current-page="pageNo"
        :page-size="size"
        layout="prev, pager, next"
        :total="detail.total"
        @current-change="loadDetail"
      />
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import {
  getHrLedgerTable,
  getHrLedgerTables,
  type HrLedgerTableDetail,
  type HrLedgerTableMeta,
} from '@/api/hrLedger'

const props = withDefaults(
  defineProps<{
    tables: Array<{ tableId: string; label?: string }>
    pageSize?: number
  }>(),
  { pageSize: 20 },
)

const loading = ref(false)
const metas = ref<HrLedgerTableMeta[]>([])
const activeTableId = ref('')
const keyword = ref('')
const status = ref('')
const pageNo = ref(1)
const detail = reactive<HrLedgerTableDetail>({
  tableId: '',
  name: '',
  columns: [],
  records: [],
  total: 0,
  pageNo: 1,
  pageSize: props.pageSize,
  statusOptions: [],
  lastSyncedAt: null,
  lastError: '',
})

const size = computed(() => props.pageSize)
const visibleTables = computed(() =>
  props.tables
    .map((item) => {
      const meta = metas.value.find((m) => m.tableId === item.tableId)
      return {
        tableId: item.tableId,
        label: item.label || meta?.name || item.tableId,
        name: meta?.name || item.tableId,
        recordCount: meta?.recordCount ?? 0,
      }
    })
    .filter((item) => item.tableId),
)
const activeMeta = computed(
  () => metas.value.find((item) => item.tableId === activeTableId.value) || null,
)
const statusOptions = computed(() => detail.statusOptions || [])
const columns = computed(() => {
  if (detail.columns.length) return detail.columns
  const seen: string[] = []
  for (const row of detail.records) {
    for (const key of Object.keys(row.fields || {})) {
      if (!seen.includes(key)) seen.push(key)
    }
  }
  return seen
})
const emptyText = computed(() => {
  if (!activeTableId.value) return '暂无数据表'
  if (!activeMeta.value?.lastSyncedAt) return '尚未同步，请前往「人事台账」点击「立即同步」'
  return keyword.value.trim() || status.value ? '没有匹配的记录' : '该数据表暂无记录'
})

function colWidth(col: string) {
  return col === '序号' || col === '年龄' ? 80 : 150
}

function formatTime(value: string | null | undefined) {
  if (!value) return ''
  const date = new Date(value.endsWith('Z') ? value : `${value}Z`)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

async function loadMeta() {
  const data = await getHrLedgerTables()
  metas.value = data.tables || []
  if (
    !activeTableId.value ||
    !visibleTables.value.some((t) => t.tableId === activeTableId.value)
  ) {
    activeTableId.value = visibleTables.value[0]?.tableId || ''
  }
}

async function loadDetail() {
  if (!activeTableId.value) return
  loading.value = true
  try {
    const data = await getHrLedgerTable(activeTableId.value, {
      keyword: keyword.value.trim() || undefined,
      status: status.value || undefined,
      pageNo: pageNo.value,
      pageSize: size.value,
    })
    Object.assign(detail, data)
    const meta = metas.value.find((t) => t.tableId === activeTableId.value)
    if (meta) {
      meta.lastSyncedAt = data.lastSyncedAt
      meta.lastError = data.lastError
    }
  } finally {
    loading.value = false
  }
}

async function refreshAll() {
  loading.value = true
  try {
    await loadMeta()
    await loadDetail()
  } finally {
    loading.value = false
  }
}

function handleTabChange() {
  keyword.value = ''
  status.value = ''
  detail.statusOptions = []
  pageNo.value = 1
  loadDetail()
}

function search() {
  pageNo.value = 1
  loadDetail()
}

function resetSearch() {
  keyword.value = ''
  status.value = ''
  pageNo.value = 1
  loadDetail()
}

watch(
  () => props.tables.map((t) => t.tableId).join(','),
  () => refreshAll(),
)

onMounted(refreshAll)
</script>

<style scoped>
.ledger-tabs :deep(.el-tabs__header) {
  margin-bottom: 14px;
}
.ledger-tab-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.ledger-tab-count {
  font-size: 11px;
  line-height: 16px;
  padding: 0 6px;
  border-radius: 999px;
  background: var(--el-fill-color-light);
  color: var(--el-text-color-secondary);
}
.ledger-alert {
  margin-bottom: 12px;
}
.ledger-meta {
  margin-left: auto;
  font-size: 13px;
}
.ledger-table-wrap {
  overflow-x: auto;
}
.ledger-status-filter {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--el-text-color-regular);
  font-size: 13px;
}
.ledger-status-select {
  width: 138px;
}
</style>
