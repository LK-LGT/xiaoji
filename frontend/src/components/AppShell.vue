<template>
  <!--
    注意：这里刻意不使用 <el-config-provider> 包裹。
    Element Plus 的默认 slot 会在组件卸载时缓存已渲染的分支 vnode，
    与 Vue Router 卸载布局组件的时机冲突，
    导致退出登录时抛 "Cannot read properties of null (reading 'parentNode')"，
    DOM patch 中断、后台框架残留在登录页上。
    中文 locale 改为在 main.ts 中通过 app.use(ElementPlus, { locale }) 全局配置。
  -->
  <div class="app-shell">
      <aside class="sidebar" :class="{ 'sidebar--open': sidebarOpen }">
        <div class="brand">
          <div class="brand-mark">喜</div>
          <div class="brand-text">
            <strong>喜又人力资源智能体</strong>
            <span>AI 人力资源工作台</span>
          </div>
          <button class="sidebar-close" type="button" aria-label="关闭导航" @click="sidebarOpen = false">×</button>
        </div>

        <div class="sidebar-caption">当前工作空间</div>
        <el-dropdown
          v-if="userWorkspaces.length > 1"
          ref="workspaceDropdownRef"
          class="workspace-dropdown"
          trigger="click"
          @command="switchWorkspace"
        >
          <button class="workspace-switcher workspace-switcher--button" type="button" aria-label="切换工作空间">
            <span class="workspace-dot"></span>
            <span class="workspace-switcher__copy">
              <strong>{{ activeWorkspace?.title || '未配置工作台' }}</strong>
              <small>{{ authStore.user?.realName || '当前用户' }}</small>
            </span>
            <el-icon class="workspace-chevron"><ArrowDown /></el-icon>
          </button>
          <template #dropdown>
            <el-dropdown-menu class="workspace-menu">
              <el-dropdown-item
                v-for="workspace in userWorkspaces"
                :key="workspace.id"
                :command="workspace.homePath"
                :disabled="workspace.id === activeWorkspace?.id"
              >
                <span class="workspace-menu__dot"></span>
                <span>{{ workspace.title }}</span>
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
        <div v-else class="workspace-switcher">
          <span class="workspace-dot"></span>
          <div class="workspace-switcher__copy">
            <strong>{{ activeWorkspace?.title || '未配置工作台' }}</strong>
            <small>{{ authStore.user?.realName || '当前用户' }}</small>
          </div>
        </div>

        <nav class="sidebar-nav" aria-label="主导航">
          <div v-if="activeWorkspace" class="nav-group">
            <div class="nav-title">{{ activeWorkspace.title }}</div>
            <template v-for="item in activeEntries" :key="item.path || item.label">
              <div v-if="item.children?.length" class="nav-group nav-group--sub">
                <div class="nav-title nav-title--sub">{{ item.label }}</div>
                <router-link
                  v-for="child in item.children"
                  :key="child.path"
                  class="nav-link nav-link--sub"
                  :to="child.path"
                  @click="sidebarOpen = false"
                >
                  <span class="nav-icon">{{ child.icon }}</span><span>{{ child.label }}</span>
                  <span v-if="menuBadge(child.path)" class="nav-badge">{{ badgeText(menuBadge(child.path)) }}</span>
                </router-link>
              </div>
              <router-link
                v-else
                class="nav-link"
                :to="item.path"
                @click="sidebarOpen = false"
              >
                <span class="nav-icon">{{ item.icon }}</span><span>{{ item.label }}</span>
                <span v-if="menuBadge(item.path)" class="nav-badge">{{ badgeText(menuBadge(item.path)) }}</span>
              </router-link>
            </template>

            <!--
              ★ **动态板块菜单**（2026-11-24）

              ⚠️ **为什么这块是「后端下发」而不是「写死」**
              用户诉求：「侧边栏菜单**不是写死固定**，是**动态渲染**：
                - 系统读取当前登录人的部门；
                - 读取这个部门绑定了哪些功能子模块；
                - 只有这个部门的人员，侧边栏才会加载出【短视频 → 剪辑工作量】；
                - 其他部门的账号，侧边栏**根本不会出现这个入口**」

              ⇒ 后端 `/auth/me` 下发 `moduleMenus`（已按**板块 + 岗位角色 + 权限**过滤）
              ⇒ 前端**只渲染**，不定义。

              ⚠️ **为什么画成「板块分组」**
              用户的描述是「短视频 → 剪辑工作量」，**有层级**
              ⇒ 板块名做分组标题，子模块才是可点击的入口。
            -->
            <div
              v-for="group in visibleModuleGroups"
              :key="group.code"
              class="nav-group nav-group--module"
            >
              <div class="nav-title nav-title--module">{{ group.label }}</div>
              <router-link
                v-for="item in group.children"
                :key="item.path"
                class="nav-link nav-link--module"
                :to="item.path"
                @click="sidebarOpen = false"
              >
                <span class="nav-icon">{{ item.icon }}</span><span>{{ item.label }}</span>
                <span v-if="menuBadge(item.path)" class="nav-badge">{{ badgeText(menuBadge(item.path)) }}</span>
              </router-link>
            </div>
          </div>
        </nav>

        <div class="sidebar-footer">
          <div class="sidebar-footer__line">
            <span class="status-dot" :class="{ 'status-dot--error': !systemHealthy }"></span>{{ healthLabel }}
          </div>
          <span>v{{ appVersion }} · 2026</span>
        </div>
      </aside>

      <div v-if="sidebarOpen" class="sidebar-overlay" @click="sidebarOpen = false"></div>
      <main class="main">
        <header class="topbar">
          <div class="topbar-left">
            <button class="mobile-menu" type="button" aria-label="打开导航" @click="sidebarOpen = true">☰</button>
            <button v-if="canGoBack" class="topbar-back" type="button" aria-label="返回上一级" @click="goToBreadcrumbParent">
              <el-icon><ArrowLeft /></el-icon>
              <span>返回</span>
            </button>
            <nav class="breadcrumbs" aria-label="面包屑导航">
              <template
                v-for="(item, index) in breadcrumbNavigation.breadcrumbs"
                :key="`${item.path || route.path}-${index}`"
              >
                <router-link v-if="item.path" :to="item.path">{{ item.title }}</router-link>
                <strong v-else aria-current="page">{{ item.title }}</strong>
                <b v-if="index < breadcrumbNavigation.breadcrumbs.length - 1" aria-hidden="true">/</b>
              </template>
            </nav>
          </div>
          <div class="topbar-actions">
            <div ref="notificationWrap" class="notification-wrap">
              <button
                class="topbar-icon"
                type="button"
                :aria-expanded="notificationOpen"
                aria-controls="notification-panel"
                :aria-label="messageStore.unreadCount ? `打开消息中心，${messageStore.unreadCount} 条未读消息` : '打开消息中心'"
                @click="toggleNotification"
              >
                <el-icon><Bell /></el-icon>
                <span v-if="messageStore.unreadCount" class="topbar-message-count">
                  {{ badgeText(messageStore.unreadCount) }}
                </span>
              </button>
              <div v-if="notificationOpen" id="notification-panel" class="notification-panel" role="dialog" aria-label="消息中心">
                <div class="notification-panel__head">
                  <div>
                    <strong>消息中心</strong>
                    <small>{{ messageStore.unreadCount ? `${messageStore.unreadCount} 条未读` : '没有新消息' }}</small>
                  </div>
                  <button v-if="messageStore.unreadCount" type="button" class="notification-read-all" @click="markAllRead">
                    全部已读
                  </button>
                </div>
                <div class="notification-panel__list">
                  <button
                    v-for="message in messageStore.unreadMessages"
                    :key="message.id"
                    type="button"
                    class="notification-item"
                    @click="openNotification(message)"
                  >
                    <span class="notification-item__dot" :class="`is-${message.messageType.toLowerCase()}`"></span>
                    <span>
                      <span class="notification-item__title">
                        <strong>{{ message.title }}</strong>
                        <em v-if="message.overdue">逾期</em>
                      </span>
                      <small>{{ message.content || '进入对应页面查看详情' }}</small>
                      <time>{{ formatMessageTime(message.createdAt) }}</time>
                    </span>
                    <b>›</b>
                  </button>
                  <div v-if="messageStore.loading" class="notification-empty">正在加载消息…</div>
                  <div v-else-if="!messageStore.unreadMessages.length" class="notification-empty">
                    <el-icon><Check /></el-icon>
                    <strong>消息已全部读完</strong>
                    <span>新的审批和处理结果会在这里提醒你。</span>
                  </div>
                </div>
                <button type="button" class="notification-panel__footer" @click="openMessageCenter">
                  查看全部消息<span>›</span>
                </button>
              </div>
            </div>
            <span class="topbar-divider"></span>
            <el-button
              v-if="installAvailable"
              class="install-button"
              size="small"
              @click="handleInstall"
            >
              安装到桌面
            </el-button>
            <button class="user-chip" type="button" aria-label="进入用户中心" @click="router.push('/profile')">
              <span class="user-avatar">{{ (authStore.user?.realName || '用').slice(0, 1) }}</span>
              <span class="topbar-user">{{ authStore.user?.realName || '当前用户' }}</span>
            </button>
            <el-button class="logout-button" size="small" @click="logout">退出</el-button>
          </div>
        </header>
        <!--
          页面内容出口。

          路由表采用「组件包装」结构，不是嵌套路由 children：
          每条后台路由的 component 是 router/layout.ts 里 withAppShell(页面组件)
          生成的一个组件对象，它渲染 AppShell，并把具体页面组件作为 page prop 传进来。

          注意：不要写 :depth="1"。Vue Router 4 的 RouterView 没有 depth prop，
          depth 完全由 provide/inject 决定；写 :depth 只会把一个无效属性
          透传给页面组件，不会改变匹配层级。
        -->
        <router-view />
      </main>
    </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowDown, ArrowLeft, Bell, Check } from '@element-plus/icons-vue'
