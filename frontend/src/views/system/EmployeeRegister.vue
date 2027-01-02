<template>
  <section class="page-panel employee-register-page" v-loading="loading">
    <div class="page-header">
      <div>
        <span class="eyebrow">EMPLOYEE ACCOUNT</span>
        <h1 class="page-title">入职办理</h1>
        <p class="page-subtitle">为新员工办理入职：创建登录账号，并同步写入飞书「员工在职花名册」为试用期。系统自动生成8位数字账号与随机初始口令；员工首次登录后必须修改密码。</p>
      </div>
      <el-button @click="router.push('/system/employees')">查看员工花名册</el-button>
    </div>

    <EmployeeLifecycleFlow active="register" />

    <div class="register-layout">
      <section class="section-card register-form-panel">
        <div class="section-header">
          <div>
            <h2>办理入职</h2>
            <p>填写员工身份、组织归属、入职日期与试用期。也可在下方「待入职信息」中点击「办理入职」自动带出信息。</p>
          </div>
        </div>
        <el-alert
          v-if="pendingTarget"
          type="info"
          :closable="false"
          show-icon
          class="pending-banner"
        >
          <template #title>
            正在为「{{ pendingTarget.fields['姓名'] || pendingTarget.fields['员工姓名'] || pendingTarget.fields['待入职姓名'] || pendingTarget.fields['名字'] || '待入职人员' }}」办理入职（关联待入职记录）
            <el-button link type="primary" @click="clearPending">取消关联</el-button>
          </template>
        </el-alert>
        <el-form ref="formRef" :model="form" :rules="rules" label-position="top" @submit.prevent>
          <div class="form-grid two-columns">
            <el-form-item label="姓名" prop="realName"><el-input v-model="form.realName" maxlength="80" placeholder="请输入员工姓名" /></el-form-item>
            <el-form-item label="手机号" prop="mobile"><el-input v-model="form.mobile" maxlength="11" placeholder="请输入11位手机号" /></el-form-item>
            <el-form-item label="岗位"><el-input v-model="form.positionName" maxlength="80" placeholder="请输入岗位名称（选填）" /></el-form-item>
            <el-form-item label="主部门/小组" prop="deptId">
              <el-tree-select v-model="form.deptId" :data="departmentOptions" check-strictly :render-after-expand="false" placeholder="请选择归属组织" />
            </el-form-item>
            <el-form-item label="直属负责人（选填）" prop="directLeaderId">
              <el-select v-model="form.directLeaderId" clearable filterable placeholder="请选择直属负责人">
                <el-option v-for="leader in options.leaders" :key="leader.id" :label="leader.label" :value="leader.id"><span>{{ leader.label }}</span><small class="option-secondary">{{ leader.secondary }}</small></el-option>
              </el-select>
            </el-form-item>
            <el-form-item class="span-two" label="角色" prop="roleId">
              <el-select v-model="form.roleId" placeholder="请选择角色">
                <el-option v-for="role in options.roles" :key="role.id" :label="role.name" :value="String(role.id)" :disabled="role.status !== 1" />
              </el-select>
            </el-form-item>
            <el-form-item label="入职日期" prop="hireDate">
              <el-date-picker v-model="form.hireDate" type="date" value-format="YYYY-MM-DD" placeholder="选择入职日期" style="width: 100%" />
            </el-form-item>
            <el-form-item label="试用期（月）" prop="probationMonths">
              <el-input-number v-model="form.probationMonths" :min="1" :max="24" :step="1" controls-position="right" style="width: 100%" />
            </el-form-item>
          </div>
          <p v-if="probationEndPreview" class="probation-preview">预计转正日期：<strong>{{ probationEndPreview }}</strong>（入职日期 + 试用期，月末自动对齐）</p>
          <div class="form-actions"><el-button @click="reset">清空</el-button><el-button type="primary" :loading="saving" @click="submit">完成入职</el-button></div>
        </el-form>
      </section>

      <aside class="register-result-panel">
        <template v-if="result">
          <div class="result-success-mark">✓</div>
          <span>{{ result.accountCreated ? '入职办理成功' : '花名册已回写（复用已有账号）' }}</span>
          <h2>{{ result.realName }}</h2>
          <dl>
            <template v-if="result.accountCreated">
              <div><dt>登录账号</dt><dd>{{ result.username }} <el-button text type="primary" @click="copy(result.username)">复制</el-button></dd></div>
              <div><dt>初始口令</dt><dd>{{ result.initialPassword }} <el-button text type="primary" @click="copy(result.initialPassword || '')">复制</el-button></dd></div>
              <div><dt>员工编号</dt><dd>{{ result.employeeNo }}</dd></div>
            </template>
            <div><dt>岗位</dt><dd>{{ result.positionName || '未填写' }}</dd></div>
            <div><dt>归属组织</dt><dd>{{ result.departmentName }}</dd></div>
            <div><dt>直属负责人</dt><dd>{{ result.directLeaderName || '未配置' }}</dd></div>
            <div><dt>入职日期</dt><dd>{{ result.hireDate }}</dd></div>
            <div><dt>试用期</dt><dd>{{ result.probationMonths }} 个月</dd></div>
            <div><dt>预计转正日期</dt><dd>{{ result.probationEndDate }}</dd></div>
            <div><dt>花名册</dt><dd>{{ rosterStatusText }}</dd></div>
          </dl>
          <el-alert v-if="result.roster.status === 'failed'" type="error" :closable="false" show-icon :title="`花名册回写失败：${result.roster.error || '未知错误'}`">
            <el-button type="primary" size="small" :loading="saving" @click="submit">重试回写花名册</el-button>
          </el-alert>
          <el-alert v-if="result.roster.warnings.length" type="warning" :closable="false" show-icon :title="result.roster.warnings.join('；')" />
          <el-alert v-if="result.accountCreated" title="员工首次登录后必须修改初始密码" type="warning" :closable="false" show-icon />
        </template>
        <template v-else>
          <div class="register-empty-mark">8</div>
          <h2>数字账号自动生成</h2>
          <p>入职办理成功后，这里会显示账号、初始密码和员工编号，并自动将员工写入飞书花名册（员工状态=试用期，计算转正日期）。管理员自行将登录信息告知员工。</p>
        </template>
      </aside>
    </div>

    <div class="section-card onboarding-ledger">
      <div class="section-header">
        <div>
          <h2>入职台账</h2>
          <p>同步自飞书人事台账「待入职信息」与「入职资料台账」。在「待入职信息」中点击「办理入职」可自动带出姓名、岗位、部门、入职日期、试用期与手机号。</p>
        </div>
      </div>
      <HrLedgerTableView :tables="onboardingTables" action-table-id="tblMyl24BprzaeL7">
        <template #rowActions="{ row, tableId }">
          <el-button
            v-if="tableId === 'tblMyl24BprzaeL7'"
            link
            type="primary"
            size="small"
            @click.stop="pickPending(row)"
          >
            办理入职
          </el-button>
        </template>
      </HrLedgerTableView>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, type FormInstance, type FormRules } from 'element-plus'
