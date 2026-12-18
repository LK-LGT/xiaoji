<script setup lang="ts">
/**
 * 工作台「考勤记录」板块（需求 2026-12-07）。
 *
 * 数据范围由后端 `GET /attendance/visible-records` 判定：
 * - 普通员工：仅本人；
 * - 主管：汇报线全链下属；
 * - HR / 管理员：全部在职员工。
 *
 * ⚠️ 考勤只作绩效参考，不自动扣分；前端不得据此计算分数。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { RefreshRight, DataAnalysis } from '@element-plus/icons-vue'
import {
  ATTENDANCE_ANOMALY_LABELS,
  fetchVisibleAttendanceRecords,
  type AttendanceScope,
  type VisibleAttendanceEmployee,
  type VisibleAttendanceRecord,
} from '@/api/attendance'

const route = useRoute()
const router = useRouter()

const loading = ref(false)
const errorMessage = ref('')
const scope = ref<AttendanceScope>('self')
const scopeLabel = ref('仅本人')
const employees = ref<VisibleAttendanceEmployee[]>([])
const records = ref<VisibleAttendanceRecord[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const disclaimer = ref('考勤异常不自动扣分，仅作参考')
const employeeId = ref<string>('')

function monthRange(): [string, string] {
  const now = new Date()
  const start = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-01`
  const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
  return [start, today]
}

function initialDateRange(): [string, string] {
  const start = typeof route.query.start === 'string' ? route.query.start : ''
  const end = typeof route.query.end === 'string' ? route.query.end : ''
  if (/^\d{4}-\d{2}-\d{2}$/.test(start) && /^\d{4}-\d{2}-\d{2}$/.test(end)) {
    return [start, end]
  }
  return monthRange()
}

const dateRange = ref<[string, string]>(initialDateRange())

const employeeOptions = computed(() => employees.value)
const showEmployeeColumn = computed(() => scope.value !== 'self' && employees.value.length > 1)

const scopeHint = computed(() => {
  if (scope.value === 'all') return '显示全部在职员工'
  if (scope.value === 'team') return '显示你与汇报线下属'
  return '仅显示本人记录'
})

const rangeHint = computed(() => {
  if (!dateRange.value?.length) return '请选择时间区间'
  return `${dateRange.value[0]} 至 ${dateRange.value[1]} · 共 ${total.value} 条`
})

const RESULT_LABELS: Record<string, string> = {
  Normal: '正常',
  Late: '迟到',
  EarlyLeave: '早退',
  Lack: '缺卡',
  NoNeedCheck: '无需打卡',
  SystemCheck: '系统打卡',
}

const RESULT_TAGS: Record<string, string> = {
  Normal: 'success',
  Late: 'warning',
  EarlyLeave: 'warning',
  Lack: 'danger',
  NoNeedCheck: 'info',
  SystemCheck: 'info',
}

const ANOMALY_TAGS: Record<string, string> = {
  late: 'warning',
  early_leave: 'warning',
  missing_punch: 'danger',
  leave: 'info',
  overtime: 'success',
  outside: 'info',
}

const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']

function resultLabel(value: string | null): string {
  if (!value) return '—'
  return RESULT_LABELS[value] || value
}

function resultTag(value: string | null): string {
  if (!value) return 'info'
  return RESULT_TAGS[value] || 'info'
}

function anomalyLabel(value: string): string {
  return ATTENDANCE_ANOMALY_LABELS[value as keyof typeof ATTENDANCE_ANOMALY_LABELS] || value
}

function anomalyTag(value: string): string {
  return ANOMALY_TAGS[value] || 'info'
}

function formatWeekday(dateText: string): string {
  const date = new Date(`${dateText}T00:00:00`)
  return Number.isNaN(date.getTime()) ? '' : WEEKDAYS[date.getDay()]
}

function formatTime(epoch: number | null): string {
  if (!epoch) return '—'
  const date = new Date(epoch * 1000)
  return `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`
}

function formatAsOf(value: string | null): string {
  if (!value) return '—'
  return value.slice(0, 16).replace('T', ' ')
}

async function load() {
  if (!dateRange.value?.length) return
  loading.value = true
  errorMessage.value = ''
  try {
    const data = await fetchVisibleAttendanceRecords({
      startDate: dateRange.value[0],
      endDate: dateRange.value[1],
      employeeId: employeeId.value || undefined,
      page: page.value,
      pageSize: pageSize.value,
    })
    scope.value = data.scope
    scopeLabel.value = data.scope_label
    employees.value = data.employees
    records.value = data.records
    total.value = data.total
    disclaimer.value = data.disclaimer
  } catch (err) {
    errorMessage.value =
      err instanceof Error ? err.message : '考勤记录加载失败，请稍后重试'
  } finally {
    loading.value = false
  }
}

function handlePageChange(next: number) {
  page.value = next
  void load()
}

watch(dateRange, () => {
  page.value = 1
  void load()
})

watch(employeeId, () => {
  page.value = 1
  void load()
})

onMounted(() => {
  void load()
})
</script>

<template>
  <section class="attendance-records-panel" aria-label="考勤记录">
    <header class="attendance-records-panel__head">
      <div class="attendance-records-panel__intro">
        <div class="attendance-records-panel__title">
          <h2>考勤记录</h2>
          <el-tag round effect="plain" size="small">{{ scopeLabel }}</el-tag>
        </div>
        <p>{{ rangeHint }}</p>
      </div>
      <p class="attendance-records-panel__hint">
        如记录有误，请在飞书直接回复「补卡 YYYY-MM-DD」或「考勤异议 YYYY-MM-DD」提交补卡或异常申诉。
      </p>
      <div class="attendance-records-panel__filters">
        <el-date-picker
          v-model="dateRange"
          type="daterange"
          value-format="YYYY-MM-DD"
          start-placeholder="开始日期"
          end-placeholder="结束日期"
          range-separator="至"
          :clearable="false"
          :disabled="loading"
          aria-label="选择考勤时间区间"
        />
        <el-select
          v-if="employeeOptions.length > 1"
          v-model="employeeId"
          clearable
          filterable
          placeholder="全部成员"
          class="attendance-records-panel__employee"
          :disabled="loading"
          aria-label="按员工筛选"
        >
          <el-option
            v-for="item in employeeOptions"
            :key="item.id"
            :value="item.id"
            :label="item.department_name ? `${item.name} · ${item.department_name}` : item.name"
          />
        </el-select>
        <el-button :icon="RefreshRight" :loading="loading" @click="load">刷新</el-button>
      </div>
    </header>

    <el-alert
      v-if="errorMessage"
      class="attendance-records-panel__alert"
      type="warning"
      :closable="false"
      show-icon
      :title="errorMessage"
    />

    <div class="attendance-records-panel__notice">
      <el-icon><DataAnalysis /></el-icon>
      <span>{{ disclaimer }}；异常记录仅作为绩效核算的参考依据。</span>
      <el-button
        v-if="scope === 'self'"
        link
        type="primary"
        @click="router.push('/employee/performance-evidence')"
      >
        查看绩效依据
      </el-button>
    </div>

    <el-table
      v-loading="loading"
      :data="records"
      class="attendance-records-panel__table"
      empty-text="所选区间没有考勤记录"
      row-key="id"
    >
      <el-table-column label="日期" width="132">
        <template #default="{ row }">
          <div class="attendance-cell-date">
            <strong>{{ row.work_date }}</strong>
            <small>{{ formatWeekday(row.work_date) }}</small>
          </div>
        </template>
      </el-table-column>

      <el-table-column v-if="showEmployeeColumn" label="员工" min-width="170">
        <template #default="{ row }">
          <div class="attendance-cell-employee">
            <strong>{{ row.employee_name }}</strong>
            <small>{{ row.department_name || '未归属部门' }}</small>
          </div>
        </template>
      </el-table-column>

      <el-table-column label="上班" min-width="150">
        <template #default="{ row }">
          <div class="attendance-cell-punch">
            <strong>{{ formatTime(row.check_in_time) }}</strong>
            <el-tag :type="resultTag(row.check_in_result)" size="small" effect="plain">
              {{ resultLabel(row.check_in_result) }}
            </el-tag>
          </div>
        </template>
      </el-table-column>

      <el-table-column label="下班" min-width="150">
        <template #default="{ row }">
          <div class="attendance-cell-punch">
            <strong>{{ formatTime(row.check_out_time) }}</strong>
            <el-tag :type="resultTag(row.check_out_result)" size="small" effect="plain">
              {{ resultLabel(row.check_out_result) }}
            </el-tag>
          </div>
        </template>
      </el-table-column>

      <el-table-column label="异常" min-width="170">
        <template #default="{ row }">
          <div v-if="row.anomaly_types.length" class="attendance-cell-tags">
            <el-tag
              v-for="type in row.anomaly_types"
              :key="type"
              :type="anomalyTag(type)"
              size="small"
            >
              {{ anomalyLabel(type) }}
            </el-tag>
          </div>
          <span v-else class="attendance-cell-muted">无异常</span>
        </template>
      </el-table-column>

      <el-table-column label="打卡地点" min-width="170">
        <template #default="{ row }">
          <div class="attendance-cell-location">
            <span>{{ row.check_in_location || row.check_out_location || '—' }}</span>
            <el-tag v-if="row.is_field" size="small" type="info" effect="plain">外勤</el-tag>
          </div>
        </template>
      </el-table-column>

      <el-table-column label="数据截至" width="150">
        <template #default="{ row }">
          <span class="attendance-cell-muted">{{ formatAsOf(row.as_of) }}</span>
        </template>
      </el-table-column>
    </el-table>

    <footer class="attendance-records-panel__foot">
      <span>{{ scopeHint }}</span>
      <el-pagination
        v-if="total > pageSize"
        background
        layout="prev, pager, next"
        :current-page="page"
        :page-size="pageSize"
        :total="total"
        @current-change="handlePageChange"
      />
    </footer>
  </section>
</template>

<style scoped>
.attendance-records-panel {
  margin-top: 18px;
  padding: 22px 24px 16px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 18px;
  background: var(--el-bg-color);
}

.attendance-records-panel__head {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  align-items: flex-start;
  justify-content: space-between;
}

.attendance-records-panel__title {
  display: flex;
  gap: 10px;
  align-items: center;
}

.attendance-records-panel__title h2 {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}

.attendance-records-panel__intro p {
  margin: 6px 0 0;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.attendance-records-panel__filters {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}

.attendance-records-panel__employee {
  width: 200px;
}

.attendance-records-panel__alert {
  margin-top: 12px;
}

.attendance-records-panel__notice {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  margin: 14px 0 10px;
  padding: 10px 14px;
  border-radius: 12px;
  background: var(--el-fill-color-lighter);
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.attendance-records-panel__table {
  width: 100%;
}

.attendance-cell-date,
.attendance-cell-employee {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.attendance-cell-date strong,
.attendance-cell-employee strong {
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}

.attendance-cell-date small,
.attendance-cell-employee small {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.attendance-cell-punch {
  display: flex;
  gap: 8px;
  align-items: center;
}

.attendance-cell-punch strong {
  font-size: 14px;
  font-variant-numeric: tabular-nums;
  color: var(--el-text-color-primary);
}

.attendance-cell-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.attendance-cell-location {
  display: flex;
  gap: 6px;
  align-items: center;
  font-size: 12px;
  color: var(--el-text-color-regular);
}

.attendance-cell-muted {
  font-size: 12px;
  color: var(--el-text-color-placeholder);
}

.attendance-records-panel__foot {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
  margin-top: 14px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

@media (max-width: 900px) {
  .attendance-records-panel {
    padding: 18px 14px 12px;
  }

  .attendance-records-panel__employee {
    width: 100%;
  }
}
</style>
