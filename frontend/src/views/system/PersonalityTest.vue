<template>
  <div class="personality-page">
    <div class="page-head">
      <div>
        <h1>性格测试</h1>
        <p class="muted">四色性格测试（招聘版）：生成岗位二维码发给候选人，扫码答题后结果会推送到飞书群。</p>
      </div>
      <div class="head-actions">
        <el-button @click="loadQr()">下载通用测评二维码</el-button>
        <el-button type="primary" :loading="saving" @click="handleCreate">新建岗位码</el-button>
      </div>
    </div>

    <el-alert
      v-if="errorMessage"
      type="error"
      :title="errorMessage"
      show-icon
      :closable="false"
      class="mb"
    />

    <el-card shadow="never" class="mb">
      <template #header>
        <div class="card-head">
          <span>岗位二维码</span>
          <el-button size="small" :loading="loading" @click="loadPositions">刷新</el-button>
        </div>
      </template>
      <div v-if="loading && !positions.length" class="muted">加载中…</div>
      <div v-else class="pos-grid">
        <div class="pos-card">
          <div class="pos-title">
            通用测评
            <el-tag size="small" type="success">可扫码</el-tag>
          </div>
          <div class="pos-meta">不限岗位，任何人都可以扫码做测试</div>
          <div class="pos-tools">
            <el-button size="small" @click="loadQr()">下载二维码</el-button>
            <el-button size="small" text type="primary" @click="copyLink(general.entry_url)">复制链接</el-button>
          </div>
        </div>
        <div v-for="pos in positions" :key="pos.code" class="pos-card">
          <div class="pos-title">
            {{ pos.name }}
            <el-tag size="small" :type="pos.active ? 'success' : 'info'">
              {{ pos.active ? '启用中' : '已停用' }}
            </el-tag>
          </div>
          <div class="pos-meta">岗位码：{{ pos.code }}</div>
          <div class="pos-tools">
            <el-button size="small" @click="loadQr(pos.code)">下载二维码</el-button>
            <el-button size="small" text type="primary" @click="copyLink(pos.entry_url)">复制链接</el-button>
            <el-button size="small" :type="pos.active ? 'warning' : 'success'" plain @click="handleToggle(pos)">
              {{ pos.active ? '停用' : '启用' }}
            </el-button>
          </div>
        </div>
      </div>
    </el-card>

    <el-card shadow="never">
      <template #header>
        <div class="card-head">
          <span>提交记录（共 {{ total }} 条）</span>
          <div class="filters">
            <el-select v-model="positionFilter" placeholder="全部岗位" clearable size="small" style="width: 180px" @change="handleFilterChange">
              <el-option label="全部岗位" value="" />
              <el-option v-for="p in filterPositions" :key="p.code" :label="p.name" :value="p.code" />
            </el-select>
            <el-button size="small" :disabled="!rows.length" :loading="exporting" @click="handleExport">导出 CSV</el-button>
            <el-button size="small" :loading="loading" @click="loadSubmissions">刷新</el-button>
          </div>
        </div>
      </template>

      <el-table :data="rows" v-loading="loading" stripe size="small">
        <el-table-column prop="created_at_text" label="提交时间" width="160" />
        <el-table-column prop="name" label="姓名" width="100" />
        <el-table-column prop="phone" label="手机号" width="130" />
        <el-table-column prop="position_name" label="应聘岗位" min-width="110" />
        <el-table-column label="主导类型" min-width="150">
          <template #default="{ row }">{{ row.dominant_text }}</template>
        </el-table-column>
        <el-table-column prop="counts_text" label="四色分数" width="150" />
        <el-table-column prop="duration_text" label="用时" width="70" />
        <el-table-column label="飞书推送" width="150">
          <template #default="{ row }">
            <el-tag size="small" :type="statusTagType(row.feishu_status)">{{ row.feishu_status_text }}</el-tag>
            <el-tooltip v-if="row.feishu_error" :content="row.feishu_error" placement="top">
              <span class="err-mark">?</span>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="190" fixed="right">
          <template #default="{ row }">
            <el-button v-if="row.report_url" size="small" text type="primary" @click="openReport(row)">报告</el-button>
            <el-button
              v-if="row.event_id && row.feishu_status !== 'sent'"
              size="small"
              text
              type="warning"
              @click="handleRetry(row)"
            >重试推送</el-button>
            <el-button size="small" text type="danger" @click="handleDelete(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pager">
        <el-pagination
          layout="prev, pager, next"
          :current-page="page"
          :page-size="pageSize"
          :total="total"
          @current-change="handlePageChange"
        />
      </div>
    </el-card>

    <el-drawer
      v-model="reportDrawerVisible"
      :title="reportTitle"
      size="52%"
      destroy-on-close
      class="report-drawer"
    >
      <div v-if="reportUrl" class="report-frame-wrap">
        <iframe :src="reportUrl" class="report-frame" title="性格测评报告" />
      </div>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  createPersonalityPosition,
  deletePersonalitySubmission,
  exportPersonalitySubmissionsCsv,
  fetchPersonalityPositions,
  fetchPersonalityQrBlob,
  fetchPersonalitySubmissions,
  retryPersonalityOutbox,
  togglePersonalityPosition,
  type PersonalityPositionItem,
  type PersonalitySubmissionRow,
} from '@/api/personality'