import { ElMessage, ElNotification } from 'element-plus'
import { useRouter } from 'vue-router'
import type { UserMessage } from '@/api/messages'
import { getHealth } from '@/api/system'
import { resolveBreadcrumbNavigation } from '@/navigation/breadcrumbs'
import {
  availableWorkspaces,
  defaultWorkspacePath,
  hasPermission,
  isModuleSubmodulePath,
  resolveActiveWorkspace,
  visibleWorkspaceEntries,
  type WorkspaceId,
} from '@/navigation/workspaces'
import { useAuthStore } from '@/stores/auth'
import { useMessageStore } from '@/stores/messages'
import { buildIdentitySignature, identityChanged } from '@/utils/identityRefresh'
import { canInstall, onInstallAvailability, promptInstall } from '@/utils/pwa'
import { withBasePath } from '@/utils/basePath'
import packageInfo from '../../package.json'

const router = useRouter()
/**
 * 当前路由。
 *
 * 这里刻意使用 router.currentRoute 而不是 useRoute()：
 * useRoute() 依赖 provide/inject，组件卸载过程中该注入会失效，
 * 此时访问 route.path 会抛
 * "Cannot read properties of undefined (reading '/xxx')"，
 * 打断 Vue 的 DOM patch，导致退出登录后后台框架 DOM 残留。
 * router.currentRoute 是 router 实例上的响应式 ref，不受卸载影响。
 */
