<template>
  <section class="page-panel attendance-settings-page" v-loading="loading">
    <div class="page-header">
      <div>
        <span class="eyebrow">ATTENDANCE SETTINGS</span>
        <h1 class="page-title">考勤设置</h1>
        <p class="page-subtitle">
          人事部管理员在这里直接配置考勤记录模板口径；保存后月度卡片、Excel 导出和考勤统计立即生效，无需改代码或重启。
        </p>
      </div>
      <div class="toolbar">
        <el-button :icon="Refresh" :loading="loading" @click="load">重新读取</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存设置</el-button>
      </div>
    </div>

    <el-alert
      v-if="errorMessage"
      type="error"
      show-icon
      :closable="false"
      :title="errorMessage"
      class="mt16"
    />

    <div class="section-card mt16">
      <div class="section-header">
        <div>
          <h2>现月休（本月应休天数）</h2>
          <p>决定月度考勤记录里「现月休」列，以及「应出勤 = 本月天数 − 现月休 − 节假日」。</p>
        </div>
      </div>
      <el-form label-position="top" class="dialog-form-gap">
        <el-form-item label="计算方式">
          <el-radio-group v-model="form.restMode">
            <el-radio value="weekly">按周休日（单休，按星期来）</el-radio>
            <el-radio value="schedule">按排班表休息日天数</el-radio>
            <el-radio value="fixed">固定应休天数</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="form.restMode === 'weekly'" label="周休日">
          <el-select v-model="form.restWeekday" style="width: 220px">
            <el-option v-for="item in weekdayOptions" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
          <div class="field-hint">
            当月有几个{{ weekdayLabel(form.restWeekday) }}就休几天，例如 12 月有 4 个周日则现月休 = 4 天（再扣掉落在该星期几的节假日）。
          </div>
        </el-form-item>
        <el-form-item v-if="form.restMode === 'fixed'" label="每月固定应休天数">
          <el-input-number v-model="form.fixedRestDays" :min="0" :max="31" :step="1" />
          <div class="field-hint">整月统计时现月休固定为这个天数，不再看排班或星期。</div>
        </el-form-item>
        <el-form-item v-if="form.restMode === 'schedule'" label="按排班表">
          <div class="field-hint">现月休 = 排班表里休息日（非工作日）的天数；排班临时调休会直接改变应休天数。</div>
        </el-form-item>
      </el-form>
    </div>

    <div class="section-card mt16">
      <div class="section-header">
        <div>
          <h2>默认每日工时</h2>
          <p>飞书打卡记录里取不到班次时段时，用这个时长计算应出勤时长、班内工作时长和缺勤时长。</p>
        </div>
      </div>
      <el-form label-position="top" class="dialog-form-gap">
        <el-form-item label="每天折算工时（小时）">
          <el-input-number v-model="form.defaultDailyHours" :min="0.5" :max="24" :step="0.5" :precision="1" />
        </el-form-item>
      </el-form>
    </div>

    <div class="section-card mt16">
      <div class="section-header">
        <div>
          <h2>免排班部门</h2>
          <p>这些部门（含下级部门）按「不设置班次、随时打卡」处理，不按固定班次判定迟到/缺卡。</p>
        </div>
      </div>
      <el-alert
        v-if="saved?.noShiftFromEnv"
        type="info"
        show-icon
        :closable="false"
        title="当前沿用系统环境变量里的免排班部门名单；在这里保存后以工作台配置为准。"
        class="mb12"
      />
      <el-form label-position="top" class="dialog-form-gap">
        <el-form-item label="选择部门">
          <el-select
            v-model="form.noShiftDepartmentIds"
            multiple
            filterable
            collapse-tags
            collapse-tags-tooltip
            placeholder="不选择表示没有免排班部门"
            style="width: 100%"
          >
            <el-option v-for="dept in departments" :key="dept.id" :label="dept.name" :value="dept.id" />
          </el-select>
        </el-form-item>
      </el-form>
    </div>

    <div class="section-card mt16">
      <div class="section-header">
        <div>
          <h2>部门 / 个人休息制度（大小周等）</h2>
          <p>某个部门、岗位或某位员工的休息制度和全局不一样时，在这里单独设置（支持单休、大小周、固定休 1~4 天、无休等）。优先级：员工 &gt; 岗位 &gt; 所在部门（含上级部门）&gt; 上面的全局设置。</p>
        </div>
        <el-button type="primary" plain @click="openRuleDialog()">新增规则</el-button>
      </div>
      <el-table :data="saved?.restRules || []" empty-text="暂无单独规则，全部按全局设置计算">
        <el-table-column label="适用范围" width="100">
          <template #default="{ row }">{{ scopeTypeLabel(row.scopeType) }}</template>
        </el-table-column>
        <el-table-column prop="scopeName" label="对象" min-width="140" />
        <el-table-column label="休息制度" min-width="320">
          <template #default="{ row }">{{ ruleSummary(row) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="150">
          <template #default="{ row }">
            <el-button link type="primary" @click="openRuleDialog(row)">编辑</el-button>
            <el-button link type="danger" @click="removeRule(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <div class="section-card mt16">
      <div class="section-header">
        <div>
          <h2>其他说明</h2>
        </div>
      </div>
      <p class="field-hint">
        节假日 / 调休工作日请到「工作日规则」维护；考勤周期提醒的推送开关、时间仍由部署配置控制，如需一起挪到工作台可另行开放。
        <el-button link type="primary" @click="router.push('/system/workday-rules')">前往工作日规则</el-button>
      </p>
      <p v-if="saved?.updatedAt" class="field-hint">
        上次保存：{{ saved.updatedAt }}（操作人 {{ saved.updatedBy || '—' }}）
      </p>
    </div>

    <el-dialog v-model="ruleDialogVisible" :title="ruleForm.id ? '编辑休息制度' : '新增休息制度'" width="560px">
      <el-form label-position="top" class="dialog-form-gap">
        <div class="form-grid two-columns">
          <el-form-item label="适用范围">
            <el-radio-group v-model="ruleForm.scopeType" @change="ruleForm.scopeId = ''">
              <el-radio value="department">部门</el-radio>
              <el-radio value="position">岗位</el-radio>
              <el-radio value="employee">员工</el-radio>
            </el-radio-group>
          </el-form-item>
          <el-form-item v-if="ruleForm.scopeType === 'department'" label="选择部门">
            <el-select v-model="ruleForm.scopeId" filterable placeholder="选择部门" style="width: 100%">
              <el-option v-for="dept in departments" :key="dept.id" :label="dept.name" :value="dept.id" />
            </el-select>
          </el-form-item>
          <el-form-item v-else-if="ruleForm.scopeType === 'position'" label="选择岗位">
            <el-select v-model="ruleForm.scopeId" filterable placeholder="选择岗位（员工档案里的岗位）" style="width: 100%">
              <el-option v-for="pos in positionOptions" :key="pos.name" :label="`${pos.name}（${pos.count} 人）`" :value="pos.name" />
            </el-select>
          </el-form-item>
          <el-form-item v-else label="选择员工">
            <el-select v-model="ruleForm.scopeId" filterable placeholder="选择员工" style="width: 100%">
              <el-option v-for="emp in employees" :key="emp.userId" :label="emp.position ? `${emp.realName}（${emp.position}）` : emp.realName" :value="String(emp.userId)" />
            </el-select>
          </el-form-item>
          <el-form-item label="休息制度">
            <el-select v-model="ruleForm.restMode" style="width: 100%">
              <el-option label="按周休日（单休）" value="weekly" />
              <el-option label="大小周（交替）" value="alternating" />
              <el-option label="按排班表休息日" value="schedule" />
              <el-option label="每月固定应休天数" value="fixed" />
            </el-select>
          </el-form-item>
          <el-form-item v-if="ruleForm.restMode === 'weekly'" label="周休日">
            <el-select v-model="ruleForm.restWeekday" style="width: 100%">
              <el-option v-for="item in weekdayOptions" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
          </el-form-item>
          <el-form-item v-if="ruleForm.restMode === 'fixed'" label="每月固定应休天数">
            <div class="fixed-rest-presets">
              <el-radio-group v-model="ruleForm.fixedRestDays" size="small">
                <el-radio-button :value="0">无休（0 天）</el-radio-button>
                <el-radio-button :value="1">1 天</el-radio-button>
                <el-radio-button :value="2">2 天</el-radio-button>
                <el-radio-button :value="4">4 天</el-radio-button>
              </el-radio-group>
              <el-input-number v-model="ruleForm.fixedRestDays" :min="0" :max="31" :step="1" />
            </div>
          </el-form-item>
          <template v-if="ruleForm.restMode === 'alternating'">
            <el-form-item label="基准日期">
              <el-date-picker v-model="ruleForm.anchorDate" type="date" value-format="YYYY-MM-DD" placeholder="选择某一天" style="width: 100%" />
            </el-form-item>
            <el-form-item label="基准日期所在周是">
              <el-radio-group v-model="ruleForm.anchorBig">
                <el-radio :value="true">大周</el-radio>
                <el-radio :value="false">小周</el-radio>
              </el-radio-group>
            </el-form-item>
            <el-form-item label="大周休息日">
              <el-select v-model="ruleForm.bigRestWeekdays" multiple style="width: 100%">
                <el-option v-for="item in weekdayOptions" :key="item.value" :label="item.label" :value="item.value" />
              </el-select>
            </el-form-item>
            <el-form-item label="小周休息日">
              <el-select v-model="ruleForm.smallRestWeekdays" multiple style="width: 100%">
                <el-option v-for="item in weekdayOptions" :key="item.value" :label="item.label" :value="item.value" />
              </el-select>
            </el-form-item>
          </template>
        </div>
        <div v-if="ruleForm.restMode === 'alternating'" class="field-hint">
          大周、小周按基准日期所在周起一周一换；例如大周休周六+周日、小周休周日，基准日期填某个大周的周一并选「大周」。
        </div>
        <div v-if="ruleForm.restMode === 'schedule'" class="field-hint">现月休 = 飞书排班表里休息日（非工作日）的天数。</div>
      </el-form>
      <template #footer>
        <el-button @click="ruleDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="ruleSaving" @click="saveRule">保存</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import {
  deleteAttendanceRestRule,
  fetchAttendanceSettings,
  saveAttendanceRestRule,
  saveAttendanceSettings,
  type AttendanceRestRule,
  type AttendanceSettings,
} from '@/api/attendance'
import { listDepartments, listEmployees, type Department } from '@/api/system'

