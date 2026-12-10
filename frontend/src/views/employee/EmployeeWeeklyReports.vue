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
        <el-button
          v-if="!readonly"
          :loading="savingDraft"
          :disabled="Boolean(loadError)"
          @click="save(false)"
        >
          保存草稿
        </el-button>
        <el-button
          v-if="!readonly"
          type="primary"
          :loading="submitting"
          :disabled="config.published === false || Boolean(loadError)"
          @click="save(true)"
        >
          提交周报
        </el-button>
      </div>
    </div>

    <el-alert
      v-if="loadError"
      type="error"
      :closable="false"
      show-icon
      title="员工周报加载失败，暂时不能填写"
      :description="loadError"
      style="margin-bottom: 16px"
    />

    <el-alert
      v-if="config.published === false && !loadError"
      type="error"
      :closable="false"
      show-icon
      title="员工周报模板还没发布，暂时不能提交"
      description="可以先把内容存成草稿；等 HR 或部门负责人发布模板后再回来提交。"
      style="margin-bottom: 16px"
    />

    <el-alert
      v-if="config.enabled === false && !loadError"
      type="warning"
      :closable="false"
      show-icon
      title="本部门的员工周报模板已停用"
      description="仍可查看和记录本周内容；汇总口径不受此处影响。如需恢复请联系 HR 或管理员。"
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
            <WeeklyReportMetricTable
              :rows="metricRows"
              :readonly="readonly"
              compact
              size="small"
              hint="这里填的「本周实际」是唯一进趋势和环比的数据。"
            />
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
      <WeeklyReportMetricTable
        :rows="metricRows"
        :readonly="readonly"
        actual-placeholder="必填项之一"
        mom-placeholder="如 +5% / -3"
      />

      <div class="section-header" style="margin-top: 24px">
        <div>
          <h2>工作事项</h2>
          <p>一行一件事；风险单独写一列，会自动进上级的「需协调」清单。</p>
        </div>
        <el-button v-if="!readonly" @click="addRow">+ 添加一行</el-button>
      </div>
      <WeeklyReportItemTable
        :rows="itemRows"
        :extra-columns="config.extraColumns"
        :readonly="readonly"
      />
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
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { employeeWeeklyReportApi } from '@/api/employeeWeeklyReport'
import type { EmployeeWeeklyReportHistoryItem } from '@/api/employeeWeeklyReport'
import type { WeeklyReportDetail, WeeklyReportItemInput } from '@/api/weeklyReport'
import type {
  WeeklyReportDeptConfig,
  WeeklyReportField,
} from '@/api/weeklyReportSettings'
import WeeklyReportItemTable from '../WeeklyReportItemTable.vue'
import WeeklyReportMetricTable from '../WeeklyReportMetricTable.vue'
import {
  applyWeeklyReportState,
  buildWeekOptions,
  buildWeeklyReportPayload,
  createEmptyWeeklyReportConfig,
  emptyWeeklyReportItem,
  formatTime,
  normalizeWeekKey,
  resolveWeeklyReportFields,
  validateWeeklyReportForm,
  type WeeklyReportMetricRow,
} from '../weeklyReportForm'

const route = useRoute()

const loading = ref(false)
const savingDraft = ref(false)
const submitting = ref(false)
/** getMy 403（HR / 主管 / 未配部门）时保留错误态，避免留一个可点但必失败的提交按钮。 */
const loadError = ref('')

// 飞书提醒深链 `/employee/weekly-reports?weekKey=YYYY-Www`
const weekKey = ref(normalizeWeekKey(route.query.weekKey))
const config = ref<WeeklyReportDeptConfig>(createEmptyWeeklyReportConfig())
const report = ref<WeeklyReportDetail | null>(null)

/** `{字段 key: 文本 或 选项数组}` —— 字段集合由部门员工模板决定。 */
const text = reactive<Record<string, string | string[]>>({})

/** 这次选的形态：文字版 or 表格版（二选一，切换不丢已填内容）。 */
const formType = ref<'text' | 'sheet'>('text')

/** 已提交的周报只读。 */
const readonly = computed(() => report.value?.status === 'SUBMITTED')

/** 当前编辑内容：已提交按快照渲染；草稿 / 新填报按当前生效模板。 */
const fields = computed<WeeklyReportField[]>(() =>
  resolveWeeklyReportFields(config.value, report.value),
)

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

const metricRows = ref<WeeklyReportMetricRow[]>([])
const itemRows = ref<WeeklyReportItemInput[]>([])

const weekOptions = computed(() => buildWeekOptions())

function addRow() {
  itemRows.value.push(emptyWeeklyReportItem())
}

function resetText() {
  for (const key of Object.keys(text)) delete text[key]
}

function applyReport(detail: WeeklyReportDetail | null) {
  report.value = detail
  // 员工端已提交按快照只读展示；主管端不传该选项，保持「可更新重提」。
  const state = applyWeeklyReportState(config.value, detail, {
    submittedSnapshot: true,
  })
  resetText()
  Object.assign(text, state.text)
  formType.value = state.formType
  metricRows.value = state.metricRows
  itemRows.value = state.itemRows
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const res = await employeeWeeklyReportApi.getMy(weekKey.value || undefined)
    weekKey.value = res.weekKey
    config.value = res.config
    applyReport(res.report)
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : '周报加载失败'
    ElMessage.error(loadError.value)
  } finally {
    loading.value = false
  }
}

function validate(): string | null {
  return validateWeeklyReportForm({
    config: config.value,
    formType: formType.value,
    fields: fields.value,
    text,
    metricRows: metricRows.value,
    itemRows: itemRows.value,
  })
}

function buildPayload(submit: boolean) {
  return buildWeeklyReportPayload({
    weekKey: weekKey.value,
    formType: formType.value,
    text,
    metricRows: metricRows.value,
    itemRows: itemRows.value,
    submit,
  })
}

async function save(submit: boolean) {
  if (!weekKey.value || readonly.value || loadError.value) return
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

/** 历史详情按提交当时的模板快照展示；缺快照时与当前编辑区同一兜底。 */
const historyFields = computed<WeeklyReportField[]>(() =>
  resolveWeeklyReportFields(config.value, historyReport.value),
)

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
