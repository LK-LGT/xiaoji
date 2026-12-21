<template>
  <section class="page-panel">
    <div class="page-header">
      <div>
        <span class="eyebrow">EMPLOYEE OFFBOARDING</span>
        <h1 class="page-title">离职管理</h1>
        <p class="page-subtitle">员工离职办理、工作交接与账号停用记录。</p>
      </div>
      <el-button @click="router.push('/system/employees')">查看员工花名册</el-button>
    </div>

    <div class="section-card">
      <div class="section-header">
        <div>
          <h2>功能建设中</h2>
          <p>离职申请与交接流程将在这里统一办理；当前可在「员工花名册」中禁用离职员工账号并调整归属。</p>
        </div>
      </div>
      <el-empty description="离职办理流程尚未配置，敬请期待" />
    </div>
  </section>
</template>

<script setup lang="ts">
import { useRouter } from 'vue-router'

const router = useRouter()
</script>