const route = computed(() => router.currentRoute.value)
const authStore = useAuthStore()
const messageStore = useMessageStore()
const sidebarOpen = ref(false)
const notificationOpen = ref(false)
const workspaceDropdownRef = ref<{ handleClose?: () => void } | null>(null)
const notificationWrap = ref<HTMLElement>()
const systemHealthy = ref(true)
const installAvailable = ref(canInstall())
let unsubscribeInstall: (() => void) | undefined
const appVersion = packageInfo.version
let healthTimer: number | undefined
const MONTH_PLAN_TOPBAR_RETURN_KEY = 'month-plan-topbar-return'

/**
 * 组织身份指纹（见 `utils/identityRefresh.ts`）。
 *
 * ⚠️ **为什么要在窗口聚焦时重拉 `/auth/me`**
 * 飞书组织同步完成后，后端的角色 / 部门 / 权限已经变了，
 * 但前端缓存的 `authStore.user` 还是登录那一刻的旧值
 * ⇒ 用户不刷新页面就永远看不到新的工作台。
 *
 * 这里只在**指纹真的变化**时提示，避免每次切窗口都打扰；
 * 同时限制为最多每分钟一次，减少无意义的 `/auth/me` 请求。
 */
const identitySignature = ref('')
let identityRefreshAt = 0
let identityRefreshInFlight = false
/** 组件是否仍挂载：防止请求返回时用户已退出登录，提示弹到登录页上。 */
let appShellActive = true
const IDENTITY_REFRESH_INTERVAL_MS = 60_000

