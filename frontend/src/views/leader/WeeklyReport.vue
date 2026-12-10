<template>
  <section class="page-panel" v-loading="loading">
    <div class="page-header">
      <div>
        <span class="eyebrow">WEEKLY REPORT</span>
        <h1 class="page-title">周报汇报</h1>
        <p class="page-subtitle">
          每周提交一次：可以用文字汇报，也可以直接填表格，选一种提交即可（切换标签不会丢已填内容）。
          字段、指标和额外列都来自后台「周报模板设置」的已发布模板；后台改了要先发布，刷新这里才会变。
        </p>
      </div>
      <div class="header-actions">
        <el-select v-model="weekKey" style="width: 150px" @change="load">
          <el-option v-for="w in weekOptions" :key="w.value" :label="w.label" :value="w.value" />
        </el-select>
        <el-button :loading="savingDraft" @click="save(false)">保存草稿</el-button>
        <el-button
          type="primary"
          :loading="submitting"
          :disabled="config.published === false"
          @click="save(true)"
        >
          {{ report?.status === 'SUBMITTED' ? '更新并重新提交' : '提交周报' }}
        </el-button>
      </div>
    </div>

    <el-alert
      v-if="config.published === false"
      type="error"
      :closable="false"
      show-icon
      title="本部门周报模板还没发布，暂时不能提交"
      description="后台配置改完要由 HR 或管理员点「发布生效」。你可以先写草稿，发布后再提交。"
      style="margin-bottom: 16px"
    />

    <el-alert
      v-if="!config.enabled"
      type="warning"
      :closable="false"
      show-icon
      title="本部门的周报模板已停用"
      description="仍可查看和记录本周内容；汇总口径不受此处影响。如需恢复请联系 HR 或管理员。"
      style="margin-bottom: 16px"
    />

    <div class="status-bar">
      <div class="status-line">
        <strong>{{ config.departmentName || '本部门' }}</strong>
        <span class="divider">·</span>
        <span>{{ weekKey }}</span>
        <span class="divider">·</span>
        <el-tag v-if="report?.status === 'SUBMITTED'" type="success" size="small">
          已提交{{ report.submittedAt ? `（${formatTime(report.submittedAt)}）` : '' }}
        </el-tag>
        <el-tag v-else-if="report" type="info" size="small">草稿未提交</el-tag>
        <el-tag v-else type="warning" size="small">本周还没填</el-tag>
      </div>
      <el-radio-group v-model="formType">
        <el-radio-button value="text">文字版</el-radio-button>
        <el-radio-button value="sheet">表格版</el-radio-button>
      </el-radio-group>
    </div>

    <!-- 文字版：字段完全由后台模板驱动 -->
    <div v-if="formType === 'text'" class="section-card">
      <div class="section-header">
        <div>
          <h2>文字汇报</h2>
          <p>按部门模板填写；标「必填」的字段不填不能提交，字段类型由后台配置。</p>
        </div>
      </div>
      <div class="text-blocks">
        <label v-for="field in fields" :key="field.key" class="text-block">
          <span>
            {{ field.title }}
            <em v-if="field.required">必填</em>
            <small v-if="field.source === 'general'" class="source-tag">通用</small>
          </span>

          <!-- 指标表格字段：指标来自后台配置，填「本周实际」 -->
          <template v-if="field.type === 'metric_table'">
            <WeeklyReportMetricTable
              :rows="metricRows"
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
            maxlength="8000"
            show-word-limit
            :placeholder="field.placeholder || undefined"
            @update:model-value="(value: string) => setValue(field.key, value)"
          />
        </label>
        <el-empty
          v-if="!fields.length"
          description="后台还没给本部门配置周报字段，请联系 HR 或管理员"
        />
      </div>
    </div>

    <!-- 表格版：指标 + 工作事项 -->
    <div v-else class="section-card">
      <div class="section-header">
        <div>
          <h2>表格汇报</h2>
          <p>指标来自后台配置；只有这里填的「本周实际」参与趋势和环比。</p>
        </div>
      </div>
      <WeeklyReportMetricTable
        :rows="metricRows"
        actual-placeholder="必填项之一"
        mom-placeholder="如 +5% / -3"
      />

      <div class="section-header" style="margin-top: 24px">
        <div>
          <h2>工作事项</h2>
          <p>一行一件事；风险单独写一列，会自动进上级的「需协调」清单。</p>
        </div>
        <el-button @click="addRow">+ 添加一行</el-button>
      </div>
      <WeeklyReportItemTable :rows="itemRows" :extra-columns="config.extraColumns" />
    </div>
  </section>
</template>

<script setup lang="ts">
/**
 * 主管端周报填报页（2026-12-09）。
 *
 * 口径：
 * 1. 表单结构完全由后台**已发布**配置驱动（文字段落 / 指标 / 额外列 / 是否启用），
 *    这里不写死任何部门或段落；草稿没发布时主管端看不到。
 * 2. 提交前做与后端一致的客户端校验（必填段落、至少一段非空），提示说人话；
 * 3. 提交后仍可「更新并重新提交」—— 主管发现写错了不用找 HR 删数据。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { weeklyReportApi } from '@/api/weeklyReport'
import type { WeeklyReportDetail, WeeklyReportItemInput } from '@/api/weeklyReport'
import type { WeeklyReportDeptConfig } from '@/api/weeklyReportSettings'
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

// 汇总页 / 提醒深链 `?weekKey=YYYY-Www` 必须作为首屏周次（与员工端一致）。
const weekKey = ref(normalizeWeekKey(route.query.weekKey))
const config = ref<WeeklyReportDeptConfig>(createEmptyWeeklyReportConfig())
const report = ref<WeeklyReportDetail | null>(null)

/**
 * `{字段 key: 文本 或 选项数组}` —— 字段集合由后台配置决定，
 * 不是固定四段；类型有长文本 / 数字 / 单选 / 多选 / 指标表格。
 */
const text = reactive<Record<string, string | string[]>>({})

/** 主管这次选的形态：文字版 or 表格版（二选一，切换不丢已填内容）。 */
const formType = ref<'text' | 'sheet'>('text')

/** 已提交过的周报按**提交当时的快照**渲染，后台后来改模板不影响历史。 */
const fields = computed(() => resolveWeeklyReportFields(config.value, report.value))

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

/** 清空全部段落文本（段落集合可能随配置变化）。 */
function resetText() {
  for (const key of Object.keys(text)) delete text[key]
}

function applyReport(detail: WeeklyReportDetail | null) {
  report.value = detail
  const state = applyWeeklyReportState(config.value, detail)
  resetText()
  Object.assign(text, state.text)
  formType.value = state.formType
  metricRows.value = state.metricRows
  itemRows.value = state.itemRows
}

async function load() {
  loading.value = true
  try {
    const res = await weeklyReportApi.getMy(weekKey.value || undefined)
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
  if (!weekKey.value) return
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
    const res = await weeklyReportApi.saveMy(buildPayload(submit))
    applyReport(res.item)
    ElMessage.success(submit ? '周报已提交' : '草稿已保存')
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '保存失败')
  } finally {
    flag.value = false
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

.status-hint {
  font-size: 12px;
  color: var(--el-text-color-secondary, #909399);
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
</style>
