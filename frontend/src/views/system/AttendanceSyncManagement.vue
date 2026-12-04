<template>
  <section class="page-panel attendance-sync-page" v-loading="statusLoading">
    <div class="page-header">
      <div>
        <span class="eyebrow">ATTENDANCE SYNC</span>
        <h1 class="page-title">考勤同步</h1>
        <p class="page-subtitle">
          每天凌晨自动拉取飞书打卡数据；也可在这里手动补拉指定日期。考勤只生成参考证据，不自动扣分。
        </p>
      </div>
      <div class="toolbar">
        <el-button :icon="Refresh" :loading="statusLoading" @click="loadStatus">刷新状态</el-button>
      </div>
    </div>

    <el-alert
      v-if="statusError"
      type="error"
      show-icon
      :closable="false"
      title="调度器状态读取失败"
      :description="statusError"
      class="mt16"
    />
    <el-alert
      v-else-if="status && !status.enabled"
      type="warning"
      show-icon
      :closable="false"
      title="每日考勤同步未启用"
      description="服务端 FEISHU_ATTENDANCE_SYNC_ENABLED 仍为 false，定时任务不会自动执行；手动同步不受影响。"
      class="mt16"
    />
    <el-alert
      v-else-if="status && status.enabled && !status.running"
      type="warning"
      show-icon
      :closable="false"
      title="定时同步已配置，但调度线程未运行"
      description="请确认配置后已重启后端进程；配置改动需要重启才会生效。"
      class="mt16"
    />
    <el-alert
      v-else-if="status?.lastError"
      type="error"
      show-icon
      :closable="false"
      title="上次自动同步失败"
      :description="status.lastError"
      class="mt16"
    />

    <div class="metric-grid mt16">
      <div class="metric" :class="status?.enabled ? 'success' : 'warning'">
        <span>每日定时</span>
        <strong>{{ status?.enabled ? '已启用' : '未启用' }}</strong>
        <small>每天 {{ scheduleTimeText }} · 回溯 {{ status?.lookbackDays ?? 7 }} 天</small>
      </div>
      <div class="metric" :class="status?.running ? 'success' : 'warning'">
        <span>调度线程</span>
        <strong>{{ status?.running ? '运行中' : '未运行' }}</strong>
        <small>下次预计 {{ nextRunText }}</small>
      </div>
      <div class="metric">
        <span>上次自动执行</span>
        <strong>{{ formatDateTime(status?.lastFinishedAt) }}</strong>
        <small>结果：{{ lastResultText }}</small>
      </div>
      <div class="metric" :class="(status?.consecutiveFailures ?? 0) > 0 ? 'danger' : ''">
        <span>连续失败</span>
        <strong>{{ status?.consecutiveFailures ?? 0 }}</strong>
        <small>累计执行 {{ status?.runCount ?? 0 }} 次 · 跳过 {{ status?.skipCount ?? 0 }} 次</small>
      </div>
    </div>

    <div class="section-card mt16">
      <div class="section-header">
        <div>
          <h2>手动同步</h2>
          <p>
            选一个日期区间补拉历史打卡；同步是幂等的，重复执行不会产生重复记录。单次最多 31 天。
          </p>
        </div>
      </div>

      <div class="toolbar sync-toolbar">
        <el-date-picker
          v-model="range"
          type="daterange"
          value-format="YYYY-MM-DD"
          range-separator="至"
          start-placeholder="开始日期"
          end-placeholder="结束日期"
          :disabled-date="disableFutureDate"
          :clearable="false"
          style="max-width: 360px"
        />
        <el-button
          type="primary"
          :icon="Refresh"
          :loading="syncing"
          :disabled="!range || range.length !== 2"
          @click="syncNow"
        >
          立即同步
        </el-button>
        <span v-if="rangeDays" class="muted-text">共 {{ rangeDays }} 天</span>
      </div>

      <el-alert
        type="info"
        show-icon
        :closable="false"
        title="考勤异常仅作参考"
        description="迟到、早退、缺卡、请假等只写 reference_only 证据，不会进入算分集，也不会自动扣分。"
        class="mt16"
      />

      <el-alert
        v-if="syncError"
        type="error"
        show-icon
        :closable="false"
        title="同步失败"
        :description="syncError"
        class="mt16"
      />

      <template v-if="result">
        <el-alert
          type="success"
          show-icon
          :closable="false"
          :title="`同步完成：${result.start_date} ~ ${result.end_date}`"
          :description="`${result.employee_count} 名在职员工，${result.task_count} 条打卡任务`"
          class="mt16"
        />

        <div class="metric-grid mt16">
          <div class="metric success">
            <span>新增记录</span>
            <strong>{{ result.inserted }}</strong>
            <small>重复同步会更新已有记录，不会重复新增</small>
          </div>
          <div class="metric">
            <span>更新记录</span>
            <strong>{{ result.updated }}</strong>
            <small>飞书数据变化时覆盖</small>
          </div>
          <div class="metric">
            <span>跳过人员</span>
            <strong>{{ result.skipped_users.length }}</strong>
            <small>未绑定飞书身份或不在考勤组</small>
          </div>
          <div class="metric" :class="result.errors.length ? 'danger' : 'success'">
            <span>失败窗口</span>
            <strong>{{ result.errors.length }}</strong>
            <small>{{ result.errors.length ? '可缩小日期范围后重试' : '全部窗口成功' }}</small>
          </div>
        </div>

        <div class="anomaly-grid mt16">
          <div v-for="type in anomalyTypes" :key="type" class="anomaly-item">
            <span>{{ anomalyLabel(type) }}</span>
            <strong>{{ result.anomaly_counts[type] ?? 0 }}</strong>
          </div>
        </div>

        <el-alert
          v-if="result.errors.length"
          type="error"
          show-icon
          :closable="false"
          title="部分日期窗口同步失败"
          class="mt16"
        >
          <ul class="error-list">
            <li v-for="(item, index) in result.errors" :key="index">{{ item }}</li>
          </ul>
        </el-alert>
      </template>
    </div>

    <div v-if="status" class="section-card mt16">
      <div class="section-header">
        <div>
          <h2>自动同步说明</h2>
          <p>定时任务由后端进程执行，服务未运行时不会补跑；重启后若已过执行时刻，会在下一个检查周期补跑一次。</p>
        </div>
      </div>
      <el-descriptions :column="2" border size="small">
        <el-descriptions-item label="执行时间">每天 {{ scheduleTimeText }}</el-descriptions-item>
        <el-descriptions-item label="数据区间">昨天往前 {{ status.lookbackDays }} 天</el-descriptions-item>
        <el-descriptions-item label="同步范围">全部在职员工</el-descriptions-item>
        <el-descriptions-item label="幂等键">员工 + 日期 + 班次</el-descriptions-item>
        <el-descriptions-item label="上次开始">{{ formatDateTime(status.lastRunAt) }}</el-descriptions-item>
        <el-descriptions-item label="上次完成">{{ formatDateTime(status.lastFinishedAt) }}</el-descriptions-item>
      </el-descriptions>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import {
  ATTENDANCE_ANOMALY_LABELS,
  ATTENDANCE_ANOMALY_TYPES,
  fetchAttendanceSchedulerStatus,
  triggerAttendanceSync,
  type AttendanceSchedulerStatus,
  type AttendanceSyncResult,
} from '@/api/attendance'

