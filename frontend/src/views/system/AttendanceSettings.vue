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
  </section>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import {
  fetchAttendanceSettings,
  saveAttendanceSettings,
  type AttendanceSettings,
} from '@/api/attendance'
import { listDepartments, type Department } from '@/api/system'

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
