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

    <div class="section-card mt16">
      <div class="section-header">
        <div>
          <h2>异常提醒</h2>
          <p>
            每天 10:00 给前一天有迟到、早退、缺卡的员工发飞书私聊；同一员工同一天只发一次，已补卡的不发。
          </p>
          <p>
            另：每天 09:00 会把「排休/请假但当天实际打卡」的排班打卡对冲提醒推送给人事和相关部门主管、直属上级，请确认是否需调整排班或假期。
          </p>
        </div>
        <el-button :icon="Refresh" :loading="noticeLoading" @click="loadNotice">刷新</el-button>
      </div>

      <el-alert
        v-if="noticeError"
        type="error"
        show-icon
        :closable="false"
        title="异常提醒数据读取失败"
        :description="noticeError"
        class="mt16"
      />

      <div class="metric-grid mt16">
        <div class="metric" :class="noticeStatus?.enabled ? 'success' : 'warning'">
          <span>提醒开关</span>
          <strong>{{ noticeStatus?.enabled ? '已启用' : '未启用' }}</strong>
          <small>配置改动需重启后端</small>
        </div>
        <div class="metric" :class="noticeStatus?.running ? 'success' : 'warning'">
          <span>调度线程</span>
          <strong>{{ noticeStatus?.running ? '运行中' : '未运行' }}</strong>
          <small>每天 {{ noticeScheduleText }}</small>
        </div>
        <div class="metric">
          <span>上次执行</span>
          <strong>{{ formatDateTime(noticeStatus?.lastFinishedAt) }}</strong>
          <small>结果：{{ noticeLastResultText }}</small>
        </div>
        <div class="metric" :class="(noticeStatus?.consecutiveFailures ?? 0) > 0 ? 'danger' : ''">
          <span>连续失败</span>
          <strong>{{ noticeStatus?.consecutiveFailures ?? 0 }}</strong>
          <small>
            上次异常日 {{ noticeStatus?.lastWorkDate ?? '—' }} · 发送
            {{ noticeStatus?.lastSummary?.sent ?? 0 }} 人
          </small>
        </div>
      </div>

      <div class="toolbar notice-toolbar mt16">
        <el-date-picker
          v-model="noticeDate"
          type="date"
          value-format="YYYY-MM-DD"
          placeholder="异常日期"
          clearable
          style="max-width: 180px"
        />
        <el-select
          v-model="noticeStatusFilter"
          placeholder="全部状态"
          clearable
          style="max-width: 200px"
        >
          <el-option
            v-for="item in noticeStatusOptions"
            :key="item.value"
            :label="item.label"
            :value="item.value"
          />
        </el-select>
        <el-button type="primary" @click="searchNotice">查询</el-button>
      </div>

      <el-table :data="noticeLogs" v-loading="noticeLoading" class="mt16" empty-text="暂无推送记录">
        <el-table-column prop="workDate" label="异常日期" width="120" />
        <el-table-column prop="employeeName" label="员工" width="120" />
        <el-table-column prop="departmentName" label="部门" width="140" />
        <el-table-column label="异常" min-width="220">
          <template #default="{ row }">{{ formatAnomalyDetail(row.anomalyDetail) }}</template>
        </el-table-column>
        <el-table-column label="状态" width="150">
          <template #default="{ row }">
            <el-tag :type="noticeStatusTag(row.status)">{{ noticeStatusLabel(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="attempts" label="尝试" width="70" />
        <el-table-column label="发送时间" width="170">
          <template #default="{ row }">{{ formatDateTime(row.sentAt) }}</template>
        </el-table-column>
        <el-table-column prop="lastError" label="失败原因" min-width="180" show-overflow-tooltip />
      </el-table>

      <el-pagination
        v-model:current-page="noticePage"
        v-model:page-size="noticePageSize"
        :total="noticeTotal"
        :page-sizes="[20, 50, 100]"
        layout="total, sizes, prev, pager, next"
        class="mt16"
        @current-change="loadNotice"
        @size-change="searchNotice"
      />
    </div>
    <div class="section-card mt16">
      <div class="section-header">
        <div>
          <h2>周期提醒与月度核对</h2>
          <p>
            周一 10:00 推上周打卡、每月 28 号推当月考勤（1~27 号）、2 号让员工核对；
            核对逾期先催一次，满 3 天自动锁定。无排班部门只判断有没有正常上下班，不印具体时间。
          </p>
        </div>
        <el-button :icon="Refresh" :loading="periodLoading" @click="refreshPeriodTab">
          刷新
        </el-button>
      </div>

      <el-tabs v-model="periodTab" class="mt16">
        <el-tab-pane label="周期提醒" name="notice">
          <el-alert
            v-if="periodError"
            type="error"
            show-icon
            :closable="false"
            title="周期提醒数据读取失败"
            :description="periodError"
            class="mt16"
          />

          <div class="metric-grid mt16">
            <div class="metric" :class="periodStatus?.enabled ? 'success' : 'warning'">
              <span>提醒开关</span>
              <strong>{{ periodStatus?.enabled ? '已启用' : '未启用' }}</strong>
              <small>ATTENDANCE_PERIOD_NOTICE_ENABLED，改动需重启后端</small>
            </div>
            <div class="metric" :class="periodStatus?.running ? 'success' : 'warning'">
              <span>调度线程</span>
              <strong>{{ periodStatus?.running ? '运行中' : '未运行' }}</strong>
              <small>每天 {{ String(periodStatus?.hour ?? 10).padStart(2, '0') }}:00 检查</small>
            </div>
            <div class="metric">
              <span>上次执行</span>
              <strong>{{ formatDateTime(periodStatus?.lastFinishedAt) }}</strong>
              <small>结果：{{ periodStatus?.lastResult ?? '暂无' }}</small>
            </div>
            <div class="metric">
              <span>触发日</span>
              <strong>周一 / 28 号 / 2 号</strong>
              <small>核对截止 {{ periodStatus?.deadlineDay ?? 5 }} 号 · 逾期
                {{ periodStatus?.lockAfterDays ?? 3 }} 天锁定</small>
            </div>
          </div>

          <div class="toolbar notice-toolbar mt16">
            <el-select
              v-model="periodTypeFilter"
              placeholder="全部类型"
              clearable
              style="max-width: 180px"
            >
              <el-option label="周报（每周一）" value="weekly" />
              <el-option label="月报（每月 28 号）" value="monthly" />
              <el-option label="月度核对（每月 2 号）" value="reconcile" />
            </el-select>
            <el-input
              v-model="periodKeyFilter"
              placeholder="周期，例如 2026-W47 / 2026-11"
              clearable
              style="max-width: 240px"
            />
            <el-button type="primary" @click="searchPeriodLogs">查询</el-button>
          </div>

          <el-table
            :data="periodLogs"
            v-loading="periodLoading"
            class="mt16"
            empty-text="暂无周期提醒记录"
          >
            <el-table-column label="类型" width="130">
              <template #default="{ row }">{{ periodTypeLabel(row.noticeType) }}</template>
            </el-table-column>
            <el-table-column prop="periodKey" label="周期" width="120" />
            <el-table-column prop="employeeName" label="员工" width="120" />
            <el-table-column label="区间" width="200">
              <template #default="{ row }">
                {{ row.periodStart ?? '—' }} ~ {{ row.periodEnd ?? '—' }}
              </template>
            </el-table-column>
            <el-table-column label="异常/总天数" width="120">
              <template #default="{ row }">
                {{ row.absentDays ?? 0 }} / {{ row.totalDays ?? 0 }}
              </template>
            </el-table-column>
            <el-table-column label="状态" width="150">
              <template #default="{ row }">
                <el-tag :type="noticeStatusTag(row.status)">
                  {{ noticeStatusLabel(row.status) }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="发送时间" width="170">
              <template #default="{ row }">{{ formatDateTime(row.sentAt) }}</template>
            </el-table-column>
            <el-table-column prop="lastError" label="失败原因" min-width="160" show-overflow-tooltip />
          </el-table>

          <el-pagination
            v-model:current-page="periodPage"
            v-model:page-size="periodPageSize"
            :total="periodTotal"
            :page-sizes="[20, 50, 100]"
            layout="total, sizes, prev, pager, next"
            class="mt16"
            @current-change="loadPeriodLogs"
            @size-change="searchPeriodLogs"
          />
        </el-tab-pane>

        <el-tab-pane label="月度核对" name="reconcile">
          <el-alert
            v-if="reconcileError"
            type="error"
            show-icon
            :closable="false"
            title="核对数据读取失败"
            :description="reconcileError"
            class="mt16"
          />

          <div class="toolbar notice-toolbar mt16">
            <el-input
              v-model="reconcilePeriod"
              placeholder="周期，例如 2026-11"
              style="max-width: 180px"
            />
            <el-button @click="loadReconcile">查询</el-button>
            <el-button
              type="primary"
              :loading="reminding"
              :disabled="!reconcileUnconfirmedCount"
              @click="remindNow"
            >
              催办未确认（{{ reconcileUnconfirmedCount }}）
            </el-button>
            <el-button
              type="warning"
              :loading="locking"
              :disabled="!reconcileLockableCount"
              @click="lockNow"
            >
              立即锁定（{{ reconcileLockableCount }}）
            </el-button>
            <el-button
              type="success"
              :loading="approving"
              :disabled="!reconcileApprovableCount"
              @click="approveNow"
            >
              审核通过并结转余休（{{ reconcileApprovableCount }}）
            </el-button>
          </div>
          <el-alert
            type="info"
            :closable="false"
            show-icon
            class="mt16"
            title="审核通过后，已确认员工的「本月余休」会按每日工时换算成小时，结转到次月（例如余休 1 天 × 9 小时 = 9 小时）；次月请假/调休按小时自动抵扣。"
          />

          <div class="metric-grid mt16">
            <div class="metric success">
              <span>已确认</span>
              <strong>{{ reconcileSummary?.confirmed ?? 0 }}</strong>
              <small>员工点过「确认无误」</small>
            </div>
            <div class="metric warning">
              <span>待确认</span>
              <strong>{{ reconcileUnconfirmedCount }}</strong>
              <small>含已提出异议的人</small>
            </div>
            <div class="metric danger">
              <span>异议</span>
              <strong>{{ reconcileSummary?.disputed ?? 0 }}</strong>
              <small>异议只留痕，不改考勤、不进算分</small>
            </div>
            <div class="metric">
              <span>已锁定</span>
              <strong>{{ reconcileSummary?.locked ?? 0 }}</strong>
              <small>截止后仍未确认，到期自动锁</small>
            </div>
          </div>

          <el-table
            :data="reconcileItems"
            v-loading="reconcileLoading"
            class="mt16"
            empty-text="该周期暂无核对记录"
          >
            <el-table-column prop="employeeName" label="员工" width="120" />
            <el-table-column prop="departmentName" label="部门" width="160" />
            <el-table-column label="状态" width="120">
              <template #default="{ row }">
                <el-tag :type="reconcileStatusTag(row.status)">
                  {{ reconcileStatusLabel(row.status) }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="确认时间" width="170">
              <template #default="{ row }">{{ formatDateTime(row.confirmedAt) }}</template>
            </el-table-column>
            <el-table-column label="催办时间" width="170">
              <template #default="{ row }">{{ formatDateTime(row.remindSentAt) }}</template>
            </el-table-column>
            <el-table-column prop="disputeCount" label="异议数" width="90" />
          </el-table>

          <h3 class="mt16">
            余休结转（{{ nextPeriodKey(reconcilePeriod.trim()) }}，小时口径）
          </h3>
          <el-table
            :data="restBalances"
            v-loading="restBalanceLoading"
            empty-text="次月暂无余休结转记录（先确认，再点「审核通过并结转余休」）"
          >
            <el-table-column prop="employeeName" label="员工" width="110" />
            <el-table-column prop="departmentName" label="部门" width="150" />
            <el-table-column prop="sourcePeriodKey" label="来源月份" width="100" />
            <el-table-column label="余休(天)" width="90">
              <template #default="{ row }">{{ formatHours(row.carryDays) }}</template>
            </el-table-column>
            <el-table-column label="每日工时" width="90">
              <template #default="{ row }">{{ formatHours(row.dailyHours) }}</template>
            </el-table-column>
            <el-table-column label="结转(小时)" width="100">
              <template #default="{ row }">{{ formatHours(row.carryHours) }}</template>
            </el-table-column>
            <el-table-column label="本月请假抵扣(小时)" width="140">
              <template #default="{ row }">
                {{ formatHours(row.deductedHours) }}（{{ row.leaveDays }} 天）
              </template>
            </el-table-column>
            <el-table-column label="余额(小时)" width="100">
              <template #default="{ row }">
                <el-tag :type="row.remainingHours < 0 ? 'danger' : 'success'">
                  {{ formatHours(row.remainingHours) }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="审核时间" width="170">
              <template #default="{ row }">{{ formatDateTime(row.approvedAt) }}</template>
            </el-table-column>
          </el-table>

          <h3 class="mt16">异议记录</h3>
          <el-table :data="disputes" empty-text="暂无异议">
            <el-table-column prop="employeeName" label="员工" width="120" />
            <el-table-column prop="workDate" label="日期" width="120" />
            <el-table-column label="原因" width="120">
              <template #default="{ row }">{{ disputeReasonLabel(row.reason) }}</template>
            </el-table-column>
            <el-table-column prop="note" label="员工原话" min-width="200" show-overflow-tooltip />
            <el-table-column label="来源" width="100">
              <template #default="{ row }">{{ row.source === 'chat' ? '对话' : '卡片' }}</template>
            </el-table-column>
            <el-table-column prop="status" label="状态" width="100" />
          </el-table>
        </el-tab-pane>
      </el-tabs>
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
  fetchAttendanceDisputes,
  fetchAttendanceNoticeLogs,
  fetchAttendanceNoticeStatus,
  fetchAttendancePeriodNoticeLogs,
  fetchAttendancePeriodNoticeStatus,
  fetchAttendanceReconcile,
  fetchAttendanceRestBalances,
  fetchAttendanceSchedulerStatus,
  approveAttendanceReconcile,
  nextPeriodKey,
  lockAttendanceReconcile,
  remindAttendanceReconcile,
  triggerAttendanceSync,
  type AttendanceDisputeItem,
  type AttendanceNoticeLogItem,
  type AttendanceNoticeStatus,
  type AttendancePeriodNoticeLogItem,
  type AttendancePeriodNoticeStatus,
  type AttendanceReconcileItem,
  type AttendanceReconcileStatusValue,
  type AttendanceReconcileSummary,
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

const noticeStatus = ref<AttendanceNoticeStatus | null>(null)
const noticeLogs = ref<AttendanceNoticeLogItem[]>([])
const noticeTotal = ref(0)
const noticePage = ref(1)
const noticePageSize = ref(20)
const noticeDate = ref<string | null>('')
const noticeStatusFilter = ref<string | null>('')
const noticeLoading = ref(false)
const noticeError = ref('')

const noticeStatusOptions = [
  { value: 'sent', label: '已发送' },
  { value: 'failed', label: '失败' },
  { value: 'skipped_no_open_id', label: '跳过（未绑定飞书）' },
  { value: 'skipped_corrected', label: '跳过（已补卡）' },
]

const NOTICE_STATUS_LABELS: Record<string, string> = {
  pending: '待发送',
  sending: '发送中',
  sent: '已发送',
  failed: '失败',
  skipped_no_open_id: '跳过（未绑定飞书）',
  skipped_corrected: '跳过（已补卡）',
}

const noticeScheduleText = computed(() => {
  const hour = String(noticeStatus.value?.hour ?? 10).padStart(2, '0')
  const minute = String(noticeStatus.value?.minute ?? 0).padStart(2, '0')
  return `${hour}:${minute}`
})

const noticeLastResultText = computed(() => {
  const value = noticeStatus.value?.lastResult
  if (!value) return '暂无'
  const labels: Record<string, string> = {
    sent: '已发送',
    skipped: '当天无异常',
    error: '失败',
    skipped_locked: '跳过（其他实例执行中）',
  }
  return labels[value] ?? value
})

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

async function loadNotice() {
  noticeLoading.value = true
  noticeError.value = ''
  try {
    const [statusData, logsData] = await Promise.all([
      fetchAttendanceNoticeStatus(),
      fetchAttendanceNoticeLogs({
        workDate: noticeDate.value || undefined,
        status: noticeStatusFilter.value || undefined,
        page: noticePage.value,
        pageSize: noticePageSize.value,
      }),
    ])
    noticeStatus.value = statusData
    noticeLogs.value = logsData.items
    noticeTotal.value = logsData.total
  } catch (err) {
    noticeError.value = err instanceof Error ? err.message : '异常提醒数据读取失败'
  } finally {
    noticeLoading.value = false
  }
}

function searchNotice() {
  noticePage.value = 1
  void loadNotice()
}

function noticeStatusLabel(status: string) {
  return NOTICE_STATUS_LABELS[status] ?? status
}

function noticeStatusTag(status: string): 'success' | 'warning' | 'danger' | 'info' {
  if (status === 'sent') return 'success'
  if (status === 'failed') return 'danger'
  if (status === 'pending' || status === 'sending') return 'warning'
  return 'info'
}

function formatAnomalyDetail(detail: AttendanceNoticeLogItem['anomalyDetail']) {
  if (!detail?.length) return '—'
  return detail
    .map((entry) => {
      const label = entry.taskShiftType === 1 ? '加班班段' : `班段 ${entry.shiftSeq + 1}`
      const shift = entry.shift ? `（${entry.shift}）` : ''
      const types = entry.types
        .map(
          (type) =>
            ATTENDANCE_ANOMALY_LABELS[type as keyof typeof ATTENDANCE_ANOMALY_LABELS] ?? type,
        )
        .join('、')
      return `${label}${shift}：${types}`
    })
    .join('；')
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

// ── 周期提醒 / 月度核对（2026-12-14）────────────────────────

const periodTab = ref<'notice' | 'reconcile'>('notice')
const periodLoading = ref(false)
const periodError = ref('')
const periodStatus = ref<AttendancePeriodNoticeStatus | null>(null)
const periodLogs = ref<AttendancePeriodNoticeLogItem[]>([])
const periodTotal = ref(0)
const periodPage = ref(1)
const periodPageSize = ref(20)
const periodTypeFilter = ref<string | null>('')
const periodKeyFilter = ref('')

const reconcileLoading = ref(false)
const reconcileError = ref('')
const reconcilePeriod = ref(defaultPeriodKey())
const reconcileSummary = ref<AttendanceReconcileSummary | null>(null)
const reconcileItems = ref<AttendanceReconcileItem[]>([])
const disputes = ref<AttendanceDisputeItem[]>([])
const reminding = ref(false)
const locking = ref(false)
const approving = ref(false)
const restBalanceLoading = ref(false)
const restBalances = ref<Array<Record<string, any>>>([])

const PERIOD_TYPE_LABELS: Record<string, string> = {
  weekly: '周报',
  monthly: '月报',
  reconcile: '月度核对',
}

const RECONCILE_STATUS_LABELS: Record<AttendanceReconcileStatusValue, string> = {
  pending: '待确认',
  confirmed: '已确认',
  disputed: '有异议',
  reminded: '已催办',
  locked: '已锁定',
}

const DISPUTE_REASON_LABELS: Record<string, string> = {
  rest: '休息/请假',
  forgot: '忘了打卡',
  outside: '外出/外勤',
  system: '系统数据错',
  other: '其他',
}

const reconcileUnconfirmedCount = computed(() => {
  const summary = reconcileSummary.value
  if (!summary) return 0
  return summary.pending + summary.disputed
})

const reconcileLockableCount = computed(() => {
  const summary = reconcileSummary.value
  if (!summary) return 0
  return summary.pending + summary.disputed + summary.reminded
})

const reconcileApprovableCount = computed(() => {
  const summary = reconcileSummary.value
  if (!summary) return 0
  return (summary.confirmed ?? 0) + (summary.locked ?? 0)
})

function formatHours(value: number | null | undefined) {
  const num = Number(value ?? 0)
  return Number.isInteger(num) ? String(num) : num.toFixed(2).replace(/0+$/, '').replace(/\.$/, '')
}

async function loadPeriodLogs() {
  periodLoading.value = true
  periodError.value = ''
  try {
    const [statusData, logsData] = await Promise.all([
      fetchAttendancePeriodNoticeStatus(),
      fetchAttendancePeriodNoticeLogs({
        noticeType: periodTypeFilter.value || undefined,
        periodKey: periodKeyFilter.value.trim() || undefined,
        page: periodPage.value,
        pageSize: periodPageSize.value,
      }),
    ])
    periodStatus.value = statusData
    periodLogs.value = logsData.items
    periodTotal.value = logsData.total
  } catch (err) {
    periodError.value = err instanceof Error ? err.message : '周期提醒数据读取失败'
  } finally {
    periodLoading.value = false
  }
}

async function loadReconcile() {
  const key = reconcilePeriod.value.trim()
  if (!/^\d{4}-\d{2}$/.test(key)) {
    ElMessage.warning('周期格式应为 YYYY-MM，例如 2026-11')
    return
  }
  reconcileLoading.value = true
  restBalanceLoading.value = true
  reconcileError.value = ''
  try {
    const [data, disputeData, balanceData] = await Promise.all([
      fetchAttendanceReconcile(key),
      fetchAttendanceDisputes({ periodKey: key }),
      fetchAttendanceRestBalances(nextPeriodKey(key)).catch(() => ({ periodKey: key, items: [], total: 0 })),
    ])
    reconcileSummary.value = data.summary
    reconcileItems.value = data.items
    disputes.value = disputeData.items
    restBalances.value = (balanceData.items || []).map((item) => ({
      ...item,
      employeeName: item.employee_name,
      departmentName: item.department_name,
      sourcePeriodKey: item.source_period_key,
      carryDays: item.carry_days,
      dailyHours: item.daily_hours,
      carryHours: item.carry_hours,
      leaveDays: item.leave_days,
      deductedHours: item.deducted_hours,
      remainingHours: item.remaining_hours,
      approvedAt: item.approved_at,
    }))
  } catch (err) {
    reconcileError.value = err instanceof Error ? err.message : '核对数据读取失败'
  } finally {
    reconcileLoading.value = false
    restBalanceLoading.value = false
  }
}

function searchPeriodLogs() {
  periodPage.value = 1
  void loadPeriodLogs()
}

function refreshPeriodTab() {
  if (periodTab.value === 'reconcile') void loadReconcile()
  else void loadPeriodLogs()
}

async function remindNow() {
  try {
    await ElMessageBox.confirm(
      `将给 ${reconcileUnconfirmedCount.value} 名未确认的员工再发一次核对提醒，确定继续？`,
      '确认催办',
      { type: 'warning', confirmButtonText: '发送催办', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  reminding.value = true
  try {
    const result = await remindAttendanceReconcile(reconcilePeriod.value.trim())
    ElMessage.success(`催办已发送 ${result.sent ?? 0} 人`)
    await loadReconcile()
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '催办失败')
  } finally {
    reminding.value = false
  }
}

async function lockNow() {
  try {
    await ElMessageBox.confirm(
      '锁定后员工将无法再确认该月考勤，确定继续？',
      '确认锁定',
      { type: 'warning', confirmButtonText: '锁定', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  locking.value = true
  try {
    const result = await lockAttendanceReconcile(reconcilePeriod.value.trim())
    ElMessage.success(`已锁定 ${result.locked ?? 0} 人`)
    await loadReconcile()
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '锁定失败')
  } finally {
    locking.value = false
  }
}

async function approveNow() {
  const key = reconcilePeriod.value.trim()
  try {
    await ElMessageBox.confirm(
      `将把 ${key} 已确认/已锁定员工的余休按每日工时换算成小时，结转到 ${nextPeriodKey(key)}（次月请假按小时抵扣），确定继续？`,
      '审核通过并结转余休',
      { type: 'warning', confirmButtonText: '审核通过', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  approving.value = true
  try {
    const result = await approveAttendanceReconcile(key)
    ElMessage.success(
      `已结转 ${result.approved ?? 0} 人到 ${result.target_period_key}（未确认跳过 ${result.skipped_unconfirmed ?? 0} 人）`,
    )
    await loadReconcile()
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '审核失败')
  } finally {
    approving.value = false
  }
}

function periodTypeLabel(type: string) {
  return PERIOD_TYPE_LABELS[type] ?? type
}

function reconcileStatusLabel(status: AttendanceReconcileStatusValue) {
  return RECONCILE_STATUS_LABELS[status] ?? status
}

function reconcileStatusTag(
  status: AttendanceReconcileStatusValue,
): 'success' | 'warning' | 'danger' | 'info' {
  if (status === 'confirmed') return 'success'
  if (status === 'disputed') return 'danger'
  if (status === 'pending' || status === 'reminded') return 'warning'
  return 'info'
}

function disputeReasonLabel(reason: string) {
  return DISPUTE_REASON_LABELS[reason] ?? reason
}

function defaultPeriodKey() {
  const now = new Date()
  const month = new Date(now.getFullYear(), now.getMonth() - 1, 1)
  return `${month.getFullYear()}-${String(month.getMonth() + 1).padStart(2, '0')}`
}

onMounted(() => {
  loadStatus()
  loadNotice()
  loadPeriodLogs()
  loadReconcile()
})
</script>

<style scoped>
.sync-toolbar {
  align-items: center;
  flex-wrap: wrap;
}

.notice-toolbar {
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
