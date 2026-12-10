<template>
  <section class="page-panel" v-loading="loading">
    <div class="page-header">
      <div>
        <span class="eyebrow">MY WEEKLY REPORT</span>
        <h1 class="page-title">我的周报</h1>
        <p class="page-subtitle">
          每周提交一次：可以写文字汇报，也可以直接填表格，选一种提交即可。
          字段、指标和额外列都来自部门「员工周报模板」的已发布版本；模板没发布时不能提交，但可以先存草稿。
        </p>
      </div>
      <div class="header-actions">
        <el-select v-model="weekKey" style="width: 160px" @change="load">
          <el-option v-for="w in weekOptions" :key="w.value" :label="w.label" :value="w.value" />
        </el-select>
        <el-button v-if="!readonly" :loading="savingDraft" @click="save(false)">保存草稿</el-button>
        <el-button
          v-if="!readonly"
          type="primary"
          :loading="submitting"
          :disabled="config.published === false"
          @click="save(true)"
        >
          提交周报
        </el-button>
      </div>
    </div>

    <el-alert
      v-if="config.published === false"
      type="error"
      :closable="false"
      show-icon
      title="员工周报模板还没发布，暂时不能提交"
      description="可以先把内容存成草稿；等 HR 或部门负责人发布模板后再回来提交。"
      style="margin-bottom: 16px"
    />

    <el-alert
      v-if="config.enabled === false"
      type="warning"
      :closable="false"
      show-icon
      title="本部门的员工周报已暂停"
      description="仍可填写并保存，但不会计入汇总；如需恢复请联系 HR 或管理员。"
      style="margin-bottom: 16px"
    />

    <el-alert
      v-if="readonly"
      type="success"
      :closable="false"
      show-icon
      title="这份周报已提交，当前为只读"
      description="如需修改，请联系部门负责人或 HR 退回后再编辑。"
      style="margin-bottom: 16px"
    />

    <div class="status-bar">
      <div class="status-line">
        <strong>{{ config.departmentName || '我的部门' }}</strong>
        <span class="divider">·</span>
        <span>{{ weekKey }}</span>
        <span class="divider">·</span>
        <el-tag v-if="report?.status === 'SUBMITTED'" type="success" size="small">
          已提交{{ report.submittedAt ? `（${formatTime(report.submittedAt)}）` : '' }}
        </el-tag>
        <el-tag v-else-if="report" type="info" size="small">草稿未提交</el-tag>
        <el-tag v-else type="warning" size="small">本周还没填</el-tag>
      </div>
      <el-radio-group v-model="formType" :disabled="readonly">
        <el-radio-button value="text">文字版</el-radio-button>
        <el-radio-button value="sheet">表格版</el-radio-button>
      </el-radio-group>
    </div>

    <!-- 文字版：字段完全由部门员工模板驱动 -->
    <div v-if="formType === 'text'" class="section-card">
      <div class="section-header">
        <div>
          <h2>文字汇报</h2>
          <p>按部门模板填写；标「必填」的字段不填不能提交。</p>
        </div>
      </div>
      <div class="text-blocks">
        <label v-for="field in fields" :key="field.key" class="text-block">
          <span>
            {{ field.title }}
            <em v-if="field.required && !readonly">必填</em>
            <small v-if="field.source === 'general'" class="source-tag">通用</small>
          </span>

          <!-- 指标表格字段：指标来自后台配置，填「本周实际」 -->
          <template v-if="field.type === 'metric_table'">
            <small class="hint">这里填的「本周实际」是唯一进趋势和环比的数据。</small>
            <el-table :data="metricRows" stripe size="small" empty-text="后台还没给本部门配置指标">
              <el-table-column label="指标" min-width="150">
                <template #default="{ row }">{{ row.name }}</template>
              </el-table-column>
              <el-table-column label="周目标" width="100">
                <template #default="{ row }">{{ row.target || '—' }}</template>
              </el-table-column>
              <el-table-column label="单位" width="80">
                <template #default="{ row }">{{ row.unit || '—' }}</template>
              </el-table-column>
              <el-table-column label="本周实际" width="140">
                <template #default="{ row }">
                  <el-input v-model="row.actual" maxlength="64" placeholder="填实际值" :disabled="readonly" />
                </template>
              </el-table-column>
              <el-table-column label="环比" width="120">
                <template #default="{ row }">
                  <el-input v-model="row.mom" maxlength="32" placeholder="如 +5%" :disabled="readonly" />
                </template>
              </el-table-column>
              <el-table-column label="说明" min-width="160">
                <template #default="{ row }">
                  <el-input v-model="row.note" maxlength="2000" placeholder="口径 / 异常原因" :disabled="readonly" />
                </template>
              </el-table-column>
            </el-table>
          </template>

          <!-- 单选 / 多选 -->
          <el-select
            v-else-if="field.type === 'select'"
            :model-value="textValue(field.key)"
            clearable
            :disabled="readonly"
            placeholder="请选择"
            style="width: 280px"
            @update:model-value="(value: string) => setValue(field.key, value)"
          >
            <el-option v-for="option in field.options" :key="option" :label="option" :value="option" />
          </el-select>
          <el-select
            v-else-if="field.type === 'multiselect'"
            :model-value="arrayValue(field.key)"
            multiple
            :disabled="readonly"
            placeholder="可多选"
            style="width: 100%"
            @update:model-value="(value: string[]) => setValue(field.key, value)"
          >
            <el-option v-for="option in field.options" :key="option" :label="option" :value="option" />
          </el-select>

          <!-- 数字 -->
          <el-input
            v-else-if="field.type === 'number'"
            :model-value="textValue(field.key)"
            :disabled="readonly"
            maxlength="64"
            style="width: 280px"
            :placeholder="field.placeholder || '填数字，如 12'"
            @update:model-value="(value: string) => setValue(field.key, value)"
          />

          <!-- 长文本（默认） -->
          <el-input
            v-else
            :model-value="textValue(field.key)"
            type="textarea"
            :rows="5"
            :disabled="readonly"
            maxlength="8000"
            show-word-limit
            :placeholder="field.placeholder || undefined"
            @update:model-value="(value: string) => setValue(field.key, value)"
          />
        </label>
        <el-empty
          v-if="!fields.length"
          description="后台还没给本部门配置员工周报字段，请联系 HR 或部门负责人"
        />
      </div>
    </div>

    <!-- 表格版：指标 + 工作事项 -->
    <div v-else class="section-card">
      <div class="section-header">
        <div>
          <h2>表格汇报</h2>
          <p>指标来自部门模板；只有这里填的「本周实际」参与趋势和环比。</p>
        </div>
      </div>
      <el-table :data="metricRows" stripe empty-text="后台还没给本部门配置指标">
        <el-table-column label="指标" min-width="160">
          <template #default="{ row }">{{ row.name }}</template>
        </el-table-column>
        <el-table-column label="周目标" width="110">
          <template #default="{ row }">{{ row.target || '—' }}</template>
        </el-table-column>
        <el-table-column label="单位" width="90">
          <template #default="{ row }">{{ row.unit || '—' }}</template>
        </el-table-column>
        <el-table-column label="本周实际" width="150">
          <template #default="{ row }">
            <el-input v-model="row.actual" maxlength="64" placeholder="必填项之一" :disabled="readonly" />
          </template>
        </el-table-column>
        <el-table-column label="环比" width="130">
          <template #default="{ row }">
            <el-input v-model="row.mom" maxlength="32" placeholder="如 +5% / -3" :disabled="readonly" />
          </template>
        </el-table-column>
        <el-table-column label="说明" min-width="200">
          <template #default="{ row }">
            <el-input v-model="row.note" maxlength="2000" placeholder="口径 / 异常原因" :disabled="readonly" />
          </template>
        </el-table-column>
      </el-table>

      <div class="section-header" style="margin-top: 24px">
        <div>
          <h2>工作事项</h2>
          <p>一行一件事；风险单独写一列，会自动进上级的「需协调」清单。</p>
        </div>
        <el-button v-if="!readonly" @click="addRow">+ 添加一行</el-button>
      </div>
      <el-table :data="itemRows" stripe empty-text="至少加一行：工作事项 + 本周进展">
        <el-table-column label="序号" width="64" align="center">
          <template #default="{ $index }">{{ $index + 1 }}</template>
        </el-table-column>
        <el-table-column label="工作事项" min-width="200">
          <template #default="{ row }">
            <el-input v-model="row.title" maxlength="2000" :disabled="readonly" />
          </template>
        </el-table-column>
        <el-table-column label="负责人" width="120">
          <template #default="{ row }">
            <el-input v-model="row.owner" maxlength="64" :disabled="readonly" />
          </template>
        </el-table-column>
        <el-table-column label="计划完成日" width="150">
          <template #default="{ row }">
            <el-date-picker
              v-model="row.plannedDate"
              type="date"
              value-format="YYYY-MM-DD"
              :disabled="readonly"
              placeholder="选日期"
              style="width: 100%"
            />
          </template>
        </el-table-column>
        <el-table-column label="本周进展 / 结果" min-width="220">
          <template #default="{ row }">
            <el-input v-model="row.progress" type="textarea" :rows="2" maxlength="4000" :disabled="readonly" />
          </template>
        </el-table-column>
        <el-table-column label="完成度 %" width="110">
          <template #default="{ row }">
            <el-input v-model="row.completion" maxlength="16" placeholder="0-100" :disabled="readonly" />
          </template>
        </el-table-column>
        <el-table-column label="交付物 / 证据" min-width="170">
          <template #default="{ row }">
            <el-input v-model="row.deliverable" maxlength="4000" placeholder="链接 / 文件 / 数据" :disabled="readonly" />
          </template>
        </el-table-column>
        <el-table-column label="下周计划" min-width="170">
          <template #default="{ row }">
            <el-input v-model="row.nextPlan" maxlength="4000" :disabled="readonly" />
          </template>
        </el-table-column>
        <el-table-column label="风险 / 需协调" min-width="170">
          <template #default="{ row }">
            <el-input v-model="row.risk" maxlength="2000" :disabled="readonly" />
          </template>
        </el-table-column>
        <el-table-column
          v-for="col in config.extraColumns"
          :key="col"
          :label="col"
          min-width="130"
        >
          <template #default="{ row }">
            <el-input v-model="row.extra[col]" maxlength="500" :disabled="readonly" />
          </template>
        </el-table-column>
        <el-table-column v-if="!readonly" label="操作" width="80" fixed="right">
          <template #default="{ $index }">
            <el-button link type="danger" @click="itemRows.splice($index, 1)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 历史周报 -->
    <div class="section-card history-card">
      <div class="section-header">
        <div>
          <h2>历史周报</h2>
          <p>点「查看」按提交当时的模板快照展示，后台后来改模板不影响历史。</p>
        </div>
      </div>
      <el-table
        :data="historyItems"
        v-loading="historyLoading"
        stripe
        row-class-name="history-row"
        empty-text="还没有历史周报"
        @row-click="openHistory"
      >
        <el-table-column prop="weekKey" label="周次" width="130" />
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag :type="row.status === 'SUBMITTED' ? 'success' : 'info'" size="small">
              {{ row.status === 'SUBMITTED' ? '已提交' : '草稿' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="形式" width="100">
          <template #default="{ row }">{{ row.formType === 'sheet' ? '表格版' : '文字版' }}</template>
        </el-table-column>
        <el-table-column label="提交时间" min-width="170">
          <template #default="{ row }">
            {{ row.submittedAt ? formatTime(row.submittedAt) : '—' }}
          </template>
        </el-table-column>
        <el-table-column label="操作" width="100">
          <template #default="{ row }">
            <el-button link type="primary" @click.stop="openHistory(row)">查看</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="historyDialogVisible" title="周报详情" width="900px">
      <div v-loading="historyOpenLoading">
        <template v-if="historyReport">
          <div class="history-meta">
            <strong>{{ historyReport?.weekKey }}</strong>
            <el-tag :type="historyReport?.status === 'SUBMITTED' ? 'success' : 'info'" size="small">
              {{ historyReport?.status === 'SUBMITTED' ? '已提交' : '草稿' }}
            </el-tag>
            <span v-if="historyReport?.submittedAt">提交于 {{ formatTime(historyReport.submittedAt) }}</span>
          </div>

          <template v-if="historyReport?.formType === 'text'">
            <div v-for="field in historyTextFields" :key="field.key" class="readonly-field">
              <span class="readonly-label">{{ field.title }}</span>
              <p class="readonly-value">{{ historyTextValue(field.key) }}</p>
            </div>
          </template>

          <template v-if="historyMetrics.length">
            <h3 class="readonly-heading">指标</h3>
            <el-table :data="historyMetrics" stripe size="small">
              <el-table-column prop="name" label="指标" min-width="150" />
              <el-table-column prop="target" label="周目标" width="100" />
              <el-table-column prop="unit" label="单位" width="80" />
              <el-table-column prop="actual" label="本周实际" width="120" />
              <el-table-column prop="mom" label="环比" width="100" />
              <el-table-column prop="note" label="说明" min-width="180" />
            </el-table>
          </template>

          <template v-if="historyItemRows.length">
            <h3 class="readonly-heading">工作事项</h3>
            <el-table :data="historyItemRows" stripe size="small">
              <el-table-column label="序号" width="60" align="center">
                <template #default="{ $index }">{{ $index + 1 }}</template>
              </el-table-column>
              <el-table-column prop="title" label="工作事项" min-width="180" />
              <el-table-column prop="owner" label="负责人" width="100" />
              <el-table-column prop="plannedDate" label="计划完成日" width="120" />
              <el-table-column prop="progress" label="本周进展" min-width="200" />
              <el-table-column prop="completion" label="完成度 %" width="100" />
              <el-table-column prop="deliverable" label="交付物 / 证据" min-width="150" />
              <el-table-column prop="nextPlan" label="下周计划" min-width="150" />
              <el-table-column prop="risk" label="风险 / 需协调" min-width="150" />
              <el-table-column
                v-for="col in historyExtraColumns"
                :key="col"
                :label="col"
                min-width="120"
              >
                <template #default="{ row }">{{ row.extra?.[col] || '—' }}</template>
              </el-table-column>
            </el-table>
          </template>

          <el-empty
            v-if="historyReport?.formType === 'text' && !historyMetrics.length && !historyItemRows.length && !historyTextFields.length"
            description="这份周报没有可展示的内容"
          />
        </template>
        <el-empty v-else description="暂无内容" />
      </div>
    </el-dialog>
  </section>
</template>

<script setup lang="ts">
/**
 * 员工端周报页面（2026-12-10）。
 *
 * 口径：
 * 1. 员工每周一份自己的周报，字段 / 指标 / 额外列全部由部门**员工模板**驱动；
 * 2. 文字版与表格版二选一，切换不丢已填内容；
 * 3. 提交后只读；历史列表按**提交当时的模板快照**展示；
 * 4. 与主管端周报是两套权限与命名空间，本页不展示部门汇总。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { employeeWeeklyReportApi } from '@/api/employeeWeeklyReport'
import type { EmployeeWeeklyReportHistoryItem } from '@/api/employeeWeeklyReport'
import type {
  SaveMyWeekPayload,
  WeeklyReportDetail,
  WeeklyReportItemInput,
} from '@/api/weeklyReport'
import type {
  WeeklyReportDeptConfig,
  WeeklyReportField,
  WeeklyReportMetric,
} from '@/api/weeklyReportSettings'

const loading = ref(false)
const savingDraft = ref(false)
const submitting = ref(false)

const weekKey = ref('')
const config = ref<WeeklyReportDeptConfig>(emptyConfig())
const report = ref<WeeklyReportDetail | null>(null)

/** `{字段 key: 文本 或 选项数组}` —— 字段集合由部门员工模板决定。 */
const text = reactive<Record<string, string | string[]>>({})

/** 这次选的形态：文字版 or 表格版（二选一，切换不丢已填内容）。 */
const formType = ref<'text' | 'sheet'>('text')

/** 已提交的周报只读。 */
const readonly = computed(() => report.value?.status === 'SUBMITTED')

/** 当前编辑内容：已提交按快照渲染；草稿 / 新填报按当前生效模板。 */
const fields = computed<WeeklyReportField[]>(() => {
  const snapshot = report.value?.templateSnapshot
  if (snapshot?.length) return snapshot
  return config.value.fields ?? config.value.textSections ?? []
})

function emptyConfig(): WeeklyReportDeptConfig {
  return {
    departmentId: '',
    departmentName: '',
    enabled: true,
    extraColumns: [],
    fields: [],
    textSections: [],
    generalFields: [],
    metrics: [],
    publishedVersion: null,
    publishedAt: null,
    hasUnpublishedChanges: false,
    published: undefined,
  }
}

function textValue(key: string): string {
  const value = text[key]
  return typeof value === 'string' ? value : ''
}

function arrayValue(key: string): string[] {
  const value = text[key]
  return Array.isArray(value) ? value : []
}

function setValue(key: string, value: string | string[]) {
  text[key] = value
}

function isFilled(value: string | string[] | undefined): boolean {
  if (Array.isArray(value)) return value.some((item) => item.trim())
  return Boolean((value ?? '').trim())
}

interface MetricRow extends WeeklyReportMetric {
  actual: string
  mom: string
  note: string
}

const metricRows = ref<MetricRow[]>([])
const itemRows = ref<WeeklyReportItemInput[]>([])

/** 最近 10 个 ISO 周（含本周）。 */
const weekOptions = computed(() => {
  const options: Array<{ value: string; label: string }> = []
  const cursor = new Date()
  for (let i = 0; i < 10; i += 1) {
    const value = isoWeekKey(cursor)
    options.push({ value, label: i === 0 ? `${value}（本周）` : value })
    cursor.setDate(cursor.getDate() - 7)
  }
  return options
})

function isoWeekKey(input: Date): string {
  const date = new Date(Date.UTC(input.getFullYear(), input.getMonth(), input.getDate()))
  const day = date.getUTCDay() || 7
  date.setUTCDate(date.getUTCDate() + 4 - day)
  const yearStart = new Date(Date.UTC(date.getUTCFullYear(), 0, 1))
  const week = Math.ceil(((date.getTime() - yearStart.getTime()) / 86400000 + 1) / 7)
  return `${date.getUTCFullYear()}-W${String(week).padStart(2, '0')}`
}

function formatTime(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

function emptyItem(): WeeklyReportItemInput {
  return {
    title: '',
    owner: '',
    plannedDate: '',
    progress: '',
    completion: '',
    deliverable: '',
    nextPlan: '',
    risk: '',
    extra: {},
  }
}

function addRow() {
  itemRows.value.push(emptyItem())
}

function resetText() {
  for (const key of Object.keys(text)) delete text[key]
}

function normalizeContent(
  raw: Record<string, unknown> | null | undefined,
): Record<string, string | string[]> {
  const out: Record<string, string | string[]> = {}
  for (const [key, value] of Object.entries(raw ?? {})) {
    if (typeof value === 'string') out[key] = value
    else if (Array.isArray(value)) out[key] = value.map((item) => String(item))
  }
  return out
}

function applyReport(detail: WeeklyReportDetail | null) {
  report.value = detail
  if (!detail) {
    resetText()
    formType.value = 'text'
    metricRows.value = (config.value.metrics ?? []).map((m) => ({
      ...m,
      actual: '',
      mom: '',
      note: '',
    }))
    itemRows.value = [emptyItem()]
    return
  }
  resetText()
  Object.assign(text, normalizeContent(detail.textContent))
  formType.value = detail.formType

  if (detail.status === 'SUBMITTED') {
    // 已提交只读：指标按**提交时的快照值**展示，后台改模板不影响这一期。
    metricRows.value = detail.metrics.map((m, index) => ({
      id: index + 1,
      metricKey: m.metricKey,
      name: m.name,
      target: m.target,
      unit: m.unit,
      sortOrder: index,
      active: true,
      actual: m.actual,
      mom: m.mom,
      note: m.note,
    }))
  } else {
    const saved = new Map(detail.metrics.map((m) => [m.metricKey, m]))
    metricRows.value = (config.value.metrics ?? []).map((m) => {
      const value = saved.get(m.metricKey)
      return { ...m, actual: value?.actual ?? '', mom: value?.mom ?? '', note: value?.note ?? '' }
    })
    // 已停用的指标若这一期有值，也按快照展示，避免员工以为数据丢了
    for (const value of detail.metrics) {
      if (!metricRows.value.some((row) => row.metricKey === value.metricKey)) {
        metricRows.value.push({
          id: -1 - metricRows.value.length,
          metricKey: value.metricKey,
          name: value.name,
          target: value.target,
          unit: value.unit,
          sortOrder: 99,
          active: false,
          actual: value.actual,
          mom: value.mom,
          note: value.note,
        })
      }
    }
  }

  itemRows.value = detail.items.length
    ? detail.items.map((i) => ({ ...i, extra: { ...i.extra } }))
    : [emptyItem()]
}

async function load() {
  loading.value = true
  try {
    const res = await employeeWeeklyReportApi.getMy(weekKey.value || undefined)
    weekKey.value = res.weekKey
    config.value = res.config
    applyReport(res.report)
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '周报加载失败')
  } finally {
    loading.value = false
  }
}

function validate(): string | null {
  if (config.value.published === false) {
    return '员工周报模板尚未发布，请联系 HR 或部门负责人发布后再提交'
  }
  if (formType.value === 'text') {
    for (const field of fields.value) {
      if (field.type === 'metric_table') continue
      const value = text[field.key]
      if (!isFilled(value)) {
        if (field.required) return `「${field.title}」不能为空`
        continue
      }
      if (field.type === 'number') {
        const raw = String(value).replace(/[%,]/g, '').trim()
        if (Number.isNaN(Number(raw))) return `「${field.title}」请填数字`
      }
      if (field.type === 'select' && !field.options.includes(String(value))) {
        return `「${field.title}」请从选项里选一个`
      }
      if (
        field.type === 'multiselect' &&
        arrayValue(field.key).some((item) => !field.options.includes(item))
      ) {
        return `「${field.title}」有不在选项里的值`
      }
    }
    const hasText = Object.values(text).some(isFilled)
    const hasMetric = metricRows.value.some((row) => row.actual.trim())
    if (!hasText && !hasMetric) return '文字版至少要写一段内容'
    return null
  }

  if (!metricRows.value.some((row) => row.actual.trim())) {
    return '表格版至少要填一个指标的本周实际值'
  }
  const complete = itemRows.value.filter((row) => row.title.trim() && row.progress.trim())
  if (!complete.length) return '表格版至少要有一行事项（工作事项 + 本周进展）'
  for (const row of itemRows.value) {
    const value = row.completion.trim().replace(/%$/, '')
    if (!value) continue
    const number = Number(value)
    if (Number.isNaN(number) || number < 0 || number > 100) {
      return `「${row.title || '未命名事项'}」的完成度必须是 0-100 的数字`
    }
  }
  return null
}

function buildPayload(submit: boolean): SaveMyWeekPayload {
  return {
    weekKey: weekKey.value,
    formType: formType.value,
    textContent: { ...text },
    metrics: metricRows.value
      .filter((row) => row.id > 0)
      .map((row) => ({
        metricKey: row.metricKey,
        actual: row.actual.trim(),
        mom: row.mom.trim(),
        note: row.note.trim(),
      })),
    items: itemRows.value.map((row) => ({
      ...row,
      completion: row.completion.trim().replace(/%$/, ''),
      extra: { ...row.extra },
    })),
    submit,
  }
}

async function save(submit: boolean) {
  if (!weekKey.value || readonly.value) return
  if (submit) {
    const message = validate()
    if (message) {
      ElMessage.warning(message)
      return
    }
  }
  const flag = submit ? submitting : savingDraft
  flag.value = true
  try {
    const res = await employeeWeeklyReportApi.saveMy(buildPayload(submit))
    applyReport(res.item)
    ElMessage.success(submit ? '周报已提交' : '草稿已保存')
    void loadHistory()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '保存失败')
  } finally {
    flag.value = false
  }
}

// ─────────────────────────────────────────────────────────────
// 历史周报（只读详情）
// ─────────────────────────────────────────────────────────────

const historyItems = ref<EmployeeWeeklyReportHistoryItem[]>([])
const historyLoading = ref(false)
const historyDialogVisible = ref(false)
const historyOpenLoading = ref(false)
const historyReport = ref<WeeklyReportDetail | null>(null)

/** 历史详情按提交当时的模板快照展示。 */
const historyFields = computed<WeeklyReportField[]>(() => {
  const snapshot = historyReport.value?.templateSnapshot
  if (snapshot?.length) return snapshot
  return config.value.fields ?? []
})

/** 文字字段单独渲染；`metric_table` 归到下面的指标表。 */
const historyTextFields = computed(() =>
  historyFields.value.filter((field) => field.type !== 'metric_table'),
)

const historyMetrics = computed(() => historyReport.value?.metrics ?? [])
const historyItemRows = computed(() => historyReport.value?.items ?? [])
const historyExtraColumns = computed(() => {
  const columns = new Set(config.value.extraColumns ?? [])
  for (const item of historyItemRows.value) {
    for (const key of Object.keys(item.extra ?? {})) columns.add(key)
  }
  return [...columns]
})

function displayText(value: string | string[] | undefined): string {
  if (Array.isArray(value)) return value.length ? value.join('、') : '—'
  return value?.trim() ? value : '—'
}

function historyTextValue(key: string): string {
  return displayText(historyReport.value?.textContent?.[key])
}

async function loadHistory() {
  historyLoading.value = true
  try {
    const res = await employeeWeeklyReportApi.history(12)
    historyItems.value = res.items
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '历史周报加载失败')
  } finally {
    historyLoading.value = false
  }
}

