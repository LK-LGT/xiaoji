<template>
  <section class="page-panel">
    <div class="page-header">
      <div>
        <span class="eyebrow">EMPLOYEE TRANSFER</span>
        <h1 class="page-title">转正/调岗</h1>
        <p class="page-subtitle">试用期员工名单与转正到期提醒；转正审批通过后自动回写花名册并将本地员工转为正式。数据来自飞书人事台账。</p>
      </div>
      <el-button @click="router.push('/system/employees')">查看员工花名册</el-button>
    </div>

    <EmployeeLifecycleFlow active="transfers" />

    <div class="section-card probation-section">
      <div class="section-header">
        <div>
          <h2>试用期员工</h2>
          <p>由「入职办理」写入花名册的员工（员工状态=试用期）。系统每日在到期前 {{ remindDaysHint }} 天及到期后发送一次转正提醒给 HR 与直属上级。</p>
        </div>
        <div class="toolbar">
          <el-button :loading="reminding" @click="runReminders(false)">立即检查提醒</el-button>
          <el-button type="primary" plain :loading="loading" @click="loadProbations">刷新</el-button>
        </div>
      </div>

      <el-alert
        v-if="reminderSummary"
        type="success"
        :closable="true"
        show-icon
        class="reminder-summary"
        :title="`提醒检查完成（${reminderSummary.date}）：候选 ${reminderSummary.candidates} 人，发送 ${reminderSummary.sent} 条，失败 ${reminderSummary.failed} 条，跳过 ${reminderSummary.skipped} 条`"
        @close="reminderSummary = null"
      />

      <div class="filter-bar">
        <el-input
          v-model="keyword"
          clearable
          placeholder="搜索姓名、登录账号或员工编号"
          @keyup.enter="searchProbations"
          @clear="searchProbations"
        />
        <el-select v-model="status" clearable placeholder="到期状态" @change="searchProbations">
          <el-option label="即将到期（≤7天）" value="due_soon" />
          <el-option label="已到期/超期" value="overdue" />
          <el-option label="正常" value="normal" />
        </el-select>
        <el-button type="primary" @click="searchProbations">查询</el-button>
        <el-button @click="resetFilters">重置</el-button>
        <span class="muted-text">共 {{ probation.total }} 人</span>
      </div>

      <div class="table-card">
        <el-table :data="probation.records" empty-text="暂无试用期员工" v-loading="loading">
          <el-table-column label="员工" min-width="150">
            <template #default="{ row }">
              <div class="identity-cell">
                <span class="user-avatar">{{ row.name.slice(0, 1) }}</span>
                <span><strong>{{ row.name }}</strong><small>{{ row.loginAccount }}</small></span>
              </div>
            </template>
          </el-table-column>
          <el-table-column prop="departmentName" label="部门" min-width="130" />
          <el-table-column label="岗位" min-width="110">
            <template #default="{ row }"><span :class="row.position ? '' : 'muted-text'">{{ row.position || '未填写' }}</span></template>
          </el-table-column>
          <el-table-column label="直属上级" width="110">
            <template #default="{ row }"><span :class="row.managerName ? '' : 'muted-text'">{{ row.managerName || '未配置' }}</span></template>
          </el-table-column>
          <el-table-column prop="joinedAt" label="入职日期" width="110" />
          <el-table-column label="试用期" width="80">
            <template #default="{ row }">{{ row.probationMonths ? `${row.probationMonths} 个月` : '-' }}</template>
          </el-table-column>
          <el-table-column prop="probationEndDate" label="转正到期日" width="115" />
          <el-table-column label="剩余天数" width="130">
            <template #default="{ row }">
              <el-tag v-if="row.status === 'overdue'" type="danger" size="small">已超期 {{ Math.abs(row.daysLeft) }} 天</el-tag>
              <el-tag v-else-if="row.status === 'due_soon'" type="warning" size="small">剩余 {{ row.daysLeft }} 天</el-tag>
              <el-tag v-else-if="row.status === 'normal'" type="info" size="small">剩余 {{ row.daysLeft }} 天</el-tag>
              <span v-else class="muted-text">未设置</span>
            </template>
          </el-table-column>
          <el-table-column label="最近提醒" width="130">
            <template #default="{ row }">
              <span v-if="row.lastRemindedAt" class="muted-text">{{ formatReminded(row.lastRemindedAt) }}</span>
              <span v-else class="muted-text">未提醒</span>
            </template>
          </el-table-column>
          <el-table-column label="花名册" width="90">
            <template #default="{ row }">
              <el-tag :type="row.rosterRecordId ? 'success' : 'info'" size="small" effect="plain">{{ row.rosterRecordId ? '已关联' : '未关联' }}</el-tag>
            </template>
          </el-table-column>
        </el-table>
      </div>
      <div class="pagination-row">
        <span>共 {{ probation.total }} 人</span>
        <el-pagination
          v-model:current-page="pageNo"
          :page-size="pageSize"
          layout="prev, pager, next"
          :total="probation.total"
          @current-change="loadProbations"
        />
      </div>
    </div>

    <div class="section-card">
      <div class="section-header">
        <div>
          <h2>转正申请</h2>
          <p>同步自飞书审批台账「转正申请-自动数据」，按申请状态筛选并查看申请人、职位、入职日期和转正日期。审批通过后自动回写花名册员工状态=在职并记录转正日期。</p>
        </div>
      </div>
      <HrLedgerTableView :tables="lifecycleTables" />
    </div>

    <div class="section-card transfer-note">
      <el-alert
        type="info"
        :closable="false"
        show-icon
        title="调动记录：飞书人事台账暂未提供调动申请数据表；调动可在「员工花名册」中调整部门、岗位和直属负责人。"
      />
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useRouter } from 'vue-router'
import HrLedgerTableView from '@/components/HrLedgerTableView.vue'
import EmployeeLifecycleFlow from '@/components/EmployeeLifecycleFlow.vue'
import {
  getLifecycleProbations,
  runLifecycleReminders,
  type ProbationListResult,
  type ProbationReminderSummary,
} from '@/api/hrLedger'

