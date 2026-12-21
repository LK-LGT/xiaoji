<template>
  <section class="page-panel">
    <div class="page-header">
      <div>
        <span class="eyebrow">PERFORMANCE MANAGEMENT</span>
        <h1 class="page-title">绩效管理</h1>
        <p class="page-subtitle">统一进入考核方案、绩效分析、周报设置与汇总页面。</p>
      </div>
    </div>

    <div class="performance-entry-grid">
      <button
        v-for="entry in entries"
        :key="entry.path"
        type="button"
        class="section-card performance-entry"
        @click="router.push(entry.path)"
      >
        <span class="performance-entry__icon">{{ entry.icon }}</span>
        <span>
          <strong>{{ entry.title }}</strong>
          <small>{{ entry.description }}</small>
        </span>
        <b>进入 ›</b>
      </button>
    </div>
  </section>
</template>

<script setup lang="ts">
import { useRouter } from 'vue-router'

const router = useRouter()

const entries = [
  { title: '考核方案管理', path: '/system/performance-schemes', icon: '◈', description: '维护考核方案、KPI 指标与评分说明' },
  { title: '绩效分析', path: '/system/performance-analytics', icon: '◫', description: '查看绩效分析与改进建议' },
  { title: '周报维度设置', path: '/system/weekly-report-settings', icon: '▤', description: '配置各部门主管的周报汇报指标' },
  { title: '周报汇总', path: '/weekly-report-summary', icon: '▥', description: '查看主管与员工周报提交情况' },
  { title: 'OKR', path: '/system/okr', icon: '◎', description: '目标与关键结果管理（建设中）' },
]
</script>

<style scoped>
.performance-entry-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 14px;
}
.performance-entry {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 18px;
  text-align: left;
  cursor: pointer;
  border: 1px solid var(--el-border-color-lighter);
}
.performance-entry:hover {
  border-color: var(--el-color-primary-light-5);
}
.performance-entry__icon {
  font-size: 20px;
  color: var(--el-color-primary);
}
.performance-entry span:nth-child(2) {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 4px;
}
.performance-entry strong {
  font-size: 14px;
}
.performance-entry small {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.performance-entry b {
  color: var(--el-color-primary);
  font-size: 12px;
}
</style>