import { useRouter } from 'vue-router'
import HrLedgerTableView from '@/components/HrLedgerTableView.vue'
import EmployeeLifecycleFlow from '@/components/EmployeeLifecycleFlow.vue'
import { getSystemOptions, type SystemOptions } from '@/api/system'
import {
  completeLifecycleOnboarding,
  type HrLedgerRecordItem,
  type LifecycleOnboardingResult,
} from '@/api/hrLedger'

const router = useRouter()
const formRef = ref<FormInstance>()
const loading = ref(false)
const saving = ref(false)
const result = ref<LifecycleOnboardingResult>()
const pendingTarget = ref<HrLedgerRecordItem | null>(null)
const options = reactive<SystemOptions>({ departments: [], leaders: [], roles: [] })

function todayString(): string {
  const now = new Date()
  const mm = String(now.getMonth() + 1).padStart(2, '0')
  const dd = String(now.getDate()).padStart(2, '0')
  return `${now.getFullYear()}-${mm}-${dd}`
}

const form = reactive<{
  realName: string
  mobile: string
  positionName: string
  deptId?: string
  directLeaderId?: string
  roleId?: string
  hireDate: string
  probationMonths: number
}>({ realName: '', mobile: '', positionName: '', hireDate: todayString(), probationMonths: 3 })

