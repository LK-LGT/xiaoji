<template>
  <section class="page-panel">
    <div class="page-header">
      <div>
        <span class="eyebrow">EMPLOYEE OFFBOARDING</span>
        <h1 class="page-title">离职管理</h1>
        <p class="page-subtitle">员工离职办理、工作交接与账号停用记录，数据来自飞书人事台账。</p>
      </div>
      <el-button @click="router.push('/system/employees')">查看员工花名册</el-button>
    </div>

    <EmployeeLifecycleFlow active="offboarding" />

    <div class="section-card">
      <div class="section-header">
        <div>
          <h2>离职申请与离职员工</h2>
          <p>同步自飞书审批台账「离职申请-自动数据」与「员工离职」，支持按申请状态筛选和关键字搜索。</p>
        </div>
      </div>
      <HrLedgerTableView :tables="offboardingTables" />
    </div>
  </section>
</template>

<script setup lang="ts">
import { useRouter } from 'vue-router'
import HrLedgerTableView from '@/components/HrLedgerTableView.vue'
import EmployeeLifecycleFlow from '@/components/EmployeeLifecycleFlow.vue'

const router = useRouter()
const offboardingTables = [
  { tableId: 'tblVFVdJqkOwXli8', label: '离职申请-自动数据' },
  { tableId: 'tblnS3ZcbgvysBqi', label: '员工离职' },
]
</script>
