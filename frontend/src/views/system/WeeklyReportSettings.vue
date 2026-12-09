<template>
  <section class="page-panel" v-loading="loading">
    <div class="page-header">
      <div>
        <span class="eyebrow">WEEKLY REPORT TEMPLATE</span>
        <h1 class="page-title">周报模板设置</h1>
        <p class="page-subtitle">
          配置周报长什么样：<strong>通用字段</strong>所有部门继承，<strong>部门字段</strong>只给该部门；
          每个字段可选长文本 / 数字 / 单选 / 多选 / 指标表格。
          <strong>保存只存草稿，点「发布生效」主管端才会换模板。</strong>
        </p>
      </div>
      <div class="header-actions">
        <el-button :loading="saving" :disabled="!activeKey" @click="save">
          保存草稿
        </el-button>
        <el-button type="primary" :loading="publishing" :disabled="!activeKey" @click="publish">
          发布生效
        </el-button>
      </div>
    </div>

    <el-alert
      type="info"
      :closable="false"
      show-icon
      title="草稿 / 发布两态：改完点「发布生效」主管端才看得到。"
      description="字段改名、增删、调顺序都不会改写历史周报 —— 每份周报提交时会快照当时的字段模板，老周报仍按提交时的样子展示。"
      style="margin-bottom: 16px"
    />

    <div class="settings-layout">
      <div class="section-card dept-list">
        <div class="section-header">
          <div>
            <h2>模板</h2>
            <p>通用一份，部门各一份。</p>
          </div>
        </div>
        <el-menu :default-active="activeKey" @select="selectKey">
          <el-menu-item index="general">
            <span class="dept-name">通用字段模板</span>
            <el-tag v-if="generalStatus.hasUnpublishedChanges" size="small" effect="plain" type="warning">
              有改动
            </el-tag>
            <el-tag v-else size="small" effect="plain" type="success">
              v{{ generalStatus.publishedVersion ?? 1 }}
            </el-tag>
          </el-menu-item>
          <el-menu-item
            v-for="dept in departments"
            :key="dept.departmentId"
            :index="dept.departmentId"
          >
            <span class="dept-name">{{ dept.departmentName }}</span>
            <el-tag v-if="!dept.publishedVersion" size="small" effect="plain" type="warning">
              未发布
            </el-tag>
            <el-tag
              v-else-if="dept.hasUnpublishedChanges"
              size="small"
              effect="plain"
              type="warning"
            >
              有改动
            </el-tag>
            <el-tag v-else size="small" effect="plain" type="success">
              v{{ dept.publishedVersion }}
            </el-tag>
          </el-menu-item>
        </el-menu>
      </div>

      <!-- ============ 通用字段模板 ============ -->
      <div v-if="isGeneral" class="section-card config-panel">
        <div class="section-header">
          <div>
            <h2>通用字段模板</h2>
            <p>所有部门默认继承这些字段；部门可改标题 / 提示语 / 必填 / 顺序，但不能删。</p>
          </div>
          <div class="publish-state">
            <el-tag v-if="generalStatus.hasUnpublishedChanges" type="warning" effect="plain">
              有未发布的修改
            </el-tag>
            <el-tag v-else type="success" effect="plain">
              已发布 v{{ generalStatus.publishedVersion ?? 1 }}
            </el-tag>
            <span class="publish-time">{{ generalPublishedAtText }}</span>
          </div>
        </div>

        <weekly-report-field-editor :rows="fieldRows" general />
      </div>

      <!-- ============ 部门模板 ============ -->
      <div v-else-if="currentDeptId" class="section-card config-panel">
        <div class="section-header">
          <div>
            <h2>{{ currentDeptName }}</h2>
            <p>下面这套字段、指标和额外列，就是该部门主管看到并填写的表。</p>
          </div>
          <div class="publish-state">
            <el-tag v-if="!status.publishedVersion" type="warning" effect="plain">
              尚未发布
            </el-tag>
            <template v-else>
              <el-tag type="success" effect="plain">
                已发布 v{{ status.publishedVersion }}
              </el-tag>
              <el-tag
                v-if="status.hasUnpublishedChanges"
                type="warning"
                effect="plain"
                style="margin-left: 6px"
              >
                有未发布的修改
              </el-tag>
              <span class="publish-time">{{ publishedAtText }}</span>
            </template>
          </div>
          <el-switch v-model="form.enabled" active-text="启用周报" inactive-text="暂停" />
        </div>

        <weekly-report-field-editor :rows="fieldRows" :general="false" />

        <h3>表格版汇报指标（在这里改）</h3>
        <p class="field-hint">
          主管选「表格版」时，这些指标就是「本周关键数据」区的行；文字版里的「指标表格」字段也读这一份。
        </p>
        <el-table :data="form.metrics" stripe empty-text="还没有指标，点下面「添加指标」">
          <el-table-column label="指标名" min-width="180">
            <template #default="{ row }">
              <el-input v-model="row.name" maxlength="128" placeholder="例如：满意度" />
            </template>
          </el-table-column>
          <el-table-column label="目标" width="150">
            <template #default="{ row }">
              <el-input v-model="row.target" maxlength="64" placeholder="例如：≥95" />
            </template>
          </el-table-column>
          <el-table-column label="单位" width="110">
            <template #default="{ row }">
              <el-input v-model="row.unit" maxlength="32" placeholder="例如：%" />
            </template>
          </el-table-column>
          <el-table-column label="启用" width="80" align="center">
            <template #default="{ row }">
              <el-switch v-model="row.active" />
            </template>
          </el-table-column>
          <el-table-column label="操作" width="170" fixed="right">
            <template #default="{ $index }">
              <el-button link type="primary" :disabled="$index === 0" @click="move($index, -1)">
                上移
              </el-button>
              <el-button
                link
                type="primary"
                :disabled="$index === form.metrics.length - 1"
                @click="move($index, 1)"
              >
                下移
              </el-button>
              <el-button link type="danger" @click="removeMetric($index)">删除</el-button>
            </template>
          </el-table-column>
        </el-table>
        <el-button style="margin-top: 8px" @click="addMetric">+ 添加指标</el-button>

        <h3>表格版额外列</h3>
        <p class="field-hint">
          表格版会多出这些列。开关就是上面字段表里的「表格列」—— 打开某个部门字段的「表格列」，
          它就会成为表格版的一列（如直播部的「场次、主播」）。
        </p>
        <div class="extra-summary">
          <template v-if="derivedExtraColumns.length">
            <el-tag
              v-for="column in derivedExtraColumns"
              :key="column"
              :closable="legacyExtraColumns.includes(column)"
              type="info"
              effect="plain"
              style="margin: 0 6px 6px 0"
              @close="removeLegacyColumn(column)"
            >
              {{ column }}
            </el-tag>
          </template>
          <span v-else class="publish-time">无（表格版只有公共列）</span>
        </div>

        <el-divider />

        <el-collapse v-model="previewOpen" class="preview">
          <el-collapse-item name="preview">
            <template #title>
              <span class="preview-title">
                效果预览（<strong>只读</strong>，主管端大概长这样；改上面表格时这里同步变）
              </span>
            </template>
            <p class="field-hint">主管端「文字版」按字段顺序渲染：</p>
            <div class="section-preview">
              <div
                v-for="field in previewFields"
                :key="field.key || field.title"
                class="preview-field"
              >
                <label>
                  {{ field.title }}
                  <span v-if="field.required" class="required-mark">*</span>
                  <span v-if="field.source === 'general'" class="source-tag">通用</span>
                  <span class="type-tag">{{ typeLabel(field.type) }}</span>
                </label>
                <el-select
                  v-if="field.type === 'select' || field.type === 'multiselect'"
                  :multiple="field.type === 'multiselect'"
                  disabled
                  placeholder="（下拉选择）"
                  style="width: 100%"
                >
                  <el-option
                    v-for="option in splitOptions(field.optionsText)"
                    :key="option"
                    :label="option"
                    :value="option"
                  />
                </el-select>
                <el-table
                  v-else-if="field.type === 'metric_table'"
                  :data="activeMetrics"
                  size="small"
                  border
                >
                  <el-table-column prop="name" label="指标" min-width="140" />
                  <el-table-column prop="target" label="目标" width="110" />
                  <el-table-column prop="unit" label="单位" width="90" />
                  <el-table-column label="本周实际" min-width="120">
                    <template #default>—（主管填写）</template>
                  </el-table-column>
                </el-table>
                <div v-else class="preview-input">
                  {{ field.placeholder || '（无提示语）' }}
                </div>
              </div>
            </div>
            <p class="field-hint" style="margin-top: 12px">主管端「表格版」的关键数据区：</p>
            <el-table :data="activeMetrics" size="small" border>
              <el-table-column prop="name" label="指标" min-width="140" />
              <el-table-column prop="target" label="目标" width="110" />
              <el-table-column prop="unit" label="单位" width="90" />
              <el-table-column label="本周实际" min-width="120">
                <template #default>—（主管填写）</template>
              </el-table-column>
              <el-table-column label="环比" width="100">
                <template #default>—</template>
              </el-table-column>
            </el-table>
            <p v-if="derivedExtraColumns.length" class="field-hint" style="margin-top: 8px">
              表格版额外列：{{ derivedExtraColumns.join('、') }}
            </p>
          </el-collapse-item>
        </el-collapse>
      </div>

      <el-empty v-else description="请先在左侧选择模板" />
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  weeklyReportSettingsApi,
  type WeeklyReportDeptSummary,
  type WeeklyReportField,
  type WeeklyReportGeneralConfig,
} from '@/api/weeklyReportSettings'
import WeeklyReportFieldEditor from './WeeklyReportFieldEditor.vue'
import {
  applyFields,
  buildFieldPayload,
  splitOptions,
  typeLabel,
  type EditableField,
} from './weeklyReportFields'