const router = useRouter()
const loading = ref(false)
const saving = ref(false)
const errorMessage = ref('')
const saved = ref<AttendanceSettings | null>(null)
const departments = ref<Department[]>([])
const form = reactive<{
  restMode: AttendanceSettings['restMode']
  restWeekday: number
  fixedRestDays: number
  defaultDailyHours: number
  noShiftDepartmentIds: string[]
}>({
  restMode: 'weekly',
  restWeekday: 6,
  fixedRestDays: 0,
  defaultDailyHours: 9.0,
  noShiftDepartmentIds: [],
})

const employees = ref<Array<{ userId: string; realName: string; position?: string }>>([])
const ruleDialogVisible = ref(false)
const ruleSaving = ref(false)
const ruleForm = reactive<{
  id?: number
  scopeType: 'department' | 'position' | 'employee'
  scopeId: string
  restMode: AttendanceRestRule['restMode']
  restWeekday: number
  bigRestWeekdays: number[]
  smallRestWeekdays: number[]
  fixedRestDays: number
  anchorDate: string
  anchorBig: boolean
}>({
  scopeType: 'department',
  scopeId: '',
  restMode: 'weekly',
  restWeekday: 6,
  bigRestWeekdays: [5, 6],
  smallRestWeekdays: [6],
  fixedRestDays: 0,
  anchorDate: '',
  anchorBig: true,
})

