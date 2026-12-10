<template>
  <section class="page-panel" v-loading="loading">
    <div class="page-header">
      <div>
        <span class="eyebrow">WEEKLY REPORT OVERVIEW</span>
        <h1 class="page-title">周报汇总</h1>
        <p class="page-subtitle">
          按部门查看本周主管周报与员工周报的提交情况：主管端看本部门，HR / 管理员看全部部门。
          员工周报展开后可查看已交报告和未交名单。
        </p>
      </div>
      <div class="header-actions">
        <el-select v-model="weekKey" style="width: 170px" @change="load">
          <el-option v-for="w in weekOptions" :key="w.value" :label="w.label" :value="w.value" />
        </el-select>
        <el-button :loading="loading" @click="load">刷新</el-button>
      </div>
    </div>

    <el-alert
      v-if="loadError"
      type="error"
      :closable="false"
      show-icon
      title="周报汇总加载失败"
      :description="loadError"
      style="margin-bottom: 16px"
    />

    <el-empty
      v-if="!loading && !loadError && !departments.length"
      description="本周没有可汇总的部门"
    />

    <el-table
      v-else-if="!loadError && departments.length"
      :data="departments"
      stripe
      row-key="departmentId"
      empty-text="本周没有可汇总的部门"
    >
      <el-table-column type="expand">
        <template #default="{ row }">
          <div class="expand-panel">
            <div class="expand-block">
              <span class="expand-label">已交员工周报（{{ row.employeeReports.submitted }} 份）</span>
              <template v-if="submittedReports(row).length">
                <el-button
                  v-for="item in submittedReports(row)"
                  :key="item.reportId"
                  link
                  type="primary"
                  @click="openReport(item.reportId, item.name)"
                >
                  {{ item.name }}（{{ item.submittedAt ? formatTime(item.submittedAt) : '未提交' }}）
                </el-button>
              </template>
              <span v-else class="expand-empty">暂无已交报告</span>
            </div>
            <div class="expand-block">
              <span class="expand-label">未交名单（{{ row.employeeReports.pending }} 人）</span>
              <template v-if="row.employeeReports.pendingEmployees.length">
                <el-tag
                  v-for="employee in row.employeeReports.pendingEmployees"
                  :key="employee.employeeId"
                  type="warning"
                  size="small"
                >
                  {{ employee.name }}
                </el-tag>
              </template>
              <span v-else class="expand-empty">本部门员工均已提交</span>
            </div>
          </div>
        </template>
      </el-table-column>

      <el-table-column prop="departmentName" label="部门" min-width="160" />

      <el-table-column label="主管周报" min-width="320">
        <template #default="{ row }">
          <template v-if="row.leaderReport.submitted">
            <el-tag type="success" size="small">已提交</el-tag>
            <span class="cell-text">{{ row.leaderReport.reporterName || '—' }}</span>
            <span class="cell-text">
              {{ row.leaderReport.submittedAt ? formatTime(row.leaderReport.submittedAt) : '—' }}
            </span>
            <el-tag v-if="row.leaderReport.riskCount" type="warning" size="small">
              风险 {{ row.leaderReport.riskCount }} 项
            </el-tag>
            <el-button
              v-if="row.leaderReport.reportId"
              link
              type="primary"
              @click="openReport(row.leaderReport.reportId, row.leaderReport.reporterName || row.departmentName)"
            >
              查看
            </el-button>
          </template>
          <el-tag v-else type="warning" size="small">未提交</el-tag>
        </template>
      </el-table-column>

      <el-table-column label="员工周报" min-width="280">
        <template #default="{ row }">
          <div class="employee-stats">
            <el-tag type="success" size="small">
              已交 {{ row.employeeReports.submitted }} / {{ row.employeeReports.total }}
            </el-tag>
            <el-tag v-if="row.employeeReports.pending" type="warning" size="small">
              未交 {{ row.employeeReports.pending }}
            </el-tag>
            <span v-else class="cell-text">全部已交</span>
          </div>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="detailVisible" title="周报详情" width="900px">
      <div v-loading="detailLoading">
        <el-alert
          v-if="detailError"
          type="error"
          :closable="false"
          show-icon
          title="周报详情加载失败"
          :description="detailError"
          style="margin-bottom: 16px"
        />
        <template v-if="detail">
          <div class="detail-meta">
            <strong>{{ detail.reporterName }}</strong>
            <span>{{ detail.weekKey }}</span>
            <el-tag :type="detail.status === 'SUBMITTED' ? 'success' : 'info'" size="small">
              {{ detail.status === 'SUBMITTED' ? '已提交' : '草稿' }}
            </el-tag>
            <span>{{ detail.formType === 'sheet' ? '表格版' : '文字版' }}</span>
            <span v-if="detail.submittedAt">提交于 {{ formatTime(detail.submittedAt) }}</span>
          </div>

          <template v-if="detail.formType === 'text'">
            <div v-for="field in detailFields" :key="field.key" class="detail-field">
              <span class="detail-label">{{ field.title }}</span>
              <p class="detail-value">{{ detailText(field.key) }}</p>
            </div>
          </template>

          <template v-if="detail.metrics.length">
            <h3 class="detail-heading">指标</h3>
            <el-table :data="detail.metrics" stripe size="small">
              <el-table-column prop="name" label="指标" min-width="150" />
              <el-table-column prop="target" label="周目标" width="100" />
              <el-table-column prop="unit" label="单位" width="80" />
              <el-table-column prop="actual" label="本周实际" width="120" />
              <el-table-column prop="mom" label="环比" width="100" />
              <el-table-column prop="note" label="说明" min-width="180" />
            </el-table>
          </template>

          <template v-if="detail.items.length">
            <h3 class="detail-heading">工作事项</h3>
            <el-table :data="detail.items" stripe size="small">
              <el-table-column label="序号" width="60" align="center">
                <template #default="{ $index }">{{ $index + 1 }}</template>
              </el-table-column>
              <el-table-column prop="title" label="工作事项" min-width="180" />
              <el-table-column prop="owner" label="负责人" width="100" />
              <el-table-column prop="plannedDate" label="计划完成日" width="120" />
              <el-table-column prop="progress" label="本周进展" min-width="200" />
              <el-table-column prop="completion" label="完成度 %" width="100" />
              <el-table-column prop="risk" label="风险 / 需协调" min-width="150" />
            </el-table>
          </template>

          <el-empty
            v-if="!detail.items.length && !detail.metrics.length && !detailFields.length"
            description="这份周报没有可展示的内容"
          />
        </template>
        <el-empty v-else-if="!detailLoading && !detailError" description="暂无内容" />
      </div>
    </el-dialog>
  </section>