interface EditableMetric {
  metricKey?: string
  name: string
  target: string
  unit: string
  active: boolean
}

const loading = ref(false)
const saving = ref(false)
const publishing = ref(false)
/** 预览默认收起 —— 它是只读的，别让人误以为这里是编辑区。 */
const previewOpen = ref<string[]>([])
const departments = ref<WeeklyReportDeptSummary[]>([])
/** 'general' = 通用字段模板，其余是部门 id。 */
const activeKey = ref('general')
const currentDeptId = ref('')
/** 历史遗留的额外列（老配置里手填的），转成字段后可删掉。 */
const legacyExtraColumns = ref<string[]>([])

const generalForm = reactive({ fields: [] as EditableField[] })
const generalStatus = reactive({
  publishedVersion: null as number | null,
  publishedAt: '' as string | null,
  hasUnpublishedChanges: false,
})

const form = reactive({
  enabled: true,
  fields: [] as EditableField[],
  metrics: [] as EditableMetric[],
})

const status = reactive({
  publishedVersion: null as number | null,
  publishedAt: '' as string | null,
  hasUnpublishedChanges: false,
})

const isGeneral = computed(() => activeKey.value === 'general')

const currentDeptName = computed(
  () => departments.value.find((d) => d.departmentId === currentDeptId.value)?.departmentName ?? '',
)

