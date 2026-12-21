<template>
  <section class="page-panel">
    <div class="page-header">
      <div>
        <span class="eyebrow">{{ eyebrow }}</span>
        <h1 class="page-title">{{ title }}</h1>
        <p class="page-subtitle">{{ description }}</p>
      </div>
      <el-button v-if="actionPath && actionLabel" @click="router.push(actionPath)">{{ actionLabel }}</el-button>
    </div>

    <div class="section-card">
      <div class="section-header">
        <div>
          <h2>功能建设中</h2>
          <p>菜单入口与权限已配置完成，业务数据和流程将在后续迭代中接入。</p>
        </div>
      </div>
      <el-empty :description="`${title}功能尚未开放，敬请期待`" />
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()

const title = computed(() => String(route.meta.pageTitle || '功能建设中'))
const eyebrow = computed(() => String(route.meta.pageEyebrow || 'HR MODULE'))
const description = computed(() => String(route.meta.pageDescription || '人事业务模块。'))
const actionLabel = computed(() => String(route.meta.pageActionLabel || ''))
const actionPath = computed(() => String(route.meta.pageActionPath || ''))
</script>
