<template>
  <div class="hr-ledger-view" v-loading="loading">
    <el-tabs
      v-if="statusTabMode"
      v-model="status"
      class="ledger-tabs"
      @tab-change="search"
    >
      <el-tab-pane name="">
        <template #label>
          <span class="ledger-tab-label">
            全部
            <span class="ledger-tab-count">{{ totalCount }}</span>
          </span>
        </template>
      </el-tab-pane>
      <el-tab-pane name="审批中">
        <template #label>
          <span class="ledger-tab-label">
            待审批
            <span class="ledger-tab-count">{{ pendingCount }}</span>
          </span>
        </template>
      </el-tab-pane>
      <el-tab-pane name="已通过">
        <template #label>
          <span class="ledger-tab-label">
            {{ approvedLabel }}
            <span class="ledger-tab-count">{{ approvedCount }}</span>
          </span>
        </template>
      </el-tab-pane>
      <el-tab-pane v-if="rejectedCount > 0" name="已拒绝">
        <template #label>
          <span class="ledger-tab-label">
            已拒绝
            <span class="ledger-tab-count">{{ rejectedCount }}</span>
          </span>
        </template>
      </el-tab-pane>
    </el-tabs>
    <el-tabs
      v-else
      v-model="activeTableId"
      class="ledger-tabs"
      @tab-change="handleTabChange"
    >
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
      <el-radio-group
        v-if="showApprovalAction && !statusTabMode"
        v-model="status"
        class="ledger-status-switch"
        @change="search"
      >
        <el-radio-button value="">全部 {{ totalCount }}</el-radio-button>
        <el-radio-button value="审批中">待审批 {{ pendingCount }}</el-radio-button>
        <el-radio-button value="已通过">{{ approvedLabel }} {{ approvedCount }}</el-radio-button>
        <el-radio-button v-if="rejectedCount > 0" value="已拒绝">
          已拒绝 {{ rejectedCount }}
        </el-radio-button>
      </el-radio-group>
      <label v-else-if="statusOptions.length" class="ledger-status-filter">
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
        <el-table-column
          v-if="showApprovalAction"
          label="操作"
          width="100"
          fixed="right"
          align="center"
        >
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click.stop="openApproval(row)">
              查看审批
            </el-button>
          </template>
        </el-table-column>
        <el-table-column
          v-if="showRowActions"
          label="操作"
          width="120"
          fixed="right"
          align="center"
        >
          <template #default="{ row }">
            <slot name="rowActions" :row="row" :table-id="activeTableId" />
          </template>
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

    <el-drawer v-model="approvalDrawerVisible" :title="approvalTitle" size="560px">
      <div v-loading="approvalLoading" class="approval-detail">
        <el-alert
          v-if="approvalError"
          type="error"
          :title="approvalError"
          :closable="false"
          show-icon
        />
        <template v-else-if="approvalDetail">
          <el-descriptions :column="2" border size="small">
            <el-descriptions-item label="审批名称">
              {{ approvalDetail.approvalName || '-' }}
            </el-descriptions-item>
            <el-descriptions-item label="申请编号">
              {{ approvalDetail.serialNumber || '-' }}
            </el-descriptions-item>
            <el-descriptions-item label="状态">
              <el-tag :type="statusTagType(approvalDetail.status)">
                {{ approvalDetail.statusLabel }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="申请人">
              {{ approvalDetail.applicant || '-' }}
            </el-descriptions-item>
            <el-descriptions-item label="申请人部门">
              {{ approvalDetail.department || '-' }}
            </el-descriptions-item>
            <el-descriptions-item label="发起时间">
              {{ approvalDetail.startTime || '-' }}
            </el-descriptions-item>
            <el-descriptions-item label="完成时间">
              {{ approvalDetail.endTime || '-' }}
            </el-descriptions-item>
            <el-descriptions-item label="实例 ID" :span="2">
              <span class="instance-code">{{ approvalDetail.instanceCode }}</span>
            </el-descriptions-item>
          </el-descriptions>

          <h4 class="section-title">表单内容</h4>
          <el-descriptions :column="1" border size="small">
            <el-descriptions-item
              v-for="item in approvalDetail.form"
              :key="item.name"
              :label="item.name"
            >
              <span class="pre-wrap">{{ item.value || '-' }}</span>
            </el-descriptions-item>
          </el-descriptions>

          <h4 class="section-title">审批流程</h4>
          <el-timeline v-if="approvalDetail.tasks.length">
            <el-timeline-item
              v-for="(task, index) in approvalDetail.tasks"
              :key="index"
              :type="statusTagType(task.status)"
              :timestamp="task.endTime || task.startTime || ''"
            >
              <div class="task-row">
                <strong>{{ task.nodeName || '审批节点' }}</strong>
                <span>{{ task.approver || '-' }}</span>
                <el-tag size="small" :type="statusTagType(task.status)">
                  {{ task.statusLabel }}
                </el-tag>
                <el-tag v-if="task.canDecide" size="small" type="primary" effect="plain">
                  待你审批
                </el-tag>
              </div>
            </el-timeline-item>
          </el-timeline>
          <el-empty v-else description="暂无审批节点" :image-size="60" />

          <template v-if="canDecide">
            <h4 class="section-title">审批操作</h4>
            <el-alert
              type="info"
              :closable="false"
              show-icon
              title="你是当前审批节点的审批人，可直接在此同意或拒绝，结果会实时同步回飞书。"
              class="ledger-alert"
            />
            <el-input
              v-model="decisionComment"
              type="textarea"
              :rows="2"
              maxlength="200"
              show-word-limit
              placeholder="审批意见（选填）"
            />
            <div class="decision-actions">
              <el-button
                type="primary"
                :loading="deciding === 'approve'"
                :disabled="!!deciding"
                @click="submitDecision('approve')"
              >
                同意
              </el-button>
              <el-button
                type="danger"
                :loading="deciding === 'reject'"
                :disabled="!!deciding"
                @click="submitDecision('reject')"
              >
                拒绝
              </el-button>
            </div>
          </template>
        </template>
      </div>
    </el-drawer>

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
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, useSlots, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  decideHrLedgerApproval,
  getHrLedgerApprovalDetail,
  getHrLedgerTable,
  getHrLedgerTables,
  type HrLedgerApprovalDetail,
  type HrLedgerRecordItem,
  type HrLedgerTableDetail,
  type HrLedgerTableMeta,
} from '@/api/hrLedger'