/** 当前在编辑的字段表：通用模板 or 该部门的合并字段表。 */
const fieldRows = computed(() => (isGeneral.value ? generalForm.fields : form.fields))

const activeMetrics = computed(() => form.metrics.filter((m) => m.active && m.name.trim()))

const previewFields = computed(() => fieldRows.value.filter((f) => f.title.trim()))

const derivedExtraColumns = computed(() => {
  const fromFields = form.fields
    .filter((f) => f.source !== 'general' && f.sheetColumn && f.title.trim())
    .map((f) => f.title.trim())
  return [
    ...fromFields,
    ...legacyExtraColumns.value.filter((column) => !fromFields.includes(column)),
  ]
})

function formatTime(value: string | null): string {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

const publishedAtText = computed(() => formatTime(status.publishedAt))
const generalPublishedAtText = computed(() => formatTime(generalStatus.publishedAt))

function applyGeneral(item: WeeklyReportGeneralConfig) {
  applyFields(generalForm.fields, item.fields ?? [])
  generalStatus.publishedVersion = item.publishedVersion
  generalStatus.publishedAt = item.publishedAt
  generalStatus.hasUnpublishedChanges = item.hasUnpublishedChanges
}

function applyConfig(item: {
  enabled: boolean
  extraColumns: string[]
  fields?: WeeklyReportField[]
  textSections?: WeeklyReportField[]
  metrics: Array<{
    metricKey: string
    name: string
    target: string
    unit: string
    active: boolean
  }>
  publishedVersion: number | null
  publishedAt: string | null
  hasUnpublishedChanges: boolean
}) {
  form.enabled = item.enabled
  applyFields(form.fields, item.fields ?? item.textSections ?? [])
  legacyExtraColumns.value = [...(item.extraColumns ?? [])]
  form.metrics = item.metrics.map((m) => ({
    metricKey: m.metricKey,
    name: m.name,
    target: m.target,
    unit: m.unit,
    active: m.active,
  }))
  status.publishedVersion = item.publishedVersion
  status.publishedAt = item.publishedAt
  status.hasUnpublishedChanges = item.hasUnpublishedChanges
}

async function loadDepartments() {
  loading.value = true
  try {
    const res = await weeklyReportSettingsApi.listDepartments()
    departments.value = res.items
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '部门配置加载失败')
  } finally {
    loading.value = false
  }
}

