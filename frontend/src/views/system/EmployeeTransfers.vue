<template>
  <section class="page-panel">
    <div class="page-header">
      <div>
        <span class="eyebrow">EMPLOYEE TRANSFER</span>
        <h1 class="page-title">转正/调动</h1>
        <p class="page-subtitle">员工转正办理与部门、岗位、直属负责人调动记录。</p>
      </div>
      <el-button @click="router.push('/system/employees')">查看员工花名册</el-button>
    </div>

    <div class="section-card">
      <div class="section-header">
        <div>
          <h2>功能建设中</h2>
          <p>转正与调动流程将在这里统一办理；当前员工归属组织、岗位和直属负责人可先在「员工花名册」中维护。</p>
        </div>
      </div>
      <el-empty description="转正/调动流程尚未配置，敬请期待" />
    </div>
  </section>
</template>

<script setup lang="ts">
import { useRouter } from 'vue-router'

const router = useRouter()
</script>