const loading = ref(false)
const saving = ref(false)
const exporting = ref(false)
const errorMessage = ref('')
const reportDrawerVisible = ref(false)
const reportUrl = ref('')
const reportTitle = ref('性格测评报告')

const positions = ref<PersonalityPositionItem[]>([])
const general = ref({ code: '__general__', name: '通用测评', entry_url: '' })

const rows = ref<PersonalitySubmissionRow[]>([])
const filterPositions = ref<Array<{ code: string; name: string }>>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(50)
const positionFilter = ref('')

function statusTagType(status: string) {
  if (status === 'sent') return 'success'
  if (status === 'dead') return 'danger'
  return 'warning'
}

async function loadPositions() {
  errorMessage.value = ''
  try {
    const data = await fetchPersonalityPositions()
    positions.value = data.positions
    general.value = data.general
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : '加载岗位失败'
  }
}

async function loadSubmissions() {
  loading.value = true
  errorMessage.value = ''
  try {
    const data = await fetchPersonalitySubmissions({
      position: positionFilter.value || undefined,
      page: page.value,
    })
    rows.value = data.rows
    total.value = data.total
    pageSize.value = data.page_size
    filterPositions.value = data.positions
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : '加载提交记录失败'
  } finally {
    loading.value = false
  }
}

async function loadQr(code?: string) {
  try {
    const blob = await fetchPersonalityQrBlob(code)
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = code ? `性格测试-${code}.png` : '性格测试-通用测评.png'
    a.click()
    URL.revokeObjectURL(url)
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '下载二维码失败')
  }
}

async function copyLink(url: string) {
  if (!url) return
  try {
    await navigator.clipboard.writeText(url)
    ElMessage.success('链接已复制')
  } catch {
    ElMessage.info(url)
  }
}

async function handleCreate() {
  try {
    const result = await ElMessageBox.prompt('请输入岗位名称（1-30 个字）', '新建岗位码', {
      inputPattern: /^.{1,30}$/,
      inputErrorMessage: '岗位名称需 1-30 个字',
      confirmButtonText: '生成',
      cancelButtonText: '取消',
    })
    saving.value = true
    await createPersonalityPosition(result.value.trim())
    ElMessage.success('岗位码已生成')
    await loadPositions()
  } catch (err) {
    if (err !== 'cancel' && err !== 'close') {
      ElMessage.error(err instanceof Error ? err.message : '新建失败')
    }
  } finally {
    saving.value = false
  }
}

async function handleToggle(pos: PersonalityPositionItem) {
  try {
    await togglePersonalityPosition(pos.code)
    ElMessage.success(pos.active ? '已停用' : '已启用')
    await loadPositions()
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '操作失败')
  }
}

function openReport(row: PersonalitySubmissionRow) {
  if (!row.report_url) return
  reportUrl.value = row.report_url
  reportTitle.value = `性格测评报告 · ${row.name} · ${row.position_name}`
  reportDrawerVisible.value = true
}

async function handleRetry(row: PersonalitySubmissionRow) {
  if (!row.event_id) return
  try {
    const result = await retryPersonalityOutbox(row.event_id)
    if (result.status === 'sent') ElMessage.success('已重新推送')
    else ElMessage.warning(`重试未成功：${result.error || result.status}`)
    await loadSubmissions()
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '重试失败')
  }
}

async function handleDelete(row: PersonalitySubmissionRow) {
  try {
    await ElMessageBox.confirm(`确定删除 ${row.name} 的提交记录吗？删除后不可恢复。`, '删除记录', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
    await deletePersonalitySubmission(row.id)
    ElMessage.success('已删除')
    await loadSubmissions()
  } catch (err) {
    if (err !== 'cancel' && err !== 'close') {
      ElMessage.error(err instanceof Error ? err.message : '删除失败')
    }
  }
}

async function handleExport() {
  exporting.value = true
  try {
    const blob = await exportPersonalitySubmissionsCsv(positionFilter.value || '')
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = '性格测试提交记录.csv'
    a.click()
    URL.revokeObjectURL(url)
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '导出失败')
  } finally {
    exporting.value = false
  }
}

function handleFilterChange() {
  page.value = 1
  void loadSubmissions()
}

function handlePageChange(next: number) {
  page.value = next
  void loadSubmissions()
}

onMounted(() => {
  void loadPositions()
  void loadSubmissions()
})
</script>

<style scoped>
.personality-page { padding: 16px 20px 32px; }
.page-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; margin-bottom: 16px; }
.page-head h1 { margin: 0 0 6px; font-size: 22px; }
.muted { color: #667085; font-size: 13px; margin: 0; }
.head-actions { display: flex; gap: 8px; flex-shrink: 0; }
.mb { margin-bottom: 16px; }
.card-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }
.filters { display: flex; gap: 8px; align-items: center; }
.pos-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 12px; }
.pos-card { border: 1px solid #e4e7ec; border-radius: 8px; padding: 12px 14px; }
.pos-title { display: flex; align-items: center; gap: 8px; font-weight: 600; font-size: 15px; margin-bottom: 6px; }
.pos-meta { color: #667085; font-size: 12px; margin-bottom: 10px; }
.pos-tools { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
.err-mark { display: inline-block; margin-left: 4px; color: #b42318; font-weight: 600; cursor: help; }
.pager { display: flex; justify-content: flex-end; margin-top: 12px; }
.report-frame-wrap { height: 100%; min-height: 70vh; }
.report-frame { width: 100%; height: 100%; min-height: 70vh; border: 0; display: block; }
</style>
