<template>
  <section class="page-panel">
    <div class="page-header">
      <div>
        <span class="eyebrow">EMPLOYEE TRANSFER</span>
        <h1 class="page-title">转正/调动</h1>
        <p class="page-subtitle">员工转正办理与部门、岗位、直属负责人调动记录，数据来自飞书人事台账。</p>
      </div>
      <el-button @click="router.push('/system/employees')">查看员工花名册</el-button>
    </div>

    <div class="section-card">
      <div class="section-header">
        <div>
          <h2>转正申请</h2>
          <p>同步自飞书审批台账「转正申请-自动数据」，按申请状态筛选并查看申请人、职位、入职日期和转正日期。</p>
        </div>
      </div>
      <HrLedgerTableView :tables="lifecycleTables" />
    </div>

    <div class="section-card transfer-note">
      <el-alert
        type="info"
        :closable="false"
        show-icon
        title="调动记录：飞书人事台账暂未提供调动申请数据表；调动可在「员工花名册」中调整部门、岗位和直属负责人。"
      />
    </div>
  </section>
</template>

<script setup lang="ts">
import { useRouter } from 'vue-router'
import HrLedgerTableView from '@/components/HrLedgerTableView.vue'

const router = useRouter()
const lifecycleTables = [{ tableId: 'tblU0LEJtUNzx3Rz', label: '转正申请-自动数据' }]
</script>

<style scoped>
.transfer-note {
  margin-top: 16px;
}
</style>