const router = useRouter()
const lifecycleTables = [{ tableId: 'tblU0LEJtUNzx3Rz', label: '转正申请-自动数据' }]

const loading = ref(false)
const reminding = ref(false)
const keyword = ref('')
const status = ref('')
const pageNo = ref(1)
const pageSize = 20
const reminderSummary = ref<ProbationReminderSummary | null>(null)
const remindDaysHint = '15/7/1'
const probation = reactive<ProbationListResult>({
  records: [],
  total: 0,
  pageNo: 1,
  pageSize,
  today: '',
})

async function loadProbations() {
  loading.value = true
  try {
    const data = await getLifecycleProbations({
      keyword: keyword.value.trim() || undefined,
      status: status.value || undefined,
      pageNo: pageNo.value,
      pageSize,
    })
    Object.assign(probation, data)
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '试用期名单加载失败')
  } finally {
    loading.value = false
  }
}

function searchProbations() {
  pageNo.value = 1
  loadProbations()
}

function resetFilters() {
  keyword.value = ''
  status.value = ''
  pageNo.value = 1
  loadProbations()
}

async function runReminders(dryRun: boolean) {
  reminding.value = true
  try {
    const summary = await runLifecycleReminders(dryRun)
    reminderSummary.value = summary
    ElMessage.success(summary.sent ? `已发送 ${summary.sent} 条提醒` : '本次没有需要发送的提醒')
    await loadProbations()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '提醒检查失败')
  } finally {
    reminding.value = false
  }
}

function formatReminded(value: string) {
  return value.replace('T', ' ').slice(0, 16)
}

onMounted(loadProbations)
</script>

<style scoped>
.transfer-note {
  margin-top: 16px;
}
.probation-section {
  margin-bottom: 16px;
}
.reminder-summary {
  margin-bottom: 12px;
}
</style>