const APPROVAL_TABLE_IDS = new Set(['tblU0LEJtUNzx3Rz', 'tblVFVdJqkOwXli8'])

const props = withDefaults(
  defineProps<{
    tables: Array<{ tableId: string; label?: string }>
    pageSize?: number
    /** 仅当此表为当前表时显示 rowActions 插槽的操作列；不传则任意表都显示。 */
    actionTableId?: string
  }>(),
  { pageSize: 20 },
)
const slots = useSlots()

const recordDrawerVisible = ref(false)
const activeRecord = ref<HrLedgerRecordItem | null>(null)
const loading = ref(false)
const approvalDrawerVisible = ref(false)
const approvalLoading = ref(false)
const approvalError = ref('')
const approvalDetail = ref<HrLedgerApprovalDetail | null>(null)
const approvalQuery = ref<{
  tableId: string
  serial?: string
  instanceCode?: string
} | null>(null)
const decisionComment = ref('')
const deciding = ref<'' | 'approve' | 'reject'>('')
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
  statusCounts: {},
  lastSyncedAt: null,
  lastError: '',
})

const size = computed(() => props.pageSize)
const statusTabMode = computed(
  () => props.tables.length === 1 && APPROVAL_TABLE_IDS.has(props.tables[0]?.tableId ?? ''),
)
const showApprovalAction = computed(() => APPROVAL_TABLE_IDS.has(activeTableId.value))
const showRowActions = computed(
  () =>
    Boolean(slots.rowActions) &&
    (!props.actionTableId || props.actionTableId === activeTableId.value),
)
const canDecide = computed(() =>
  (approvalDetail.value?.tasks || []).some((task) => task.canDecide),
)
const approvalTitle = computed(() =>
  approvalDetail.value?.approvalName
    ? `审批详情 · ${approvalDetail.value.approvalName}`
    : '审批详情',
)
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
const statusCounts = computed<Record<string, number>>(() => detail.statusCounts || {})
const totalCount = computed(() =>
  Object.values(statusCounts.value).reduce((sum, value) => sum + value, 0),
)
const pendingCount = computed(() => statusCounts.value['审批中'] || 0)
const approvedCount = computed(() => statusCounts.value['已通过'] || 0)
const rejectedCount = computed(() => statusCounts.value['已拒绝'] || 0)
const approvedLabel = computed(() =>
  activeTableId.value === 'tblU0LEJtUNzx3Rz' ? '已转正' : '已通过',
)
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