const MAX_RANGE_DAYS = 31

const status = ref<AttendanceSchedulerStatus | null>(null)
const statusLoading = ref(false)
const statusError = ref('')
const syncing = ref(false)
const syncError = ref('')
const result = ref<AttendanceSyncResult | null>(null)
const range = ref<[string, string]>(defaultRange())

const anomalyTypes = ATTENDANCE_ANOMALY_TYPES

const rangeDays = computed(() => {
  if (!range.value || range.value.length !== 2) return 0
  return daysBetween(range.value[0], range.value[1])
})

const scheduleTimeText = computed(() => {
  const hour = String(status.value?.hour ?? 2).padStart(2, '0')
  const minute = String(status.value?.minute ?? 30).padStart(2, '0')
  return `${hour}:${minute}`
})

const nextRunText = computed(() => {
  if (!status.value?.enabled) return '未启用'
  const now = new Date()
  const next = new Date(now)
  next.setHours(status.value.hour, status.value.minute, 0, 0)
  if (next.getTime() <= now.getTime()) next.setDate(next.getDate() + 1)
  const isToday = next.toDateString() === now.toDateString()
  const time = `${String(next.getHours()).padStart(2, '0')}:${String(
    next.getMinutes(),
  ).padStart(2, '0')}`
  return isToday ? `今天 ${time}` : `明天 ${time}`
})

