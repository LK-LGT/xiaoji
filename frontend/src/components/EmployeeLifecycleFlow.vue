<template>
  <nav class="lifecycle-flow" aria-label="员工全生命周期闭环">
    <div class="lifecycle-flow-steps">
      <template v-for="(step, index) in STEPS" :key="step.key">
        <button
          type="button"
          class="lifecycle-flow-step"
          :class="{ 'is-active': step.key === active, 'is-link': step.key !== active }"
          :aria-current="step.key === active ? 'step' : undefined"
          @click="go(step.path)"
        >
          <span class="lifecycle-flow-no">{{ index + 1 }}</span>
          <span class="lifecycle-flow-text">
            <strong>{{ step.label }}</strong>
            <small>{{ step.hint }}</small>
          </span>
        </button>
        <span v-if="index < STEPS.length - 1" class="lifecycle-flow-arrow" aria-hidden="true">→</span>
      </template>
    </div>
    <button
      type="button"
      class="lifecycle-flow-ledger"
      :class="{ 'is-active': active === 'ledger' }"
      @click="go('/system/hr-ledger')"
    >
      <span class="lifecycle-flow-text">
        <strong>人事台账 · 留痕</strong>
        <small>各环节原始记录与审批流水</small>
      </span>
    </button>
  </nav>
</template>

<script setup lang="ts">
import { useRouter } from 'vue-router'

defineProps<{ active: 'headcount' | 'register' | 'transfers' | 'offboarding' | 'roster' | 'ledger' }>()

const router = useRouter()

const STEPS = [
  { key: 'headcount', no: 1, label: '增员需求', hint: '用人部门提需求', path: '/system/headcount-requests' },
  { key: 'register', no: 2, label: '入职办理', hint: '待入职 → 入职资料 → 花名册', path: '/system/employee-register' },
  { key: 'transfers', no: 3, label: '转正/调岗', hint: '飞书审批通过 → 同步花名册', path: '/system/employee-transfers' },
  { key: 'offboarding', no: 4, label: '离职管理', hint: '飞书申请通过 → 花名册移至离职名单', path: '/system/employee-offboarding' },
  { key: 'roster', no: 5, label: '员工花名册', hint: '随人员变动实时同步', path: '/system/employees' },
] as const

function go(path: string) {
  void router.push(path)
}
</script>

<style scoped>
.lifecycle-flow {
  display: flex;
  flex-wrap: wrap;
  align-items: stretch;
  gap: 10px;
  margin-bottom: 14px;
  padding: 10px 12px;
  border: 1px solid #e4e7ed;
  border-radius: 10px;
  background: #fafbfc;
}
.lifecycle-flow-steps {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  flex: 1 1 auto;
}
.lifecycle-flow-step {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  border: 1px solid #dcdfe6;
  border-radius: 8px;
  background: #fff;
  cursor: pointer;
  text-align: left;
  transition: border-color 0.15s, box-shadow 0.15s;
}
.lifecycle-flow-step:hover,
.lifecycle-flow-ledger:hover {
  border-color: #c26a2d;
}
.lifecycle-flow-step.is-active,
.lifecycle-flow-ledger.is-active {
  border-color: #c26a2d;
  background: #fdf1e7;
  box-shadow: 0 0 0 1px #c26a2d inset;
}
.lifecycle-flow-no {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: #c26a2d;
  color: #fff;
  font-size: 12px;
  font-weight: 700;
  flex: 0 0 auto;
}
.lifecycle-flow-text {
  display: flex;
  flex-direction: column;
  line-height: 1.25;
}
.lifecycle-flow-text strong {
  font-size: 13px;
  color: #303133;
  white-space: nowrap;
}
.lifecycle-flow-text small {
  font-size: 11px;
  color: #909399;
  white-space: nowrap;
}
.lifecycle-flow-arrow {
  color: #c0c4cc;
  font-size: 13px;
}
.lifecycle-flow-ledger {
  display: inline-flex;
  align-items: center;
  padding: 6px 12px;
  border: 1px dashed #c8a27a;
  border-radius: 8px;
  background: #fffaf4;
  cursor: pointer;
  text-align: left;
}
</style>