const rules: FormRules = {
  realName: [{ required: true, message: '请输入员工姓名', trigger: 'blur' }],
  mobile: [{ required: true, pattern: /^1\d{10}$/, message: '请输入正确的11位手机号', trigger: 'blur' }],
  deptId: [{ required: true, message: '请选择主部门或小组', trigger: 'change' }],
  roleId: [{ required: true, message: '请选择角色', trigger: 'change' }],
  hireDate: [{ required: true, message: '请选择入职日期', trigger: 'change' }],
}
const departmentOptions = computed(() => mapDepartments(options.departments))

function mapDepartments(nodes: SystemOptions['departments']): Array<{ value: string; label: string; disabled: boolean; children: ReturnType<typeof mapDepartments> }> {
  return nodes.map((node) => ({ value: node.id, label: node.name, disabled: node.status !== 1, children: mapDepartments(node.children || []) }))
}

function parseDateInput(value: string): Date | null {
  const match = /^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})/.exec(value.trim())
  if (!match) return null
  return new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
}

// 与后端 employee_lifecycle.add_months 一致：目标月没有该日取月末
function addMonthsClamped(start: Date, months: number): Date {
  const totalMonth = start.getMonth() + months
  const year = start.getFullYear() + Math.floor(totalMonth / 12)
  const month = ((totalMonth % 12) + 12) % 12
  const lastDay = new Date(year, month + 1, 0).getDate()
  return new Date(year, month, Math.min(start.getDate(), lastDay))
}

const probationEndPreview = computed(() => {
  const start = form.hireDate ? parseDateInput(form.hireDate) : null
  if (!start || !form.probationMonths) return ''
  const end = addMonthsClamped(start, form.probationMonths)
  const mm = String(end.getMonth() + 1).padStart(2, '0')
  const dd = String(end.getDate()).padStart(2, '0')
  return `${end.getFullYear()}-${mm}-${dd}`
})

const rosterStatusText = computed(() => {
  const roster = result.value?.roster
  if (!roster) return '-'
  if (roster.status === 'created') return '已新建花名册行（员工状态=试用期）'
  if (roster.status === 'updated') return `已更新花名册：${roster.updatedFields.join('、') || '无变化'}`
  if (roster.status === 'skipped') return '花名册已是最新，无需更新'
  return '回写失败'
})

async function load() {
  loading.value = true
  try {
    Object.assign(options, await getSystemOptions())
    if (!form.roleId) form.roleId = defaultRoleId()
  }
  catch (error) { ElMessage.error(error instanceof Error ? error.message : '基础选项加载失败') }
  finally { loading.value = false }
}

