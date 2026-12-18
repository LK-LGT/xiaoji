<template>
  <section class="page-panel attendance-management-page" v-loading="loading">
    <div class="page-header">
      <div>
        <span class="eyebrow">ATTENDANCE MANAGEMENT</span>
        <h1 class="page-title">考勤管理</h1>
        <p class="page-subtitle">
          对接已有考勤同步数据，自动汇总每日出勤情况与部门统计。仅人事部与系统管理员可见。
        </p>
      </div>
      <div class="toolbar">
        <el-date-picker
          v-model="selectedDate"
          type="date"
          value-format="YYYY-MM-DD"
          placeholder="选择日期"
          :clearable="false"
          style="width: 160px"
          @change="loadDashboard"
        />
        <el-select
          v-model="departmentId"
          placeholder="全部部门"
          clearable
          style="width: 180px"
          @change="loadDashboard"
        >
          <el-option
            v-for="dept in departments"
            :key="dept.id"
            :label="dept.name"
            :value="dept.id"
          />
        </el-select>
        <el-button :icon="Refresh" :loading="loading" @click="loadDashboard">刷新</el-button>
        <el-button
          type="primary"
          :icon="Refresh"
          :loading="syncing"
          @click="syncAndRefresh"
        >同步并刷新</el-button>
      </div>
    </div>

    <el-alert
      v-if="error"
      type="error"
      show-icon
      :closable="false"
      title="考勤数据加载失败"
      :description="error"
    />

    <!-- 指标卡片 -->
    <div class="metric-grid">
      <div
        class="metric primary clickable"
        role="button"
        tabindex="0"
        @click="openDrilldown('attendance_rate')"
        @keydown.enter="openDrilldown('attendance_rate')"
      >
        <span class="metric-label">出勤率<el-icon class="metric-arrow"><ArrowRight /></el-icon></span>
        <strong>{{ rateText }}</strong>
        <small>实际出勤 / 应出勤</small>
      </div>
      <div
        class="metric danger clickable"
        role="button"
        tabindex="0"
        @click="openDrilldown('absence_rate')"
        @keydown.enter="openDrilldown('absence_rate')"
      >
        <span class="metric-label">缺勤率<el-icon class="metric-arrow"><ArrowRight /></el-icon></span>
        <strong>{{ absenceRateText }}</strong>
        <small>缺勤 / 应出勤（应出勤但无任何打卡）</small>
      </div>
      <div
        class="metric clickable"
        role="button"
        tabindex="0"
        @click="openDrilldown('expected_count')"
        @keydown.enter="openDrilldown('expected_count')"
      >
        <span class="metric-label">应出勤人数<el-icon class="metric-arrow"><ArrowRight /></el-icon></span>
        <strong>{{ summary.expected_count }}</strong>
        <small>当日有排班 / 非休息记录的在职员工</small>
      </div>
      <div
        class="metric success clickable"
        role="button"
        tabindex="0"
        @click="openDrilldown('actual_count')"
        @keydown.enter="openDrilldown('actual_count')"
      >
        <span class="metric-label">实际出勤人数<el-icon class="metric-arrow"><ArrowRight /></el-icon></span>
        <strong>{{ summary.actual_count }}</strong>
        <small>当日有实际打卡时间</small>
      </div>
      <div
        class="metric warning clickable"
        role="button"
        tabindex="0"
        @click="openDrilldown('late_count')"
        @keydown.enter="openDrilldown('late_count')"
      >
        <span class="metric-label">迟到<el-icon class="metric-arrow"><ArrowRight /></el-icon></span>
        <strong>{{ summary.late_count }}</strong>
        <small>沿用考勤同步异常归类</small>
      </div>
      <div
        class="metric warning clickable"
        role="button"
        tabindex="0"
        @click="openDrilldown('early_leave_count')"
        @keydown.enter="openDrilldown('early_leave_count')"
      >
        <span class="metric-label">早退<el-icon class="metric-arrow"><ArrowRight /></el-icon></span>
        <strong>{{ summary.early_leave_count }}</strong>
        <small>沿用考勤同步异常归类</small>
      </div>
      <div
        class="metric danger clickable"
        role="button"
        tabindex="0"
        @click="openDrilldown('absent_count')"
        @keydown.enter="openDrilldown('absent_count')"
      >
        <span class="metric-label">旷工<el-icon class="metric-arrow"><ArrowRight /></el-icon></span>
        <strong>{{ summary.absent_count }}</strong>
        <small>应出勤但上下班均无打卡</small>
      </div>
      <div
        class="metric danger clickable"
        role="button"
        tabindex="0"
        @click="openDrilldown('missing_punch_count')"
        @keydown.enter="openDrilldown('missing_punch_count')"
      >
        <span class="metric-label">缺卡<el-icon class="metric-arrow"><ArrowRight /></el-icon></span>
        <strong>{{ summary.missing_punch_count }}</strong>
        <small>缺少上班 / 下班打卡</small>
      </div>
    </div>

    <!-- 各部门出勤率 / 缺勤率 + 异常员工清单 -->
    <div class="insight-grid mt16">
      <div class="section-card">
        <div class="section-header">
          <div>
            <h2>各部门出勤情况</h2>
            <p class="muted-text">按部门展示应出勤、实际出勤、出勤率与缺勤率（缺勤 = 应出勤但无任何打卡）</p>
          </div>
        </div>
        <el-table
          :data="departmentAttendanceStats"
          stripe
          class="mt16 mgmt-table"
          max-height="560"
          empty-text="当日暂无部门出勤数据"
        >
          <el-table-column prop="department_name" label="部门" min-width="110" show-overflow-tooltip />
          <el-table-column label="应出勤" width="72" align="right">
            <template #default="{ row }">{{ row.expected_count }}</template>
          </el-table-column>
          <el-table-column label="实际出勤" width="80" align="right">
            <template #default="{ row }">{{ row.actual_count }}</template>
          </el-table-column>
          <el-table-column label="出勤率" width="90" align="right">
            <template #default="{ row }">
              <span :class="rateClass(row.attendance_rate)">{{ formatRate(row.attendance_rate) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="缺勤率" width="90" align="right">
            <template #default="{ row }">
              <span :class="row.absence_rate > 0 ? 'rate-danger' : 'rate-ok'">
                {{ formatRate(row.absence_rate) }}
              </span>
            </template>
          </el-table-column>
          <el-table-column label="迟到" width="64" align="right">
            <template #default="{ row }">{{ row.late_count }}</template>
          </el-table-column>
          <el-table-column label="早退" width="64" align="right">
            <template #default="{ row }">{{ row.early_leave_count }}</template>
          </el-table-column>
          <el-table-column label="缺卡" width="64" align="right">
            <template #default="{ row }">{{ row.missing_punch_count }}</template>
          </el-table-column>
        </el-table>
      </div>

      <div class="section-card">
        <div class="section-header">
          <div>
            <h2>异常员工</h2>
            <p class="muted-text">当日存在迟到、早退、缺卡或旷工的员工，共 {{ abnormalEmployees.length }} 人</p>
          </div>
        </div>
        <el-table
          :data="abnormalEmployees"
          stripe
          class="mt16 mgmt-table"
          max-height="560"
          empty-text="当日无考勤异常员工"
        >
          <el-table-column prop="employee_name" label="员工" min-width="90" />
          <el-table-column prop="department_name" label="部门" min-width="110" show-overflow-tooltip />
          <el-table-column label="异常" width="110">
            <template #default="{ row }">
              <el-tag :type="statusTagType(row.status)">{{ row.status }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="上班打卡" width="90">
            <template #default="{ row }">{{ formatTime(row.check_in_time) }}</template>
          </el-table-column>
          <el-table-column label="下班打卡" width="90">
            <template #default="{ row }">{{ formatTime(row.check_out_time) }}</template>
          </el-table-column>
          <el-table-column label="工时" width="76" align="right">
            <template #default="{ row }">{{ row.work_hours.toFixed(2) }}h</template>
          </el-table-column>
        </el-table>
      </div>
    </div>

    <!-- 图表：各部门工时分布 / 各部门迟到统计 / 工时排行榜 -->
    <div class="chart-grid mt16">
      <div class="section-card">
        <div class="section-header">
          <h2>各部门工时分布</h2>
          <span class="muted-text">单位：小时 · 合计 {{ summary.total_work_hours.toFixed(1) }}h</span>
        </div>
        <div v-if="departmentHours.length" class="bar-list">
          <div v-for="row in departmentHours" :key="row.department_name" class="bar-row">
            <span class="bar-label">{{ row.department_name }}</span>
            <div class="bar-track">
              <div
                class="bar-fill hours"
                :style="{ width: `${barWidth(row.total_hours || 0, maxDepartmentHours)}%` }"
              />
            </div>
            <span class="bar-value">{{ (row.total_hours || 0).toFixed(1) }}h</span>
          </div>
        </div>
        <p v-else class="muted-text empty-tip">当日暂无部门工时数据</p>
      </div>

      <div class="section-card">
        <div class="section-header">
          <h2>各部门迟到统计</h2>
          <span class="muted-text">单位：人</span>
        </div>
        <div v-if="departmentLateStats.length" class="bar-list">
          <div v-for="row in departmentLateStats" :key="row.department_name" class="bar-row">
            <span class="bar-label">{{ row.department_name }}</span>
            <div class="bar-track">
              <div
                class="bar-fill late"
                :style="{ width: `${barWidth(row.late_count || 0, maxDepartmentLate)}%` }"
              />
            </div>
            <span class="bar-value">{{ row.late_count || 0 }} 人</span>
          </div>
        </div>
        <p v-else class="muted-text empty-tip">当日暂无部门迟到数据</p>
      </div>

      <div class="section-card">
        <div class="section-header">
          <h2>工时排行榜</h2>
          <span class="muted-text">单位：小时</span>
        </div>
        <div v-if="ranking.length" class="rank-list">
          <div v-for="(row, index) in ranking" :key="row.employee_id" class="rank-row">
            <span class="rank-index">{{ index + 1 }}</span>
            <div class="rank-main">
              <div class="rank-title">
                <strong>{{ row.employee_name }}</strong>
                <span class="muted-text">{{ row.department_name }}</span>
              </div>
              <div class="bar-track">
                <div
                  class="bar-fill rank"
                  :style="{ width: `${barWidth(row.work_hours, maxRankingHours)}%` }"
                />
              </div>
            </div>
            <span class="bar-value">{{ row.work_hours.toFixed(1) }}h</span>
          </div>
        </div>
        <p v-else class="muted-text empty-tip">当日暂无工时排行数据</p>
      </div>
    </div>

    <!-- 明细考勤记录列表 -->
    <div class="section-card mt16">
      <div class="section-header">
        <div>
          <h2>考勤明细记录</h2>
          <p class="muted-text">共 {{ records.length }} 条 · {{ dashboard?.disclaimer || '考勤数据只作参考，不参与算分' }}</p>
        </div>
      </div>
      <el-table :data="records" stripe size="small" class="mt16" empty-text="当日暂无考勤记录">
        <el-table-column prop="work_date" label="日期" width="110" />
        <el-table-column prop="employee_name" label="员工" min-width="100" />
        <el-table-column prop="department_name" label="部门" min-width="120" />
        <el-table-column label="班次" width="110">
          <template #default="{ row }">
            <span v-if="row.shift_time">{{ row.shift_time }}</span>
            <span v-else class="muted-text">未排班</span>
          </template>
        </el-table-column>
        <el-table-column label="上班打卡" width="100">
          <template #default="{ row }">{{ formatTime(row.check_in_time) }}</template>
        </el-table-column>
        <el-table-column label="下班打卡" width="100">
          <template #default="{ row }">{{ formatTime(row.check_out_time) }}</template>
        </el-table-column>
        <el-table-column label="工时" width="90">
          <template #default="{ row }">{{ row.work_hours.toFixed(2) }}h</template>
        </el-table-column>
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag :type="statusTagType(row.status)" size="small">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="原始结果" min-width="160">
          <template #default="{ row }">
            {{ row.check_in_result || '-' }} / {{ row.check_out_result || '-' }}
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 指标卡片下钻名单抽屉 -->
    <el-drawer
      v-model="drilldownVisible"
      :title="drilldownTitle"
      size="72%"
      destroy-on-close
    >
      <div class="drilldown-toolbar">
        <el-input
          v-model="drilldownKeyword"
          placeholder="搜索姓名"
          clearable
          :prefix-icon="Search"
          style="width: 200px"
        />
        <el-select
          v-model="drilldownDepartment"
          placeholder="全部部门"
          clearable
          style="width: 180px"
        >
          <el-option
            v-for="name in drilldownDepartments"
            :key="name"
            :label="name"
            :value="name"
          />
        </el-select>
        <span class="drilldown-summary">
          {{ drilldownMetricLabel }} {{ drilldownBaseRows.length }} 人
          <template v-if="drilldownRows.length !== drilldownBaseRows.length">
            （筛选后 {{ drilldownRows.length }} 人）
          </template>
        </span>
        <el-button
          type="primary"
          plain
          :icon="Download"
          :disabled="!drilldownRows.length"
          @click="exportDrilldown"
        >导出名单</el-button>
      </div>
      <el-table
        :data="drilldownRows"
        stripe
        size="small"
        class="mt16 mgmt-table"
        empty-text="暂无相关记录"
      >
        <el-table-column prop="employee_name" label="姓名" width="100" />
        <el-table-column prop="department_name" label="部门" min-width="120" show-overflow-tooltip />
        <el-table-column label="岗位" min-width="120" show-overflow-tooltip>
          <template #default="{ row }">{{ row.position || '-' }}</template>
        </el-table-column>
        <el-table-column label="班次时间" width="120">
          <template #default="{ row }">
            <span v-if="row.shift_time">{{ row.shift_time }}</span>
            <span v-else class="muted-text">未排班</span>
          </template>
        </el-table-column>
        <el-table-column label="上班打卡" width="100">
          <template #default="{ row }">{{ formatTime(row.check_in_time) }}</template>
        </el-table-column>
        <el-table-column label="下班打卡" width="100">
          <template #default="{ row }">{{ formatTime(row.check_out_time) }}</template>
        </el-table-column>
        <el-table-column prop="anomaly_detail" label="异常说明" min-width="160" show-overflow-tooltip />
      </el-table>
    </el-drawer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ArrowRight, Download, Refresh, Search } from '@element-plus/icons-vue'
import {
  fetchAttendanceManagementDashboard,
  triggerAttendanceSync,
  type AttendanceAbnormalEmployee,
  type AttendanceDepartmentAttendanceStat,
  type AttendanceDepartmentStat,
  type AttendanceDrilldownMetric,
  type AttendanceDrilldownRow,
  type AttendanceManagementDashboard,
  type AttendanceRankingItem,
} from '@/api/attendance'

const loading = ref(false)
const syncing = ref(false)
const error = ref('')
const dashboard = ref<AttendanceManagementDashboard | null>(null)

const selectedDate = ref(formatDateInput(new Date()))
const departmentId = ref<string>('')

const departments = computed(() => dashboard.value?.departments ?? [])
const summary = computed(
  () =>
    dashboard.value?.summary ?? {
      expected_count: 0,
      actual_count: 0,
      attendance_rate: 0,
      absence_rate: 0,
      late_count: 0,
      early_leave_count: 0,
      absent_count: 0,
      missing_punch_count: 0,
      total_work_hours: 0,
    },
)
const departmentHours = computed<AttendanceDepartmentStat[]>(
  () => dashboard.value?.department_hours ?? [],
)
const departmentLateStats = computed<AttendanceDepartmentStat[]>(
  () => dashboard.value?.department_late_stats ?? [],
)
const departmentAttendanceStats = computed<AttendanceDepartmentAttendanceStat[]>(
  () => dashboard.value?.department_attendance_stats ?? [],
)
const abnormalEmployees = computed<AttendanceAbnormalEmployee[]>(
  () => dashboard.value?.abnormal_employees ?? [],
)
const ranking = computed<AttendanceRankingItem[]>(
  () => dashboard.value?.work_hours_ranking ?? [],
)
const records = computed(() => dashboard.value?.records ?? [])

const DRILLDOWN_LABELS: Record<AttendanceDrilldownMetric, string> = {
  attendance_rate: '出勤率',
  absence_rate: '缺勤率',
  expected_count: '应出勤人数',
  actual_count: '实际出勤人数',
  late_count: '迟到',
  early_leave_count: '早退',
  absent_count: '旷工',
  missing_punch_count: '缺卡',
}

const drilldownVisible = ref(false)
const drilldownMetric = ref<AttendanceDrilldownMetric | null>(null)
const drilldownKeyword = ref('')
const drilldownDepartment = ref('')

const drilldownMetricLabel = computed(() =>
  drilldownMetric.value ? DRILLDOWN_LABELS[drilldownMetric.value] : '',
)
const drilldownBaseRows = computed<AttendanceDrilldownRow[]>(() => {
  if (!drilldownMetric.value) return []
  return dashboard.value?.drilldowns?.[drilldownMetric.value] ?? []
})
const drilldownTitle = computed(
  () => `${drilldownMetricLabel.value}名单 · ${selectedDate.value}`,
)
const drilldownDepartments = computed(() =>
  Array.from(new Set(drilldownBaseRows.value.map((row) => row.department_name))),
)
const drilldownRows = computed<AttendanceDrilldownRow[]>(() => {
  const keyword = drilldownKeyword.value.trim().toLowerCase()
  const dept = drilldownDepartment.value
  return drilldownBaseRows.value.filter((row) => {
    if (dept && row.department_name !== dept) return false
    if (keyword && !row.employee_name.toLowerCase().includes(keyword)) return false
    return true
  })
})

function openDrilldown(metric: AttendanceDrilldownMetric) {
  drilldownMetric.value = metric
  drilldownKeyword.value = ''
  drilldownDepartment.value = ''
  drilldownVisible.value = true
}

function escapeCsvCell(value: string) {
  return `"${value.replace(/"/g, '""')}"`
}

function exportDrilldown() {
  const header = ['姓名', '部门', '岗位', '班次时间', '上班打卡时间', '下班打卡时间', '异常说明']
  const lines = drilldownRows.value.map((row) =>
    [
      row.employee_name,
      row.department_name,
      row.position || '',
      row.shift_time || '未排班',
      formatTime(row.check_in_time),
      formatTime(row.check_out_time),
      row.anomaly_detail,
    ]
      .map((cell) => escapeCsvCell(String(cell)))
      .join(','),
  )
  const csv = `\ufeff${header.map(escapeCsvCell).join(',')}\n${lines.join('\n')}`
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `${drilldownMetricLabel.value}名单-${selectedDate.value}.csv`
  link.click()
  URL.revokeObjectURL(url)
}

const rateText = computed(() => formatRate(summary.value.attendance_rate))
const absenceRateText = computed(() => formatRate(summary.value.absence_rate))
const maxDepartmentHours = computed(() =>
  Math.max(1, ...departmentHours.value.map((row) => row.total_hours || 0)),
)
const maxDepartmentLate = computed(() =>
  Math.max(1, ...departmentLateStats.value.map((row) => row.late_count || 0)),
)
const maxRankingHours = computed(() =>
  Math.max(1, ...ranking.value.map((row) => row.work_hours || 0)),
)

function formatDateInput(value: Date) {
  const year = value.getFullYear()
  const month = `${value.getMonth() + 1}`.padStart(2, '0')
  const day = `${value.getDate()}`.padStart(2, '0')
  return `${year}-${month}-${day}`
}

function formatTime(epochSeconds: number | null) {
  if (!epochSeconds) return '-'
  const value = new Date(epochSeconds * 1000)
  const hours = `${value.getHours()}`.padStart(2, '0')
  const minutes = `${value.getMinutes()}`.padStart(2, '0')
  return `${hours}:${minutes}`
}

function formatRate(rate: number) {
  return `${(rate * 100).toFixed(1)}%`
}

function rateClass(rate: number) {
  if (rate >= 0.95) return 'rate-ok'
  if (rate >= 0.8) return 'rate-warn'
  return 'rate-danger'
}

function barWidth(value: number, max: number) {
  if (!max) return 0
  return Math.max(2, Math.round((value / max) * 100))
}

function statusTagType(status: string) {
  if (status === '正常') return 'success'
  if (status === '休息') return 'info'
  if (status === '旷工') return 'danger'
  return 'warning'
}

async function loadDashboard() {
  loading.value = true
  error.value = ''
  try {
    dashboard.value = await fetchAttendanceManagementDashboard({
      date: selectedDate.value,
      departmentId: departmentId.value || null,
    })
  } catch (err) {
    error.value = err instanceof Error ? err.message : '考勤数据加载失败'
  } finally {
    loading.value = false
  }
}

async function syncAndRefresh() {
  syncing.value = true
  error.value = ''
  try {
    await triggerAttendanceSync({
      startDate: selectedDate.value,
      endDate: selectedDate.value,
    })
    await loadDashboard()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '考勤同步失败'
  } finally {
    syncing.value = false
  }
}

onMounted(loadDashboard)
</script>

<style scoped>
.insight-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 16px;
}
.insight-grid .section-card + .section-card { margin-top: 0; }
.mgmt-table {
  font-size: 14px;
}
.mgmt-table :deep(.el-table__cell) {
  padding: 10px 0;
}
.mgmt-table :deep(.el-table__header .cell) {
  font-size: 13px;
  font-weight: 600;
}
.metric.clickable {
  position: relative;
  cursor: pointer;
  transition: transform 0.15s ease, border-color 0.15s ease, box-shadow 0.15s ease;
}
.metric.clickable:hover,
.metric.clickable:focus-visible {
  transform: translateY(-2px);
  border-color: #4d8fb2;
  box-shadow: 0 8px 20px rgba(77, 143, 178, 0.18);
  outline: none;
}
.metric-label {
  display: inline-flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.metric-arrow {
  color: var(--muted);
  font-size: 13px;
  opacity: 0.65;
  transition: transform 0.15s ease, opacity 0.15s ease;
}
.metric.clickable:hover .metric-arrow {
  opacity: 1;
  transform: translateX(2px);
}
.drilldown-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}
.drilldown-summary {
  margin-left: auto;
  color: var(--ink);
  font-size: 14px;
  font-weight: 600;
}
.rate-ok { color: #2f7d5f; font-family: "IBM Plex Mono", "Cascadia Mono", monospace; }
.rate-warn { color: #b8741f; font-family: "IBM Plex Mono", "Cascadia Mono", monospace; }
.rate-danger { color: #c0392b; font-family: "IBM Plex Mono", "Cascadia Mono", monospace; font-weight: 600; }
.chart-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 13px;
}
.chart-grid .section-card + .section-card { margin-top: 0; }
.bar-list { display: grid; gap: 10px; margin-top: 14px; }
.bar-row {
  display: grid;
  grid-template-columns: 96px 1fr 64px;
  align-items: center;
  gap: 10px;
}
.bar-label {
  overflow: hidden;
  color: var(--ink);
  font-size: 13px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.bar-track {
  height: 10px;
  overflow: hidden;
  border-radius: 999px;
  background: #eef0e8;
}
.bar-fill { height: 100%; border-radius: 999px; }
.bar-fill.hours { background: #4d8fb2; }
.bar-fill.late { background: #d98b3a; }
.bar-fill.rank { background: #4c9a7f; }
.bar-value {
  color: var(--muted);
  font-family: "IBM Plex Mono", "Cascadia Mono", monospace;
  font-size: 12px;
  text-align: right;
}
.rank-list { display: grid; gap: 10px; margin-top: 14px; }
.rank-row {
  display: grid;
  grid-template-columns: 22px 1fr 60px;
  align-items: center;
  gap: 10px;
}
.rank-index {
  color: var(--muted);
  font-family: "IBM Plex Mono", "Cascadia Mono", monospace;
  font-size: 13px;
}
.rank-main { display: grid; gap: 5px; }
.rank-title {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  font-size: 13px;
}
.empty-tip { margin-top: 14px; font-size: 13px; }
@media (max-width: 1200px) {
  .chart-grid { grid-template-columns: 1fr; }
  .insight-grid { grid-template-columns: 1fr; }
}
</style>