function statusTagType(status: string): 'success' | 'warning' | 'danger' | 'info' | 'primary' {
  switch (String(status || '').toUpperCase()) {
    case 'APPROVED':
    case 'DONE':
      return 'success'
    case 'PENDING':
      return 'warning'
    case 'REJECTED':
      return 'danger'
    default:
      return 'info'
  }
}

function extractErrorMessage(error: unknown): string {
  const err = error as { response?: { data?: { detail?: string } }; message?: string }
  return err?.response?.data?.detail || err?.message || '查看审批失败'
}

async function loadApprovalDetail(params: {
  tableId: string
  serial?: string
  instanceCode?: string
}) {
  approvalLoading.value = true
  approvalError.value = ''
  try {
    approvalDetail.value = await getHrLedgerApprovalDetail(params)
  } catch (error) {
    approvalDetail.value = null
    approvalError.value = extractErrorMessage(error)
  } finally {
    approvalLoading.value = false
  }
}

async function openApproval(row: HrLedgerRecordItem) {
  approvalDrawerVisible.value = true
  approvalDetail.value = null
  approvalError.value = ''
  decisionComment.value = ''
  deciding.value = ''
  const recordId = String(row.recordId || '')
  const params: { tableId: string; serial?: string; instanceCode?: string } = {
    tableId: activeTableId.value,
  }
  if (recordId.startsWith('approval:')) {
    params.instanceCode = recordId
  } else {
    params.serial = String(row.fields?.['申请编号'] || '')
  }
  approvalQuery.value = params
  await loadApprovalDetail(params)
}

async function submitDecision(action: 'approve' | 'reject') {
  if (!approvalQuery.value || deciding.value) return
  const actionLabel = action === 'approve' ? '同意' : '拒绝'
  try {
    await ElMessageBox.confirm(`确认${actionLabel}该审批？结果会同步回飞书。`, `${actionLabel}审批`, {
      confirmButtonText: `确认${actionLabel}`,
      cancelButtonText: '取消',
      type: action === 'approve' ? 'info' : 'warning',
    })
  } catch {
    return
  }
  deciding.value = action
  try {
    const detail = await decideHrLedgerApproval({
      ...approvalQuery.value,
      action,
      comment: decisionComment.value.trim() || undefined,
    })
    approvalDetail.value = detail
    decisionComment.value = ''
    ElMessage.success(`已${actionLabel}，审批结果已回传`)
    await Promise.all([loadMeta(), loadDetail()])
  } catch (error) {
    ElMessage.error(extractErrorMessage(error))
  } finally {
    deciding.value = ''
  }
}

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
  detail.statusCounts = {}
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
.ledger-clickable-table :deep(.el-table__row) {
  cursor: pointer;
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
.ledger-status-switch {
  flex-wrap: wrap;
}
.approval-detail {
  min-height: 160px;
}
.section-title {
  margin: 18px 0 10px;
  font-size: 14px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}
.pre-wrap {
  white-space: pre-wrap;
  word-break: break-word;
}
.instance-code {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  word-break: break-all;
}
.task-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.decision-actions {
  display: flex;
  gap: 10px;
  margin-top: 12px;
}
</style>