const userPermissions = computed(() => authStore.user?.permissions || [])
/**
 * ⚠️ **部门可用的功能板块**（部门维度）。
 *
 * ⚠️ **为什么要单独一个维度**
 * 2026-11-21 用户投诉：「别的部门为什么会有剪辑板块？」
 * ⇒ 只按权限过滤时，全公司每个部门的侧边栏都会出现「剪辑工作量」。
 * ⇒ 菜单项要显示必须**同时**满足：
 *   ① `permission` —— 这个人能不能干这件事（角色维度）
 *   ② `module` —— 这个部门有没有这个业务（组织维度）
 */
const userModules = computed(() => authStore.user?.modules || [])
const userWorkspaces = computed(() => availableWorkspaces(userPermissions.value))

/**
 * ⚠️⚠️ **「来源工作区」记忆**（2026-11-24）—— 修复「点板块内容就跳到另一个层级」。
 *
 * ⚠️ **问题复现**
 * 管理员在「系统管理端」点侧边栏的【短视频 → 剪辑工作量】
 * ⇒ 子模块路径是 ``/performance/pan-workload``
 * ⇒ 纯前缀匹配会把它判成「绩效管理」工作区
 * ⇒ 侧边栏标题、菜单、面包屑**整体跳到另一个层级**。
 *
 * ⚠️ **为什么需要「记忆」而不是每次都算**
 * 板块子模块的路径**带** ``/performance`` 前缀，
 * 所以**光看当前路径无法知道**用户是从哪个工作区点进来的
 * ⇒ 进入板块页面前，把当前工作区记下来。
 *
 * ⚠️ **记忆什么时候被更新**
 * 只有在**离开板块子模块**、进入普通工作区路径时才刷新
 * ⇒ 在板块页面之间来回跳时不会丢。
 */
const rememberedWorkspaceId = ref<WorkspaceId | undefined>(undefined)

const activeWorkspace = computed(() => resolveActiveWorkspace(
  route.value.path,
  authStore.user?.moduleMenus || [],
  userWorkspaces.value,
  rememberedWorkspaceId.value,
))

const activeEntries = computed(() => activeWorkspace.value
  ? visibleWorkspaceEntries(activeWorkspace.value, userPermissions.value, userModules.value)
  : [])

/**
 * ★ **动态板块菜单分组**（2026-11-24）。
 *
 * ⚠️ **数据来源**
 * 后端 `/auth/me` 下发的 `moduleMenus` —— 已按
 * **板块（部门维度）+ 岗位角色（reporter/reviewer/none）+ 权限**过滤。
 *
 * ⚠️ **前端还要再过一道权限（纵深防御）**
 * 后端漏过滤时，前端不会把它放出来。
 *
 * ⚠️ **为什么剔除空分组**
 * 一个子模块都看不到的板块不该显示标题（否则点开是空的）。
 */
const visibleModuleGroups = computed(() => {
  const groups = authStore.user?.moduleMenus || []
  return groups
    .map((group) => ({
      ...group,
      children: (group.children || []).filter((item) =>
        !item.permission || hasPermission(userPermissions.value, item.permission),
      ),
    }))
    .filter((group) => group.children.length > 0)
})
const breadcrumbNavigation = computed(() => resolveBreadcrumbNavigation(
  { path: route.value.path, query: route.value.query },
  activeWorkspace.value?.homePath,
  authStore.user?.moduleMenus || [],
))
const canGoBack = computed(() => Boolean(breadcrumbNavigation.value.parentPath))
const healthLabel = computed(() => systemHealthy.value ? '系统运行正常' : '服务连接异常')

function goToBreadcrumbParent() {
  const parentPath = breadcrumbNavigation.value.parentPath
  if (!parentPath) return
  if (isMonthPlanEditorReturn(parentPath)) {
    try {
      window.sessionStorage.setItem(MONTH_PLAN_TOPBAR_RETURN_KEY, '1')
    } catch {
      // Ignore storage failures; navigation should still work.
    }
  }
  void router.push(parentPath)
}

function isMonthPlanEditorReturn(parentPath: string) {
  return (
    parentPath === '/employee/month-plans' &&
    /^\/employee\/month-plans\/(?:new|\d+)\/edit$/.test(route.value.path)
  ) || (
    parentPath === '/leader/my-month-plans' &&
    /^\/leader\/my-month-plans\/(?:new|\d+)\/edit$/.test(route.value.path)
  )
}

watch(() => authStore.token, async (token) => {
  if (!token) {
    messageStore.reset()
    return
  }
  await messageStore.refresh().catch(() => undefined)
  messageStore.startPolling()
}, { immediate: true })

