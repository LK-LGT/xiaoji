<template>
  <div class="approval-center">
    <HeadcountRequests
      eyebrow="APPROVAL CENTER"
      page-title="审批中心"
      page-subtitle="集中处理当前待审批事项（当前接入：增员需求）；可在「增员需求」中查看完整审批记录。"
      initial-status="pending"
      :lock-status="true"
      :show-create="false"
    />
  </div>
</template>

<script setup lang="ts">
import HeadcountRequests from '@/views/system/HeadcountRequests.vue'
</script>