const weekdayOptions = [
  { value: 0, label: '周一' },
  { value: 1, label: '周二' },
  { value: 2, label: '周三' },
  { value: 3, label: '周四' },
  { value: 4, label: '周五' },
  { value: 5, label: '周六' },
  { value: 6, label: '周日' },
]
function weekdayLabel(value: number) {
  return weekdayOptions.find((item) => item.value === value)?.label || String(value)
}

const positionOptions = computed(() => {
  const counts = new Map<string, number>()
  for (const emp of employees.value) {
    const pos = String(emp.position || '').trim()
    if (!pos) continue
    counts.set(pos, (counts.get(pos) || 0) + 1)
  }
  return Array.from(counts.entries())
    .map(([name, count]) => ({ name, count }))
    .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name, 'zh-CN'))
})

function scopeTypeLabel(scopeType: string) {
  if (scopeType === 'department') return '部门'
  if (scopeType === 'position') return '岗位'
  return '员工'
}

function ruleSummary(rule: AttendanceRestRule) {
  if (rule.restMode === 'weekly') return `单休，每周休${weekdayLabel(rule.restWeekday)}`
  if (rule.restMode === 'alternating') {
    const big = rule.bigRestWeekdays.map(weekdayLabel).join('、')
    const small = rule.smallRestWeekdays.map(weekdayLabel).join('、')
    return `大小周：大周休${big}，小周休${small}（基准 ${rule.anchorDate || '—'} 所在周为${rule.anchorBig ? '大周' : '小周'}）`
  }
  if (rule.restMode === 'schedule') return '按排班表休息日天数'
  if (rule.fixedRestDays === 0) return '无休（每月固定应休 0 天）'
  return `每月固定应休 ${rule.fixedRestDays} 天`
}