async function openHistory(row: EmployeeWeeklyReportHistoryItem) {
  // 先打开弹窗再请求 ⇒ 加载期间用户能看到 loading，而不是点了没反应。
  historyReport.value = null
  historyDialogVisible.value = true
  historyOpenLoading.value = true
  try {
    const res = await employeeWeeklyReportApi.getReport(row.reportId)
    historyReport.value = res.item
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '周报详情加载失败')
    historyDialogVisible.value = false
  } finally {
    historyOpenLoading.value = false
  }
}

onMounted(() => {
  void load()
  void loadHistory()
})
</script>

<style scoped>
.header-actions {
  display: flex;
  gap: 12px;
  align-items: center;
}

.status-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  margin-bottom: 16px;
  padding: 12px 16px;
  border-radius: 10px;
  background: var(--el-fill-color-light, #f5f7fa);
}

.status-line {
  display: flex;
  align-items: center;
  gap: 8px;
}

.divider {
  color: var(--el-text-color-placeholder, #c0c4cc);
}

.text-blocks {
  display: grid;
  gap: 18px;
}

.text-block {
  display: grid;
  gap: 8px;
}

.text-block > span {
  font-weight: 600;
}

.text-block em {
  font-style: normal;
  font-size: 12px;
  color: var(--el-color-danger, #f56c6c);
}

.source-tag {
  margin-left: 6px;
  font-weight: 400;
  font-size: 12px;
  color: var(--el-text-color-secondary, #909399);
}

.hint {
  color: var(--el-text-color-secondary, #909399);
}

.history-card {
  margin-top: 20px;
}

:deep(.history-row) {
  cursor: pointer;
}

.history-meta {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}

.readonly-field {
  margin-bottom: 14px;
}

.readonly-label {
  display: block;
  margin-bottom: 4px;
  font-weight: 600;
}

.readonly-value {
  margin: 0;
  padding: 8px 12px;
  border-radius: 8px;
  white-space: pre-wrap;
  background: var(--el-fill-color-light, #f5f7fa);
}

.readonly-heading {
  margin: 20px 0 10px;
  font-size: 16px;
}
</style>