// 窄屏下侧边栏是抽屉式覆盖层，路由切换后必须自动收起，
// 否则新页面内容会被侧边栏挡住。
watch(() => route.value.fullPath, () => {
  sidebarOpen.value = false
})

/**
 * ⚠️ **维护「来源工作区」记忆**（2026-11-24）。
 *
 * ⚠️ **规则**
 * - 路径**命中板块子模块** ⇒ **不动记忆**（在板块页之间跳也要记得来路）
 * - 其它路径 ⇒ 把当前工作区**记下来**（下次进板块页时回到这里）
 */
watch(
  () => [route.value.path, activeWorkspace.value?.id] as const,
  ([path, workspaceId]) => {
    if (isModuleSubmodulePath(path, authStore.user?.moduleMenus || [])) return
    if (workspaceId) rememberedWorkspaceId.value = workspaceId
  },
  { immediate: true },
)

onMounted(() => {
  document.addEventListener('click', closeNotificationOnOutsideClick)
  identitySignature.value = buildIdentitySignature(authStore.user)
  window.addEventListener('focus', handleWindowFocus)
  document.addEventListener('visibilitychange', handleVisibilityChange)
  installAvailable.value = canInstall()
  unsubscribeInstall = onInstallAvailability((available) => {
    installAvailable.value = available
  })
  void refreshHealth()
  healthTimer = window.setInterval(refreshHealth, 60_000)
})

onBeforeUnmount(() => {
  appShellActive = false
  document.removeEventListener('click', closeNotificationOnOutsideClick)
  window.removeEventListener('focus', handleWindowFocus)
  document.removeEventListener('visibilitychange', handleVisibilityChange)
  unsubscribeInstall?.()
  if (healthTimer) window.clearInterval(healthTimer)
  // 身份更新提示是持久通知，退出登录/卸载后不应残留在登录页上。
  ElNotification.closeAll()
  messageStore.stopPolling()
  // 关闭可能处于打开状态的下拉菜单。
  // Element Plus 的下拉浮层通过 Teleport 渲染到 body，
  // 若在组件卸载时仍处于打开状态，Teleport 的节点清理会与
  // Vue 的 DOM patch 冲突，抛出
  // "Cannot read properties of null (reading 'parentNode')"，
  // 导致 DOM patch 中断、后台框架残留在登录页上。
  closeWorkspaceDropdown()
})

async function refreshHealth() {
  try {
    const health = await getHealth()
    // BUG-R6-15：后端 `/health` 返回 `status: "ok"`（`/v1/health` 同样返回 "ok"），
    // 前端原先只认 "UP"，导致侧边栏常驻显示“服务连接异常”。
    const status = String(health.status ?? '').trim().toUpperCase()
    systemHealthy.value = status === 'OK' || status === 'UP'
  } catch {
    systemHealthy.value = false
  }
}

function handleWindowFocus() {
  void refreshIdentityIfChanged()
}

function handleVisibilityChange() {
  if (document.visibilityState === 'visible') void refreshIdentityIfChanged()
}

/**
 * 窗口重新获得焦点时，检查组织身份是否变化。
 *
 * ⚠️ **只提示、不强制跳转**：用户可能正在填表，
 * 自动切走会丢草稿 ⇒ 由用户点击提示后再切工作台。
 */
async function refreshIdentityIfChanged() {
  if (!authStore.token || identityRefreshInFlight) return
  const now = Date.now()
  if (now - identityRefreshAt < IDENTITY_REFRESH_INTERVAL_MS) return
  identityRefreshAt = now
  identityRefreshInFlight = true

  const previous = identitySignature.value
  try {
    await authStore.loadMe()
    if (!appShellActive) return
    const next = buildIdentitySignature(authStore.user)
    if (identityChanged(previous, next)) {
      identitySignature.value = next
      notifyIdentityChanged()
      return
    }
    if (next) identitySignature.value = next
  } catch {
    // 网络抖动、会话失效交给全局拦截器处理；这里静默，不打扰用户。
  } finally {
    identityRefreshInFlight = false
  }
}

function notifyIdentityChanged() {
  const homePath = defaultWorkspacePath(authStore.user?.permissions || [])
  ElNotification.closeAll()
  ElNotification({
    title: '组织身份已更新',
    message: homePath
      ? '你的部门或角色已调整，点击此提示切换到新的工作台。'
      : '你的部门或角色已调整，工作台菜单已按新身份刷新。',
    type: 'info',
    // 需要用户看到并决定何时切换，不自动消失。
    duration: 0,
    onClick: () => {
      ElNotification.closeAll()
      if (homePath) void router.push(homePath)
    },
  })
}