function openRuleDialog(rule?: AttendanceRestRule) {
  if (rule) {
    Object.assign(ruleForm, {
      id: rule.id,
      scopeType: rule.scopeType,
      scopeId: rule.scopeId,
      restMode: rule.restMode,
      restWeekday: rule.restWeekday,
      bigRestWeekdays: [...rule.bigRestWeekdays],
      smallRestWeekdays: [...rule.smallRestWeekdays],
      fixedRestDays: rule.fixedRestDays,
      anchorDate: rule.anchorDate || '',
      anchorBig: rule.anchorBig,
    })
  } else {
    Object.assign(ruleForm, {
      id: undefined,
      scopeType: 'department',
      scopeId: '',
      restMode: 'weekly',
      restWeekday: 6,
      bigRestWeekdays: [5, 6],
      smallRestWeekdays: [6],
      fixedRestDays: 0,
      anchorDate: '',
      anchorBig: true,
    })
  }
  ruleDialogVisible.value = true
  if (!employees.value.length) {
    listEmployees(0, 500)
      .then((res) => { employees.value = (res?.list ?? []) as Array<{ userId: string; realName: string; position?: string }> })
      .catch(() => { employees.value = [] })
  }
}

async function saveRule() {
  if (!ruleForm.scopeId) { ElMessage.warning('请选择部门、岗位或员工'); return }
  if (ruleForm.restMode === 'alternating' && !ruleForm.anchorDate) {
    ElMessage.warning('大小周需要填写基准日期'); return
  }
  ruleSaving.value = true
  try {
    const data = await saveAttendanceRestRule({
      scopeType: ruleForm.scopeType,
      scopeId: ruleForm.scopeId,
      restMode: ruleForm.restMode,
      restWeekday: ruleForm.restWeekday,
      bigRestWeekdays: ruleForm.bigRestWeekdays,
      smallRestWeekdays: ruleForm.smallRestWeekdays,
      fixedRestDays: ruleForm.fixedRestDays,
      anchorDate: ruleForm.anchorDate,
      anchorBig: ruleForm.anchorBig,
    })
    applySettings(data)
    ruleDialogVisible.value = false
    ElMessage.success('休息制度已保存，立即生效')
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '保存失败')
  } finally {
    ruleSaving.value = false
  }
}

async function removeRule(rule: AttendanceRestRule) {
  try {
    await ElMessageBox.confirm(`确认删除「${rule.scopeName}」的休息制度吗？删除后按上级规则计算。`, '删除确认', { type: 'warning' })
  } catch (error) {
    if (error === 'cancel' || error === 'close') return
  }
  try {
    const data = await deleteAttendanceRestRule(rule.id)
    applySettings(data)
    ElMessage.success('已删除')
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '删除失败')
  }
}

function applySettings(data: AttendanceSettings) {
  saved.value = data
  form.restMode = data.restMode
  form.restWeekday = data.restWeekday
  form.fixedRestDays = data.fixedRestDays
  form.defaultDailyHours = data.defaultDailyHours
  form.noShiftDepartmentIds = [...(data.noShiftDepartmentIds || [])]
}

async function load() {
  loading.value = true
  errorMessage.value = ''
  try {
    const [settings, depts] = await Promise.all([
      fetchAttendanceSettings(),
      listDepartments().catch(() => [] as Department[]),
    ])
    departments.value = depts || []
    applySettings(settings)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '考勤设置加载失败'
  } finally {
    loading.value = false
  }
}

async function save() {
  saving.value = true
  try {
    const data = await saveAttendanceSettings({
      restMode: form.restMode,
      restWeekday: form.restWeekday,
      fixedRestDays: form.fixedRestDays,
      defaultDailyHours: form.defaultDailyHours,
      noShiftDepartmentIds: form.noShiftDepartmentIds,
    })
    applySettings(data)
    ElMessage.success('考勤设置已保存，立即生效')
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '保存失败')
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.field-hint {
  margin-top: 6px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
  line-height: 1.6;
}
.mb12 {
  margin-bottom: 12px;
}
</style>

<style scoped>
.fixed-rest-presets {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
</style>
