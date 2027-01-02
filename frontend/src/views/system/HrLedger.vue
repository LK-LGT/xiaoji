<template>
  <section class="page-panel" v-loading="loading">
    <div class="page-header">
      <div>
        <span class="eyebrow">HR LEDGER</span>
        <h1 class="page-title">人事台账</h1>
        <p class="page-subtitle">数据来自飞书多维表格「人力资源管理数据源」，系统定时只读同步；身份证号、银行卡号已脱敏展示。</p>
      </div>
      <div class="toolbar">
        <el-button @click="refreshAll">刷新</el-button>
        <el-button type="primary" :loading="syncing" @click="handleSync">立即同步</el-button>
      </div>
    </div>

    <EmployeeLifecycleFlow active="ledger" />

    <el-tabs v-model="activeTableId" class="ledger-tabs" @tab-change="handleTabChange">
      <el-tab-pane v-for="table in tables" :key="table.tableId" :name="table.tableId">
        <template #label>
          <span class="ledger-tab-label">
            {{ table.name }}
            <span class="ledger-tab-count">{{ table.recordCount }}</span>
          </span>
        </template>
      </el-tab-pane>
    </el-tabs>

    <template v-if="activeMeta">
      <el-alert
        v-if="activeMeta.lastError"
        type="error"
        :closable="false"
        show-icon
        :title="`最近一次同步失败：${activeMeta.lastError}`"
        class="ledger-alert"
      />
      <el-alert
        v-else-if="!activeMeta.lastSyncedAt"
        type="info"
        :closable="false"
        show-icon
        title="该数据表尚未同步，请点击右上角「立即同步」从飞书读取最新数据。"
        class="ledger-alert"
      />
    </template>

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
        {{ activeMeta.name }} · 共 {{ detail.total }} 条 · 点击任意一行可查看完整信息 · 最近同步：{{ formatTime(activeMeta.lastSyncedAt) || '尚未同步' }}
      </span>
    </div>

    <div class="table-card ledger-table-wrap">
      <el-table
        :data="detail.records"
        :empty-text="emptyText"
        stripe
        border
        class="ledger-clickable-table"
        @row-click="handleRowClick"
      >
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
        :page-size="pageSize"
        layout="prev, pager, next"
        :total="detail.total"
        @current-change="loadDetail"
      />
    </div>

    <el-drawer v-model="recordDrawerVisible" :title="recordTitle(activeRecord)" size="520px">
      <el-descriptions v-if="activeRecord" :column="1" border size="small">
        <el-descriptions-item
          v-for="(value, key) in activeRecord.fields"
          :key="key"
          :label="String(key)"
        >
          <span class="pre-wrap">{{ value || '-' }}</span>
        </el-descriptions-item>
      </el-descriptions>
    </el-drawer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import EmployeeLifecycleFlow from '@/components/EmployeeLifecycleFlow.vue'
import {
  getHrLedgerTable,
  getHrLedgerTables,
  syncHrLedger,
  type HrLedgerRecordItem,
  type HrLedgerTableDetail,
  type HrLedgerTableMeta,
  type HrLedgerSyncSummary,
} from '@/api/hrLedger'

const recordDrawerVisible = ref(false)
const activeRecord = ref<HrLedgerRecordItem | null>(null)
const loading = ref(false)
const syncing = ref(false)
const tables = ref<HrLedgerTableMeta[]>([])
const activeTableId = ref('')
const keyword = ref('')
const status = ref('')
const pageNo = ref(1)
const pageSize = 20
const detail = reactive<HrLedgerTableDetail>({
  tableId: '',
  name: '',
  columns: [],
  records: [],
  total: 0,
  pageNo: 1,
  pageSize,
  statusOptions: [],
  lastSyncedAt: null,
  lastError: '',
})

const activeMeta = computed(() => tables.value.find((item) => item.tableId === activeTableId.value) || null)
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
  if (!activeMeta.value?.lastSyncedAt) return '尚未同步，请点击「立即同步」'
  return keyword.value.trim() || status.value ? '没有匹配的记录' : '该数据表暂无记录'
})

function colWidth(col: string) {
  return col === '序号' || col === '年龄' ? 80 : 150
}

function recordTitle(row: HrLedgerRecordItem | null) {
  const fields = row?.fields || {}
  const name = fields['人员'] || fields['姓名'] || fields['申请人'] || fields['申请编号'] || ''
  return name ? `${name} · 完整信息` : '记录详情'
}

function handleRowClick(row: HrLedgerRecordItem) {
  activeRecord.value = row
  recordDrawerVisible.value = true
}

function formatTime(value: string | null | undefined) {
  if (!value) return ''
  const date = new Date(value.endsWith('Z') ? value : `${value}Z`)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

async function loadMeta() {
  const data = await getHrLedgerTables()
  tables.value = data.tables || []
  if (!activeTableId.value || !tables.value.some((t) => t.tableId === activeTableId.value)) {
    activeTableId.value = tables.value[0]?.tableId || ''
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
      pageSize,
    })
    Object.assign(detail, data)
    const meta = tables.value.find((t) => t.tableId === activeTableId.value)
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

async function handleSync() {
  syncing.value = true
  try {
    const summary: HrLedgerSyncSummary = await syncHrLedger()
    if (summary.status === 'ok') {
      ElMessage.success(`同步完成：${summary.okCount} 张表，共 ${summary.totalRecords} 条记录`)
    } else if (summary.status === 'partial') {
      ElMessage.warning(`部分同步成功：成功 ${summary.okCount} 张，失败 ${summary.failedCount} 张`)
    } else {
      ElMessage.error('同步失败，请查看各数据表的错误提示')
    }
    await refreshAll()
  } catch (error: any) {
    ElMessage.error(error?.message || '同步失败')
  } finally {
    syncing.value = false
  }
}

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
.ledger-clickable-table :deep(.el-table__row) {
  cursor: pointer;
}
.pre-wrap {
  white-space: pre-wrap;
  word-break: break-word;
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
