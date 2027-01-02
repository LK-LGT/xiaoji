<template>
  <section class="page-panel" v-loading="loading">
    <div class="page-header">
      <div>
        <span class="eyebrow">{{ eyebrow }}</span>
        <h1 class="page-title">{{ pageTitle }}</h1>
        <p class="page-subtitle">{{ pageSubtitle }}</p>
      </div>
      <div class="toolbar">
        <el-button @click="loadAll">刷新</el-button>
        <el-button v-if="options.canSubmit && showCreate" type="primary" @click="openCreate">新建增员需求</el-button>
      </div>
    </div>

    <EmployeeLifecycleFlow active="headcount" />

    <div class="filter-bar">
      <el-input v-model="filters.keyword" clearable placeholder="单号、岗位或增员原因" @keyup.enter="search" />
      <el-select v-model="filters.department_id" clearable filterable placeholder="申请部门">
        <el-option v-for="dept in options.departments" :key="dept.id" :label="dept.name" :value="dept.id" />
      </el-select>
      <el-select v-if="!lockStatus" v-model="filters.status" clearable placeholder="审批状态">
        <el-option v-for="item in statusOptions" :key="item.value" :label="item.label" :value="item.value" />
      </el-select>
      <el-tag v-else type="warning" effect="plain">仅看待审批</el-tag>
      <el-button type="primary" @click="search">查询</el-button>
      <el-button @click="resetFilters">重置</el-button>
    </div>

    <div class="table-card">
      <el-table :data="page.records" empty-text="暂无增员需求">
        <el-table-column prop="requestNo" label="需求单号" width="170" />
        <el-table-column prop="departmentName" label="申请部门" min-width="140" />
        <el-table-column prop="position" label="增员岗位" min-width="140" />
        <el-table-column prop="headcount" label="增员人数" width="100" />
        <el-table-column label="紧急程度" width="100">
          <template #default="{ row }">
            <el-tag :type="row.priority === 'urgent' ? 'danger' : 'info'" effect="plain">{{ priorityLabel(row.priority) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="期望到岗" width="120">
          <template #default="{ row }"><span :class="row.expectedOn ? '' : 'muted-text'">{{ row.expectedOn || '未填写' }}</span></template>
        </el-table-column>
        <el-table-column prop="applicantName" label="申请人" width="110" />
        <el-table-column label="审批状态" width="110">
          <template #default="{ row }">
            <el-tag :type="statusTagType(row.status)">{{ statusLabel(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="提交时间" width="170">
          <template #default="{ row }">{{ formatTime(row.createdAt) }}</template>
        </el-table-column>
        <el-table-column label="操作" fixed="right" width="220">
          <template #default="{ row }">
            <el-button link type="primary" @click="openDetail(row.id)">查看</el-button>
            <el-button v-if="row.canApprove" link type="success" @click="openDecision(row, 'approve')">通过</el-button>
            <el-button v-if="row.canApprove" link type="danger" @click="openDecision(row, 'reject')">驳回</el-button>
            <el-button v-if="row.canCancel" link @click="handleCancel(row)">撤销</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>
    <div class="pagination-row">
      <span>共 {{ page.total }} 条{{ lockStatus ? '待审批事项' : '增员需求' }}</span>
      <el-pagination v-model:current-page="filters.pageNo" :page-size="filters.pageSize" layout="prev, pager, next" :total="page.total" @current-change="loadRequests" />
    </div>

    <el-dialog v-model="createVisible" title="新建增员需求" width="600px" destroy-on-close>
      <el-form ref="createFormRef" :model="createForm" :rules="createRules" label-position="top">
        <div class="form-grid two-columns">
          <el-form-item label="申请部门" prop="departmentId">
            <el-select v-model="createForm.departmentId" filterable placeholder="请选择申请部门">
              <el-option v-for="dept in options.departments" :key="dept.id" :label="dept.name" :value="dept.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="增员岗位" prop="position">
            <el-input v-model="createForm.position" maxlength="128" placeholder="例如：视频剪辑" />
          </el-form-item>
          <el-form-item label="增员人数" prop="headcount">
            <el-input-number v-model="createForm.headcount" :min="1" :max="999" />
          </el-form-item>
          <el-form-item label="期望到岗日期">
            <el-date-picker v-model="createForm.expectedOn" type="date" value-format="YYYY-MM-DD" placeholder="选填" />
          </el-form-item>
          <el-form-item label="紧急程度">
            <el-radio-group v-model="createForm.priority">
              <el-radio-button value="normal">普通</el-radio-button>
              <el-radio-button value="urgent">紧急</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item class="span-two" label="增员原因" prop="reason">
            <el-input v-model="createForm.reason" type="textarea" :rows="3" maxlength="500" show-word-limit placeholder="说明业务量、编制缺口等原因" />
          </el-form-item>
          <el-form-item class="span-two" label="任职要求">
            <el-input v-model="createForm.requirements" type="textarea" :rows="3" maxlength="2000" show-word-limit placeholder="选填：经验、技能、到岗要求等" />
          </el-form-item>
        </div>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitCreate">提交申请</el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="detailVisible" title="增员需求详情" size="560px">
      <template v-if="detail">
        <el-descriptions :column="2" border>
          <el-descriptions-item label="需求单号">{{ detail.requestNo }}</el-descriptions-item>
          <el-descriptions-item label="审批状态">
            <el-tag :type="statusTagType(detail.status)">{{ statusLabel(detail.status) }}</el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="申请部门">{{ detail.departmentName }}</el-descriptions-item>
          <el-descriptions-item label="增员岗位">{{ detail.position }}</el-descriptions-item>
          <el-descriptions-item label="增员人数">{{ detail.headcount }} 人</el-descriptions-item>
          <el-descriptions-item label="紧急程度">{{ priorityLabel(detail.priority) }}</el-descriptions-item>
          <el-descriptions-item label="期望到岗">{{ detail.expectedOn || '未填写' }}</el-descriptions-item>
          <el-descriptions-item label="申请人">{{ detail.applicantName }}</el-descriptions-item>
          <el-descriptions-item label="提交时间" :span="2">{{ formatTime(detail.createdAt) }}</el-descriptions-item>
          <el-descriptions-item label="增员原因" :span="2">{{ detail.reason }}</el-descriptions-item>
          <el-descriptions-item label="任职要求" :span="2">{{ detail.requirements || '未填写' }}</el-descriptions-item>
          <el-descriptions-item v-if="detail.decidedByName" label="审批人">{{ detail.decidedByName }}</el-descriptions-item>
          <el-descriptions-item v-if="detail.decidedAt" label="审批时间">{{ formatTime(detail.decidedAt) }}</el-descriptions-item>
        </el-descriptions>

        <h3 class="section-title">审批流程</h3>
        <el-timeline>
          <el-timeline-item v-for="item in detail.approvals || []" :key="item.id" :timestamp="formatTime(item.createdAt)" placement="top">
            <strong>{{ item.actionLabel }}</strong>
            <span class="muted-text"> · {{ item.operatorName }}</span>
            <p v-if="item.comment" class="timeline-comment">{{ item.comment }}</p>
          </el-timeline-item>
        </el-timeline>

        <div class="drawer-actions">
          <el-button v-if="detail.canApprove" type="success" @click="openDecision(detail, 'approve')">审批通过</el-button>
          <el-button v-if="detail.canApprove" type="danger" @click="openDecision(detail, 'reject')">驳回</el-button>
          <el-button v-if="detail.canCancel" @click="handleCancel(detail)">撤销申请</el-button>
        </div>
      </template>
    </el-drawer>

    <el-dialog v-model="decisionVisible" :title="decisionAction === 'approve' ? '审批通过' : '驳回增员需求'" width="480px" destroy-on-close>
      <p v-if="decisionTarget" class="decision-summary">
        {{ decisionTarget.requestNo }} · {{ decisionTarget.departmentName }} · {{ decisionTarget.position }} {{ decisionTarget.headcount }} 人
      </p>
      <el-form label-position="top">
        <el-form-item :label="decisionAction === 'approve' ? '审批意见（选填）' : '驳回原因（必填）'" :required="decisionAction === 'reject'">
          <el-input v-model="decisionComment" type="textarea" :rows="4" maxlength="1000" show-word-limit :placeholder="decisionAction === 'approve' ? '可填写面试安排等说明' : '请说明驳回原因'" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="decisionVisible = false">取消</el-button>
        <el-button :type="decisionAction === 'approve' ? 'success' : 'danger'" :loading="saving" @click="submitDecision">确定</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox, type FormInstance, type FormRules } from 'element-plus'
import EmployeeLifecycleFlow from '@/components/EmployeeLifecycleFlow.vue'
import {
  approveHeadcountRequest,
  cancelHeadcountRequest,
  createHeadcountRequest,
  getHeadcountRequest,
  getHeadcountRequestOptions,
  listHeadcountRequests,
  rejectHeadcountRequest,
  type HeadcountRequestItem,
  type HeadcountRequestOptions,
  type PageResult,
} from '@/api/headcount'

const props = withDefaults(defineProps<{
  eyebrow?: string
  pageTitle?: string
  pageSubtitle?: string
  initialStatus?: string
  lockStatus?: boolean
  showCreate?: boolean
}>(), {
  eyebrow: 'HEADCOUNT REQUEST',
  pageTitle: '增员需求',
  pageSubtitle: '人事部 / 系统管理员维护增员申请，记录审批流程与处理状态。',
  initialStatus: '',
  lockStatus: false,
  showCreate: true,
})

const statusOptions = [
  { value: 'pending', label: '待审批' },
  { value: 'approved', label: '已通过' },
  { value: 'rejected', label: '已驳回' },
  { value: 'cancelled', label: '已撤销' },
]

const loading = ref(false)
const saving = ref(false)
const options = reactive<HeadcountRequestOptions>({ departments: [], canSubmit: false, canApprove: false })
const page = reactive<PageResult<HeadcountRequestItem>>({ records: [], total: 0, pageNo: 1, pageSize: 20 })
const filters = reactive<{ keyword: string; department_id?: string; status?: string; pageNo: number; pageSize: number }>({
  keyword: '',
  status: props.initialStatus || undefined,
  pageNo: 1,
  pageSize: 20,
})

const createVisible = ref(false)
const createFormRef = ref<FormInstance>()
const createForm = reactive<{ departmentId: string; position: string; headcount: number; reason: string; requirements: string; expectedOn: string | null; priority: 'normal' | 'urgent' }>({
  departmentId: '',
  position: '',
  headcount: 1,
  reason: '',
  requirements: '',
  expectedOn: null,
  priority: 'normal',
})
const createRules: FormRules = {
  departmentId: [{ required: true, message: '请选择申请部门', trigger: 'change' }],
  position: [{ required: true, message: '请填写增员岗位', trigger: 'blur' }],
  headcount: [{ required: true, message: '请填写增员人数', trigger: 'change' }],
  reason: [{ required: true, message: '请填写增员原因', trigger: 'blur' }],
}

const detailVisible = ref(false)
const detail = ref<HeadcountRequestItem | null>(null)
const decisionVisible = ref(false)
const decisionAction = ref<'approve' | 'reject'>('approve')
const decisionTarget = ref<HeadcountRequestItem | null>(null)
const decisionComment = ref('')

function statusLabel(status: string) {
  return statusOptions.find((item) => item.value === status)?.label || status
}
function statusTagType(status: string) {
  if (status === 'approved') return 'success'
  if (status === 'rejected') return 'danger'
  if (status === 'pending') return 'warning'
  return 'info'
}
function priorityLabel(priority: string) {
  return priority === 'urgent' ? '紧急' : '普通'
}
function formatTime(value?: string | null) {
  if (!value) return ''
  return value.replace('T', ' ').slice(0, 16)
}

async function loadOptions() {
  Object.assign(options, await getHeadcountRequestOptions())
}
async function loadRequests() {
  loading.value = true
  try {
    Object.assign(page, await listHeadcountRequests({ ...filters }))
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '增员需求列表加载失败')
  } finally {
    loading.value = false
  }
}
async function loadAll() {
  try {
    await Promise.all([loadOptions(), loadRequests()])
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '页面加载失败')
  }
}
function search() {
  filters.pageNo = 1
  void loadRequests()
}
function resetFilters() {
  filters.keyword = ''
  filters.department_id = undefined
  filters.status = props.lockStatus ? (props.initialStatus || undefined) : undefined
  filters.pageNo = 1
  void loadRequests()
}

function openCreate() {
  Object.assign(createForm, {
    departmentId: options.departments.length === 1 ? options.departments[0].id : '',
    position: '',
    headcount: 1,
    reason: '',
    requirements: '',
    expectedOn: null,
    priority: 'normal',
  })
  createVisible.value = true
}
async function submitCreate() {
  if (!await createFormRef.value?.validate()) return
  saving.value = true
  try {
    await createHeadcountRequest({
      departmentId: createForm.departmentId,
      position: createForm.position.trim(),
      headcount: createForm.headcount,
      reason: createForm.reason.trim(),
      requirements: createForm.requirements.trim() || undefined,
      expectedOn: createForm.expectedOn || null,
      priority: createForm.priority,
    })
    ElMessage.success('增员需求已提交，等待审批')
    createVisible.value = false
    await loadRequests()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '提交失败')
  } finally {
    saving.value = false
  }
}

async function openDetail(id: string) {
  try {
    detail.value = await getHeadcountRequest(id)
    detailVisible.value = true
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '详情加载失败')
  }
}
async function refreshDetailAndList(id: string) {
  await loadRequests()
  if (detailVisible.value && detail.value?.id === id) {
    detail.value = await getHeadcountRequest(id)
  }
}
function openDecision(row: HeadcountRequestItem, action: 'approve' | 'reject') {
  decisionTarget.value = row
  decisionAction.value = action
  decisionComment.value = ''
  decisionVisible.value = true
}
async function submitDecision() {
  const target = decisionTarget.value
  if (!target) return
  if (decisionAction.value === 'reject' && !decisionComment.value.trim()) {
    ElMessage.warning('请填写驳回原因')
    return
  }
  saving.value = true
  try {
    if (decisionAction.value === 'approve') {
      await approveHeadcountRequest(target.id, decisionComment.value.trim() || undefined)
      ElMessage.success('已审批通过')
    } else {
      await rejectHeadcountRequest(target.id, decisionComment.value.trim())
      ElMessage.success('已驳回该增员需求')
    }
    decisionVisible.value = false
    await refreshDetailAndList(target.id)
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '审批失败')
  } finally {
    saving.value = false
  }
}
async function handleCancel(row: HeadcountRequestItem) {
  try {
    await ElMessageBox.confirm(`确认撤销增员需求「${row.requestNo}」吗？`, '撤销确认', { type: 'warning' })
    await cancelHeadcountRequest(row.id)
    ElMessage.success('已撤销')
    await refreshDetailAndList(row.id)
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') {
      ElMessage.error(error instanceof Error ? error.message : '撤销失败')
    }
  }
}

onMounted(loadAll)
</script>

<style scoped>
.section-title {
  margin: 24px 0 16px;
  font-size: 15px;
}
.timeline-comment {
  margin: 6px 0 0;
  color: var(--el-text-color-regular);
  white-space: pre-wrap;
}
.drawer-actions {
  display: flex;
  gap: 12px;
  margin-top: 16px;
}
.decision-summary {
  margin: 0 0 16px;
  color: var(--el-text-color-regular);
}
</style>