</template>

<script setup lang="ts">
/**
 * 周报汇总页（2026-12-10）。
 *
 * 口径：
 * 1. HR / 管理员看全部部门，部门主管只看自己管辖的部门（后端按角色过滤）；
 * 2. 一行一个部门：主管周报（交没交 / 汇报人 / 时间 / 详情）+ 员工周报
 *    （已交 x / 总 y，展开看已交报告与未交名单）；
 * 3. 汇总接口 `GET /weekly-reports/overview`，详情复用 `GET /weekly-reports/{id}`。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { weeklyReportApi } from '@/api/weeklyReport'
import type {
  WeeklyReportDetail,
  WeeklyReportOverviewDepartment,
} from '@/api/weeklyReport'
import type { WeeklyReportField } from '@/api/weeklyReportSettings'
import {
  buildWeekOptions,
  formatTime,
  normalizeWeekKey,
} from '../weeklyReportForm'

const route = useRoute()

const loading = ref(false)
const loadError = ref('')
// 飞书提醒深链 `?weekKey=YYYY-Www`；为空时由后端回退到本周。
const weekKey = ref(normalizeWeekKey(route.query.weekKey))
const departments = ref<WeeklyReportOverviewDepartment[]>([])

const weekOptions = computed(() => buildWeekOptions())

/** 后端 `reports` 含草稿；「已交」列表只列真正提交的，草稿人算未交。 */
function submittedReports(row: WeeklyReportOverviewDepartment) {
  return row.employeeReports.reports.filter((item) => item.status === 'SUBMITTED')
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const res = await weeklyReportApi.getOverview(weekKey.value || undefined)
    weekKey.value = res.weekKey
    departments.value = res.departments
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : '周报汇总加载失败，请稍后重试'
    departments.value = []
  } finally {
    loading.value = false
  }
}

// ─────────────────────────────────────────────────────────────
// 周报详情弹层
// ─────────────────────────────────────────────────────────────

const detailVisible = ref(false)
const detailLoading = ref(false)
// 详情失败只影响弹层：绝不能写页面级 loadError，否则一张报告 403 会把整张汇总表隐藏。
const detailError = ref('')
const detail = ref<WeeklyReportDetail | null>(null)

const detailFields = computed<WeeklyReportField[]>(() => detail.value?.templateSnapshot ?? [])

function detailText(key: string): string {
  const value = detail.value?.textContent?.[key]
  if (Array.isArray(value)) return value.length ? value.join('、') : '—'
  return value?.trim() ? value : '—'
}

async function openReport(reportId: string, reporterName?: string) {
  detailVisible.value = true
  detailLoading.value = true
  detailError.value = ''
  detail.value = null
  try {
    const res = await weeklyReportApi.getReport(reportId)
    detail.value = reporterName ? { ...res.item, reporterName } : res.item
  } catch (error) {
    detailError.value = error instanceof Error ? error.message : '周报详情加载失败'
  } finally {
    detailLoading.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.header-actions {
  display: flex;
  gap: 12px;
  align-items: center;
}

.cell-text {
  margin: 0 6px;
  font-size: 13px;
  color: var(--el-text-color-secondary, #909399);
}

.employee-stats {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}

.expand-panel {
  display: grid;
  gap: 12px;
  padding: 8px 16px 12px 48px;
}

.expand-block {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}

.expand-label {
  font-weight: 600;
  font-size: 13px;
}

.expand-empty {
  font-size: 13px;
  color: var(--el-text-color-secondary, #909399);
}

.detail-meta {
  display: flex;
  gap: 12px;
  align-items: center;
  margin-bottom: 16px;
  color: var(--el-text-color-secondary, #909399);
}

.detail-field {
  display: grid;
  gap: 4px;
  margin-bottom: 14px;
}

.detail-label {
  font-weight: 600;
  font-size: 13px;
}

.detail-value {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
}

.detail-heading {
  margin: 20px 0 10px;
  font-size: 15px;
}
</style>
