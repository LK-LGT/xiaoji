<template>
  <section class="page-panel" v-loading="loading">
    <div class="page-header">
      <div>
        <span class="eyebrow">TODAY TODO</span>
        <h1 class="page-title">今日待办</h1>
        <p class="page-subtitle">集中查看需要你处理的待办事项，点击「去处理」直接进入对应业务页面。</p>
      </div>
      <el-button @click="loadAll">刷新</el-button>
    </div>

    <div class="filter-bar">
      <el-radio-group v-model="filters.unreadOnly" @change="search">
        <el-radio-button :value="true">未完成</el-radio-button>
        <el-radio-button :value="false">全部待办</el-radio-button>
      </el-radio-group>
      <el-button type="primary" @click="search">查询</el-button>
    </div>

    <div class="table-card">
      <el-table :data="page.records" empty-text="暂无待办事项">
        <el-table-column label="待办事项" min-width="260">
          <template #default="{ row }">
            <strong>{{ row.title }}</strong>
            <p v-if="row.content" class="todo-content">{{ row.content }}</p>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag :type="row.overdue ? 'danger' : row.status === 'UNREAD' ? 'warning' : 'info'" effect="plain">
              {{ row.overdue ? '已逾期' : row.status === 'UNREAD' ? '待处理' : '已读' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="截止时间" width="170">
          <template #default="{ row }">{{ formatTime(row.dueAt) || '未设置' }}</template>
        </el-table-column>
        <el-table-column label="创建时间" width="170">
          <template #default="{ row }">{{ formatTime(row.createdAt) }}</template>
        </el-table-column>
        <el-table-column label="操作" fixed="right" width="180">
          <template #default="{ row }">
            <el-button v-if="row.route" link type="primary" @click="openTodo(row)">去处理</el-button>
            <el-button v-if="row.status === 'UNREAD'" link @click="markRead(row)">标记已读</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>
    <div class="pagination-row">
      <span>共 {{ page.total }} 条待办</span>
      <el-pagination
        v-model:current-page="filters.pageNo"
        :page-size="filters.pageSize"
        layout="prev, pager, next"
        :total="page.total"
        @current-change="loadTodos"
      />
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { listMessagesApi, type MessagePage, type UserMessage } from '@/api/messages'
import { useMessageStore } from '@/stores/messages'

const router = useRouter()
const messageStore = useMessageStore()

const loading = ref(false)
const filters = reactive({ unreadOnly: true, pageNo: 1, pageSize: 20 })
const page = reactive<MessagePage>({ records: [], total: 0, pageNo: 1, pageSize: 20, unreadCount: 0 })

function formatTime(value?: string | null) {
  return value ? value.replace('T', ' ').slice(0, 16) : ''
}

async function loadTodos() {
  loading.value = true
  try {
    Object.assign(page, await listMessagesApi({
      messageType: 'TODO',
      unreadOnly: filters.unreadOnly,
      pageNo: filters.pageNo,
      pageSize: filters.pageSize,
    }))
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '待办列表加载失败')
  } finally {
    loading.value = false
  }
}

async function loadAll() {
  await Promise.all([loadTodos(), messageStore.refresh(true)])
}

function search() {
  filters.pageNo = 1
  void loadTodos()
}

async function markRead(row: UserMessage) {
  try {
    await messageStore.markRead(row)
    ElMessage.success('已标记为已读')
    await loadAll()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '操作失败')
  }
}

async function openTodo(row: UserMessage) {
  try {
    if (row.status === 'UNREAD') await messageStore.markRead(row)
    if (row.route) await router.push(row.route)
    else await loadAll()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '打开待办失败')
  }
}

onMounted(loadAll)
</script>

<style scoped>
.todo-content {
  margin: 4px 0 0;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
</style>