const lastResultText = computed(() => {
  const value = status.value?.lastResult
  if (!value) return '暂无'
  if (typeof value === 'string') return value
  if (typeof value === 'object' && value !== null && 'status' in value) {
    const raw = (value as { status?: unknown }).status
    if (raw === 'ok') return '成功'
    if (raw === 'partial') return '部分成功'
    if (raw === 'skipped_locked') return '跳过（其他实例执行中）'
    return String(raw ?? '未知')
  }
  return '未知'
})

async function loadStatus() {
  statusLoading.value = true
  statusError.value = ''
  try {
    status.value = await fetchAttendanceSchedulerStatus()
  } catch (err) {
    statusError.value = err instanceof Error ? err.message : '调度器状态读取失败'
  } finally {
    statusLoading.value = false
  }
}

async function syncNow() {
  if (!range.value || range.value.length !== 2) {
    ElMessage.warning('请选择同步日期区间')
    return
  }
  if (rangeDays.value > MAX_RANGE_DAYS) {
    ElMessage.warning(`单次最多同步 ${MAX_RANGE_DAYS} 天，请缩小日期范围`)
    return
  }

  try {
    await ElMessageBox.confirm(
      `将同步 ${range.value[0]} ~ ${range.value[1]} 的在职员工考勤（${rangeDays.value} 天），可能需要几十秒。确定继续？`,
      '确认同步',
      { type: 'warning', confirmButtonText: '开始同步', cancelButtonText: '取消' },
    )
  } catch {
    return
  }

  syncing.value = true
  syncError.value = ''
  result.value = null
  try {
    result.value = await triggerAttendanceSync({
      startDate: range.value[0],
      endDate: range.value[1],
    })
    if (result.value.errors.length) {
      ElMessage.warning('同步完成，但有日期窗口失败，请查看明细')
    } else {
      ElMessage.success(`同步完成：新增 ${result.value.inserted} 条，更新 ${result.value.updated} 条`)
    }
    await loadStatus()
  } catch (err) {
    syncError.value = err instanceof Error ? err.message : '考勤同步失败'
  } finally {
    syncing.value = false
  }
}

function anomalyLabel(type: string) {
  return ATTENDANCE_ANOMALY_LABELS[type as keyof typeof ATTENDANCE_ANOMALY_LABELS] ?? type
}

function disableFutureDate(time: Date) {
  const today = new Date()
  today.setHours(23, 59, 59, 999)
  return time.getTime() > today.getTime()
}

function formatDateTime(value: string | null | undefined) {
  if (!value) return '—'
  return value.replace('T', ' ').replace(/\.\d+.*$/, '')
}

function defaultRange(): [string, string] {
  const end = new Date()
  end.setDate(end.getDate() - 1)
  const start = new Date(end)
  start.setDate(start.getDate() - 6)
  return [toDateString(start), toDateString(end)]
}

function toDateString(day: Date) {
  const year = day.getFullYear()
  const month = String(day.getMonth() + 1).padStart(2, '0')
  const date = String(day.getDate()).padStart(2, '0')
  return `${year}-${month}-${date}`
}

function daysBetween(start: string, end: string) {
  const startDate = new Date(`${start}T00:00:00`)
  const endDate = new Date(`${end}T00:00:00`)
  const diff = endDate.getTime() - startDate.getTime()
  return Math.round(diff / 86_400_000) + 1
}

onMounted(loadStatus)
</script>

<style scoped>
.sync-toolbar {
  align-items: center;
  flex-wrap: wrap;
}

.anomaly-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(110px, 1fr));
  gap: 12px;
}

.anomaly-item {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.anomaly-item span {
  color: var(--el-text-color-secondary);
  font-size: 13px;
}

.anomaly-item strong {
  font-size: 22px;
  line-height: 1.2;
}

.error-list {
  margin: 8px 0 0;
  padding-left: 18px;
  max-height: 180px;
  overflow: auto;
}
</style>