/**
 * 把应用安装到桌面。
 *
 * Chrome/Edge 支持 beforeinstallprompt，能直接弹系统安装框；
 * 其它浏览器（尤其 iOS Safari）没有该事件，安装按钮不会出现，
 * 需要用户用浏览器菜单「安装应用 / 添加到主屏幕」。
 */
async function handleInstall() {
  const outcome = await promptInstall()
  if (outcome === 'accepted') {
    ElMessage.success('已开始安装，完成后可从桌面直接打开')
  } else if (outcome === 'unavailable') {
    ElMessage.info('当前浏览器不支持一键安装，请用浏览器菜单“安装应用/添加到主屏幕”')
  }
}

/**
 * 退出登录：
 * 1. 调用退出接口并清除本地凭证（接口异常也必须清除）
 * 2. 清理与登录态相关的 UI 状态
 * 3. 完成路由跳转到登录页
 * 4. 跳转成功后才提示“退出成功”
 *
 * 退出时若 SPA 内跳转后后台框架 DOM 仍残留（Vue 的 DOM patch 被中断），
 * 会退回到整页跳转，确保用户一定能真正回到登录页。
 */
async function logout() {
  let apiError: unknown = null
  try {
    await authStore.logout()
  } catch (error) {
    apiError = error
    console.error('Logout API error:', error)
  } finally {
    // 兜底：强制清空所有凭证，确保退出状态干净
    authStore.token = ''
    authStore.refreshToken = ''
    authStore.user = null
    localStorage.removeItem('planning_access_token')
    localStorage.removeItem('planning_refresh_token')
    sessionStorage.clear()
  }

  messageStore.reset()
  notificationOpen.value = false

  let navigated = false
  try {
    await router.replace('/login')
    navigated = true
  } catch (error) {
    console.error('Router navigation failed, falling back to location.href:', error)
  }

  if (!navigated) {
    window.location.replace(withBasePath('/login'))
    return
  }

  // 等待 Vue 完成 DOM patch，确认后台框架确实被卸载。
  // 若 AppShell 的 DOM 仍然残留（例如组件卸载过程中抛错导致 patch 中断），
  // 退回整页跳转，保证用户真正离开后台界面。
  await nextTick()
  await new Promise((resolve) => window.setTimeout(resolve, 0))
  if (document.querySelector('.app-shell')) {
    console.warn('App shell still mounted after logout, falling back to full page reload.')
    window.location.replace(withBasePath('/login'))
    return
  }

  ElMessage.closeAll()
  ElMessage.success(apiError ? '已退出登录（服务端返回异常，本地凭证已清除）' : '退出成功')
}

async function switchWorkspace(command: string | number | object) {
  if (typeof command !== 'string') return
  sidebarOpen.value = false
  await router.push(command)
}

/** 关闭工作空间下拉菜单（避免卸载时 Teleport 浮层残留） */
function closeWorkspaceDropdown() {
  try {
    workspaceDropdownRef.value?.handleClose?.()
  } catch {
    // 忽略关闭失败，卸载流程不能因此中断。
  }
}

async function toggleNotification() {
  notificationOpen.value = !notificationOpen.value
  if (notificationOpen.value) await messageStore.refresh(true)
}

async function openNotification(message: UserMessage) {
  await messageStore.markRead(message)
  notificationOpen.value = false
  if (message.route) await router.push(message.route)
}

async function markAllRead() {
  const updated = await messageStore.markAllRead()
  ElMessage.success(updated ? `已将 ${updated} 条消息标为已读` : '当前没有未读消息')
}

async function openMessageCenter() {
  notificationOpen.value = false
  await router.push('/messages')
}

function menuBadge(path: string) {
  return messageStore.badgeFor(path)
}

function badgeText(count: number) {
  return count > 99 ? '99+' : String(count)
}

function formatMessageTime(value?: string) {
  return value ? value.replace('T', ' ').slice(0, 16) : '刚刚'
}

function closeNotificationOnOutsideClick(event: MouseEvent) {
  if (!notificationOpen.value || !notificationWrap.value?.contains(event.target as Node)) return
  notificationOpen.value = false
}
</script>