async function loadGeneral() {
  const res = await weeklyReportSettingsApi.getGeneral()
  applyGeneral(res.item)
}

async function selectKey(key: string) {
  activeKey.value = key
  loading.value = true
  try {
    if (key === 'general') {
      currentDeptId.value = ''
      await loadGeneral()
    } else {
      currentDeptId.value = key
      const res = await weeklyReportSettingsApi.getDepartment(key)
      applyConfig(res.item)
    }
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '模板加载失败')
  } finally {
    loading.value = false
  }
}

async function init() {
  loading.value = true
  try {
    const res = await weeklyReportSettingsApi.listDepartments()
    departments.value = res.items
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '部门配置加载失败')
    loading.value = false
    return
  }
  loading.value = false
  await selectKey('general')
}

/* ---------- 指标编辑 ---------- */

function addMetric() {
  form.metrics.push({ name: '', target: '', unit: '', active: true })
}

function removeMetric(index: number) {
  form.metrics.splice(index, 1)
}

function move(index: number, delta: number) {
  const target = index + delta
  if (target < 0 || target >= form.metrics.length) return
  const [row] = form.metrics.splice(index, 1)
  form.metrics.splice(target, 0, row)
}

function removeLegacyColumn(column: string) {
  legacyExtraColumns.value = legacyExtraColumns.value.filter((item) => item !== column)
}

/* ---------- 校验与提交 ---------- */

function validateFields(rows: EditableField[]): boolean {
  if (rows.some((row) => !row.title.trim())) {
    ElMessage.warning('有字段没填名称，请补全或删掉该行')
    return false
  }
  if (!rows.length) {
    ElMessage.warning('至少要保留一个字段')
    return false
  }
  for (const row of rows) {
    if (
      (row.type === 'select' || row.type === 'multiselect') &&
      !splitOptions(row.optionsText).length
    ) {
      ElMessage.warning(`「${row.title}」是单选 / 多选，至少要有 1 个选项`)
      return false
    }
  }
  return true
}

function validateMetrics(): boolean {
  if (form.metrics.some((m) => !m.name.trim())) {
    ElMessage.warning('有指标没填名字，请补全或删掉该行')
    return false
  }
  if (!activeMetrics.value.length) {
    ElMessage.warning('至少配一个启用的指标，否则主管端没有可填的数据项')
    return false
  }
  return true
}

function buildDeptPayload() {
  return {
    extraColumns: derivedExtraColumns.value,
    enabled: form.enabled,
    fields: buildFieldPayload(form.fields),
    metrics: form.metrics
      .filter((m) => m.name.trim())
      .map((m) => ({
        metricKey: m.metricKey,
        name: m.name.trim(),
        target: m.target.trim(),
        unit: m.unit.trim(),
        active: m.active,
      })),
  }
}