function pickPending(row: HrLedgerRecordItem) {
  const f = row.fields || {}
  pendingTarget.value = row
  const name = f['待入职姓名-自动'] || f['待入职姓名'] || f['姓名'] || f['员工姓名'] || f['名字'] || f['新入职姓名'] || f['候选人'] || ''
  if (name) form.realName = name
  const position = f['待入职岗位-自动'] || f['待入职岗位'] || f['岗位'] || f['职位'] || f['入职岗位'] || f['拟入职岗位'] || ''
  if (position) form.positionName = position
  const mobile = f['手机号'] || f['手机号码'] || f['联系方式'] || f['联系电话'] || f['电话'] || ''
  if (/^1\d{10}$/.test(mobile.trim())) form.mobile = mobile.trim()
  const deptName = f['部门'] || f['所属部门'] || f['入职部门'] || f['拟入职部门'] || f['用人部门'] || ''
  if (deptName) {
    const matched = flatDepartmentList(options.departments).find((item) => item.name === deptName.trim())
    if (matched) form.deptId = matched.id
  }
  const hire = f['待入职时间-自动'] || f['待入职时间'] || f['入职日期'] || f['预计入职日期'] || f['预计到岗日期'] || f['到岗日期'] || f['报到日期'] || f['预计报到日期'] || ''
  const parsed = hire ? parseDateInput(hire) : null
  if (parsed) {
    form.hireDate = `${parsed.getFullYear()}-${String(parsed.getMonth() + 1).padStart(2, '0')}-${String(parsed.getDate()).padStart(2, '0')}`
  }
  const months = Number.parseInt(f['试用期（月）'] || f['试用期(月)'] || f['试用期月数'] || f['试用期'] || '', 10)
  form.probationMonths = Number.isFinite(months) && months > 0 && months <= 24 ? months : 3
  ElMessage.info('已从待入职信息带出资料，请核对后完成入职')
}

function clearPending() {
  pendingTarget.value = null
}

function flatDepartmentList(nodes: SystemOptions['departments']): Array<{ id: string; name: string }> {
  const out: Array<{ id: string; name: string }> = []
  for (const node of nodes) {
    out.push({ id: node.id, name: node.name })
    if (node.children?.length) out.push(...flatDepartmentList(node.children))
  }
  return out
}

async function submit() {
  if (!await formRef.value?.validate()) return
  saving.value = true
  try {
    const data = await completeLifecycleOnboarding({
      pendingRecordId: pendingTarget.value?.recordId,
      realName: form.realName,
      mobile: form.mobile,
      positionName: form.positionName,
      deptId: form.deptId!,
      directLeaderId: form.directLeaderId,
      roleId: form.roleId!,
      hireDate: form.hireDate,
      probationMonths: form.probationMonths,
    })
    result.value = data
    if (data.roster.status === 'failed') {
      ElMessage.warning('账号已创建，但花名册回写失败，请点击「重试回写花名册」')
    } else {
      ElMessage.success(data.accountCreated ? '员工账号已创建，已写入花名册' : '花名册已回写')
      reset(false)
      pendingTarget.value = null
    }
  } catch (error) { ElMessage.error(error instanceof Error ? error.message : '入职办理失败') }
  finally { saving.value = false }
}

function reset(clearResult = true) {
  form.realName = ''; form.mobile = ''; form.positionName = ''; form.deptId = undefined; form.directLeaderId = undefined; form.roleId = defaultRoleId()
  form.hireDate = todayString(); form.probationMonths = 3
  formRef.value?.clearValidate()
  if (clearResult) { result.value = undefined; pendingTarget.value = null }
}

function defaultRoleId() {
  // ⚠️ **匹配规范角色码 `employee`**（不是历史大写自造码 `EMPLOYEE`）——
  // 后端 `/system/options` 的角色候选现在 `id` 与 `code` 都是规范码
  // （见 `backend/app/services/role_vocabulary.py`）。
  const employeeRole = options.roles.find((role) => role.code === 'employee' && role.status === 1)
  // 角色主键是字符串角色码（不是自增数字），不能转数字。
  return employeeRole ? employeeRole.id : undefined
}

async function copy(value: string) {
  if (!value) return
  await navigator.clipboard.writeText(value)
  ElMessage.success('已复制')
}

onMounted(load)

const onboardingTables = [
  { tableId: 'tblMyl24BprzaeL7', label: '待入职信息' },
  { tableId: 'tbl8H3Un0b7Ymybl', label: '入职资料台账' },
]
</script>

<style scoped>
.onboarding-ledger {
  margin-top: 16px;
}
.pending-banner {
  margin-bottom: 12px;
}
.probation-preview {
  margin: 0 0 12px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
</style>