async function save() {
  if (!validateFields(fieldRows.value)) return
  if (!isGeneral.value && !validateMetrics()) return
  saving.value = true
  try {
    if (isGeneral.value) {
      const res = await weeklyReportSettingsApi.saveGeneral(
        buildFieldPayload(generalForm.fields),
      )
      applyGeneral(res.item)
      ElMessage.success('通用字段已存草稿 —— 点「发布生效」，各部门才会换模板')
    } else {
      const res = await weeklyReportSettingsApi.saveDepartment(
        currentDeptId.value,
        buildDeptPayload(),
      )
      applyConfig(res.item)
      ElMessage.success('已保存为草稿 —— 点「发布生效」，主管端才会换模板')
      await refreshDepartments()
    }
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '保存失败')
  } finally {
    saving.value = false
  }
}

async function publish() {
  if (!validateFields(fieldRows.value)) return
  if (!isGeneral.value && !validateMetrics()) return
  const targetName = isGeneral.value ? '通用字段模板（所有部门）' : `「${currentDeptName.value}」`
  try {
    await ElMessageBox.confirm(
      `发布后，${targetName} 的主管端会立刻按这套字段 / 指标显示，确定发布？`,
      '发布生效',
      { confirmButtonText: '发布', cancelButtonText: '再改改', type: 'warning' },
    )
  } catch {
    return
  }
  publishing.value = true
  try {
    if (isGeneral.value) {
      // 先落草稿再发布，保证发布内容 = 页面上看到的这套
      await weeklyReportSettingsApi.saveGeneral(buildFieldPayload(generalForm.fields))
      const res = await weeklyReportSettingsApi.publishGeneral()
      applyGeneral(res.item)
      ElMessage.success(`通用模板已发布 v${res.item.publishedVersion ?? 1}，各部门已生效`)
    } else {
      const saved = await weeklyReportSettingsApi.saveDepartment(
        currentDeptId.value,
        buildDeptPayload(),
      )
      applyConfig(saved.item)
      const res = await weeklyReportSettingsApi.publishDepartment(currentDeptId.value)
      applyConfig(res.item)
      ElMessage.success(`已发布 v${res.item.publishedVersion}，主管端已生效`)
      await refreshDepartments()
    }
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '发布失败')
  } finally {
    publishing.value = false
  }
}

/** 刷新左侧列表状态，但不要重置右侧正在编辑的内容。 */
async function refreshDepartments() {
  try {
    const res = await weeklyReportSettingsApi.listDepartments()
    departments.value = res.items
  } catch {
    // 列表刷新失败不影响保存结果
  }
}

onMounted(init)

</script>

<style scoped>
.settings-layout {
  display: grid;
  grid-template-columns: 280px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

.header-actions {
  display: flex;
  gap: 8px;
}

.dept-name {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.config-panel h3 {
  margin: 20px 0 8px;
  font-size: 15px;
}

.publish-state {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.publish-time {
  margin-left: 4px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.field-hint {
  margin: 0 0 8px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
  line-height: 1.6;
}

.extra-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  min-height: 32px;
}

.section-preview {
  display: grid;
  gap: 10px;
  max-width: 620px;
}

.preview-field label {
  display: block;
  font-size: 13px;
  font-weight: 600;
  margin-bottom: 4px;
}

.required-mark {
  color: var(--el-color-danger);
}

.source-tag,
.type-tag {
  margin-left: 6px;
  font-weight: 400;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.type-tag {
  padding: 0 6px;
  border: 1px solid var(--el-border-color);
  border-radius: 8px;
}

.preview-input {
  border: 1px solid var(--el-border-color);
  border-radius: 4px;
  padding: 8px 10px;
  min-height: 40px;
  color: var(--el-text-color-placeholder);
  font-size: 13px;
  background: var(--el-fill-color-blank);
}

.preview {
  margin-top: 8px;
}

.preview-title {
  color: var(--el-text-color-secondary);
}

@media (max-width: 960px) {
  .settings-layout {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
