import { createRouter, createWebHistory } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  canAccessPath,
  defaultWorkspacePath,
  hasAnyPermission,
} from '@/navigation/workspaces'
import { resolveLegacyResultPath } from '@/navigation/resultRoutes'
import { useAuthStore } from '@/stores/auth'
import { pinia } from '@/stores'
import { withAppShell } from '@/router/layout'

// 扩展 Vue Router 的路由 Meta 类型
declare module 'vue-router' {
  interface RouteMeta {
    public?: boolean
    permission?: string
    /** 任一命中即可访问（用于 HR / 部门负责人共用的页面）。 */
    permissions?: string[]
    passwordChange?: boolean
    /** 通用人事占位页的展示文案（HrModulePlaceholder 读取）。 */
    pageTitle?: string
    pageEyebrow?: string
    pageDescription?: string
    pageActionLabel?: string
    pageActionPath?: string
    /** HR 统计分析 4 个页面共用 HrAnalytics 组件时的视图标识。 */
    analyticsView?: 'dashboard' | 'constellations' | 'departments' | 'employment-status'
  }
}

// ---------------------------------------------------------------------------
// 路由组件一律使用「静态 import」。
//
// 止血原因：此前所有页面都是 () => import(...) 懒加载，在
// @vitejs/plugin-vue 5.2.4 + vite 6.4.3 组合下偶发出现模块 default 为
// undefined 的情况，Vue Router 解析出来的组件是 undefined，<router-view />
// 直接渲染成空注释节点（<!---->），表现为「左侧菜单能点、右侧整页空白」。
//
// 静态 import 让 Vite 在模块图里一次性解析出真实的组件对象，
// 从根上绕开动态 chunk 的 default 解析问题。
// 后续业务稳定后可以再按需切回懒加载，但必须配合 Suspense + 错误兜底。
// ---------------------------------------------------------------------------

import Login from '@/views/Login.vue'
import ChangePassword from '@/views/ChangePassword.vue'
import FeishuCallback from '@/views/FeishuCallback.vue'
import NoAccess from '@/views/NoAccess.vue'
import MessageCenter from '@/views/MessageCenter.vue'
import UserProfile from '@/views/profile/UserProfile.vue'

import EmployeeDashboard from '@/views/employee/EmployeeDashboard.vue'
import EmployeeMonthPlanEdit from '@/views/employee/EmployeeMonthPlanEdit.vue'
import EmployeeMonthPlanAiWorkspace from '@/views/employee/EmployeeMonthPlanAiWorkspace.vue'
import EmployeeDayPlanEdit from '@/views/employee/EmployeeDayPlanEdit.vue'
import EmployeePerformanceEvidence from '@/views/employee/EmployeePerformanceEvidence.vue'
import EmployeeAppeals from '@/views/employee/EmployeeAppeals.vue'
import EmployeeMonthPlanList from '@/views/employee/EmployeeMonthPlanListRefactored.vue'
import EmployeeDayPlanList from '@/views/employee/EmployeeDayPlanList.vue'
import EmployeeWeekPlanList from '@/views/employee/EmployeeWeekPlanList.vue'
import EmployeeWeekPlanEdit from '@/views/employee/EmployeeWeekPlanEdit.vue'
import EmployeeWeekPlanDetail from '@/views/employee/EmployeeWeekPlanDetail.vue'
import EmployeeResultCenter from '@/views/employee/EmployeeResultCenter.vue'
import EmployeeResultPackageWorkspace from '@/views/employee/EmployeeResultPackageWorkspace.vue'
import EmployeeResultArchiveDetail from '@/views/employee/EmployeeResultArchiveDetail.vue'
import EmployeeWeeklyReports from '@/views/employee/EmployeeWeeklyReports.vue'

import LeaderWorkbench from '@/views/leader/LeaderWorkbench.vue'
import LeaderEmployeeWork from '@/views/leader/LeaderEmployeeWork.vue'
import DailyReview from '@/views/leader/DailyReview.vue'
import WeekPlanApproval from '@/views/leader/WeekPlanApproval.vue'
import WeekResultApproval from '@/views/leader/WeekResultApproval.vue'
import ResultSuggest from '@/views/leader/ResultSuggest.vue'
import PlanAdjust from '@/views/leader/PlanAdjust.vue'
import TeamLedger from '@/views/leader/TeamLedger.vue'
import AiMonthPlanContext from '@/views/leader/AiMonthPlanContext.vue'
import LeaderKnowledge from '@/views/leader/LeaderKnowledge.vue'
import WeeklyReport from '@/views/leader/WeeklyReport.vue'
import WeeklyReportOverview from '@/views/leader/WeeklyReportOverview.vue'

import DepartmentDashboard from '@/views/department/DepartmentDashboard.vue'
import MonthPlanApproval from '@/views/department/MonthPlanApproval.vue'
import ResultConfirm from '@/views/department/ResultConfirm.vue'
import Todo from '@/views/department/Todo.vue'
import DeliverableTemplate from '@/views/department/DeliverableTemplate.vue'
import AcceptanceStandard from '@/views/department/AcceptanceStandard.vue'
import ScoreRule from '@/views/department/ScoreRule.vue'
import DepartmentLedger from '@/views/department/DepartmentLedger.vue'
import ExportTasks from '@/views/department/ExportTasks.vue'

import SystemDashboard from '@/views/system/SystemDashboard.vue'
import EmployeeRegister from '@/views/system/EmployeeRegister.vue'
import EmployeeManagement from '@/views/system/EmployeeManagement.vue'
import EmployeeTransfers from '@/views/system/EmployeeTransfers.vue'
import EmployeeOffboarding from '@/views/system/EmployeeOffboarding.vue'
import OrgManagement from '@/views/system/OrgManagement.vue'
// ⚠️ **「角色管理」/「权限管理」已下线**（2026-11-26）
//
// ❌ **为什么下线**
//   两个页面对应的后端接口返回**硬编码假数据**，库里没有 `role` 表 ⇒
//   页面能看能填，但**存不进去**（POST/PUT 是 no-op）。
//
// ❌ **为什么不接真实数据**
//   现在的权限模型**不是** RBAC 角色表，而是「角色 × 部门 × 汇报线」的
//   **动态判定** —— 角色由系统按真实身份**自动推导**，不人工分配。
//   ⇒ 做「角色表」等于倒退回被废弃的模型。
//
// ✅ **保留路由**：老链接不 404，直接访问时给出明确说明（而非白屏）。
//    **菜单入口已移除**（见 `navigation/workspaces.ts`）。
import RetiredRoleManagement from '@/views/system/RetiredRoleManagement.vue'
import DepartmentModules from '@/views/system/DepartmentModules.vue'
import WeeklyReportSettings from '@/views/system/WeeklyReportSettings.vue'
import WorkdayRules from '@/views/system/WorkdayRules.vue'
import RetiredWeekPlanSupplement from '@/views/system/RetiredWeekPlanSupplement.vue'
import AuditLog from '@/views/system/AuditLog.vue'
import AiManagement from '@/views/system/AiManagement.vue'
import PerformanceAnalytics from '@/views/system/PerformanceAnalytics.vue'
import EnterpriseKnowledge from '@/views/system/EnterpriseKnowledge.vue'
import FeishuSyncManagement from '@/views/system/FeishuSyncManagement.vue'
import AttendanceSyncManagement from '@/views/system/AttendanceSyncManagement.vue'
import AttendanceManagement from '@/views/system/AttendanceManagement.vue'
import AttendanceSettings from '@/views/system/AttendanceSettings.vue'
import HeadcountRequests from '@/views/system/HeadcountRequests.vue'
import HrLedger from '@/views/system/HrLedger.vue'
import HrAnalytics from '@/views/system/HrAnalytics.vue'
import PersonalityTest from '@/views/system/PersonalityTest.vue'
import ApprovalCenter from '@/views/system/ApprovalCenter.vue'
import TodayTodo from '@/views/system/TodayTodo.vue'
import PerformanceManagement from '@/views/system/PerformanceManagement.vue'
import HrModulePlaceholder from '@/views/system/HrModulePlaceholder.vue'
import PanVerificationManagement from '@/views/system/PanVerificationManagement.vue'

import SchemeFilling from '@/views/performance/SchemeFilling.vue'
import SchemeManagement from '@/views/performance/SchemeManagement.vue'
import PerformanceDashboard from '@/views/performance/PerformanceDashboard.vue'
import EmployeeSelfReview from '@/views/performance/EmployeeSelfReview.vue'
import ManagerReview from '@/views/performance/ManagerReview.vue'
import PanWorkloadPanel from '@/views/performance/PanWorkloadPanel.vue'
import PanWorkloadEntry from '@/views/performance/PanWorkloadEntry.vue'
import PanWorkloadPage from '@/views/performance/PanWorkloadPage.vue'
import DeptWorkloadPage from '@/views/performance/DeptWorkloadPage.vue'
import QaPanel from '@/views/qa/QaPanel.vue'

import ReviewCenter from '@/views/dispute/ReviewCenter.vue'
import DisputeDashboard from '@/views/dispute/DisputeDashboard.vue'
import DisputeCases from '@/views/dispute/DisputeCases.vue'
import DisputeCaseDetail from '@/views/dispute/DisputeCaseDetail.vue'
import DisputeReviewPanel from '@/views/dispute/DisputeReviewPanel.vue'

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    // --- 独立页面（不套后台框架） ---
    { path: '/login', component: Login, meta: { public: true } },
    { path: '/change-password', component: ChangePassword, meta: { passwordChange: true } },
    // ⚠️ FS-2：飞书免登 OAuth 回调页。
    //    必须 `public: true` —— 用户此刻**还没有本系统 token**
    //    （token 是回调页里用 code 换出来的），走全局守卫会被拦回 /login，
    //    形成「回调 → 被踢去登录 → 回调永不发生」的死循环。
    { path: '/feishu/callback', component: FeishuCallback, meta: { public: true } },

    // --- 后台框架页面 ---
    withAppShell('/', NoAccess),
    withAppShell('/no-access', NoAccess),
    withAppShell('/messages', MessageCenter),
    withAppShell('/employee/review-center', ReviewCenter),
    withAppShell('/dispute/review-center', ReviewCenter),
    withAppShell('/profile', UserProfile),

    // --- 领导工作台 ---
    withAppShell('/leader/workbench', LeaderWorkbench, { permission: 'leader:workbench:view' }),
    withAppShell('/leader/weekly-report', WeeklyReport, { permission: 'weekly-report:submit' }),
    // ★ 周报汇总（2026-12-10）：HR / 主管共用，路径不带 /leader/ 前缀
    withAppShell('/weekly-report-summary', WeeklyReportOverview, { permission: 'weekly-report:summary:view' }),
    withAppShell('/leader/employees/:ownerId/work', LeaderEmployeeWork, { permission: 'leader:workbench:view' }),
    withAppShell('/leader/my-month-plans', EmployeeMonthPlanList, { permission: 'leader:workbench:view' }),
    withAppShell('/leader/my-month-plans/new/edit', EmployeeMonthPlanEdit, { permission: 'leader:workbench:view' }),
    withAppShell('/leader/my-month-plans/:id/edit', EmployeeMonthPlanEdit, { permission: 'leader:workbench:view' }),
    withAppShell('/leader/my-month-plans/:id/ai', EmployeeMonthPlanAiWorkspace, { permission: 'leader:workbench:view' }),
    { path: '/leader/my-month-plans/:id', redirect: '/leader/my-month-plans' },
    withAppShell('/leader/my-week-plans', EmployeeWeekPlanList, { permission: 'leader:workbench:view' }),
    withAppShell('/leader/my-week-plans/new/edit', EmployeeWeekPlanEdit, { permission: 'leader:workbench:view' }),
    withAppShell('/leader/my-week-plans/:id/edit', EmployeeWeekPlanEdit, { permission: 'leader:workbench:view' }),
    withAppShell('/leader/my-week-plans/:id', EmployeeWeekPlanDetail, { permission: 'leader:workbench:view' }),
    withAppShell('/leader/my-day-plans', EmployeeDayPlanList, { permission: 'leader:workbench:view' }),
    withAppShell('/leader/my-day-plans/edit', EmployeeDayPlanEdit, { permission: 'leader:workbench:view' }),
    {
      path: '/leader/results/submit',
      redirect: (to) => resolveLegacyResultPath('/leader/results/submit', to.query),
      meta: { permission: 'leader:workbench:view' },
    },
    withAppShell('/leader/results/workspace/:type/:planId', EmployeeResultPackageWorkspace, { permission: 'leader:workbench:view' }),
    withAppShell('/leader/results/archive/:type/:resultId', EmployeeResultArchiveDetail, { permission: 'leader:workbench:view' }),
    withAppShell('/leader/results', EmployeeResultCenter, { permission: 'leader:workbench:view' }),
    withAppShell('/leader/month-plan-approval', MonthPlanApproval, { permission: 'leader:month-approval:view' }),
    withAppShell('/leader/daily-review', DailyReview, { permission: 'leader:daily-review:view' }),
    withAppShell('/leader/week-plan-approval', WeekPlanApproval, { permission: 'leader:workbench:view' }),
    {
      path: '/leader/week-result-approval',
      redirect: (to) => resolveLegacyResultPath('/leader/week-result-approval', to.query),
      meta: { permission: 'leader:result-suggest:view' },
    },
    withAppShell('/leader/result-suggest', ResultSuggest, { permission: 'leader:result-suggest:view' }),
    withAppShell('/leader/plan-adjust', PlanAdjust, { permission: 'leader:plan-adjust:view' }),
    withAppShell('/leader/team-ledger', TeamLedger, { permission: 'leader:team-ledger:view' }),
    withAppShell('/leader/ai-month-context', AiMonthPlanContext, { permission: 'leader:workbench:view' }),
    withAppShell('/leader/knowledge', LeaderKnowledge, { permission: 'leader:workbench:view' }),

    // --- 部门管理 ---
    withAppShell('/department/dashboard', DepartmentDashboard, { permission: 'department:dashboard:view' }),
    withAppShell('/department/employees/:ownerId/work', LeaderEmployeeWork, { permission: 'department:dashboard:view' }),
    withAppShell('/department/plan-approval', MonthPlanApproval, { permission: 'department:month-approval:view' }),
    withAppShell('/department/week-plan-approval', WeekPlanApproval, { permission: 'department:month-approval:view' }),
    withAppShell('/department/week-result-approval', WeekResultApproval, { permission: 'department:result-confirm:view' }),
    withAppShell('/department/daily-review', DailyReview, { permission: 'department:dashboard:view' }),
    withAppShell('/department/result-confirm', ResultConfirm, { permission: 'department:result-confirm:view' }),
    withAppShell('/department/todo', Todo, { permission: 'department:todo:view' }),
    withAppShell('/department/template', DeliverableTemplate, { permission: 'department:template:view' }),
    withAppShell('/department/standard', AcceptanceStandard, { permission: 'department:standard:view' }),
    withAppShell('/department/score-rule', ScoreRule, { permission: 'department:score-rule:view' }),
    withAppShell('/department/department-ledger', DepartmentLedger, { permission: 'department:department-ledger:view' }),
    withAppShell('/department/export-tasks', ExportTasks, { permission: 'department:export-task:view' }),

    // --- 员工工作台 ---
    withAppShell('/employee/dashboard', EmployeeDashboard, { permission: 'dashboard:view' }, '/employee/workbench'),
    // ★ 员工周报（2026-12-10）：路径被飞书提醒卡片硬编码引用，不能改名
    withAppShell('/employee/weekly-reports', EmployeeWeeklyReports, { permission: 'weekly-report:employee:submit' }),
    { path: '/employee/month-detail', redirect: '/employee/month-plans' },
    { path: '/employee/month-plans/:id', redirect: '/employee/month-plans' },
    withAppShell('/employee/month-edit', EmployeeMonthPlanEdit, { permission: 'planning:month:view' }, ['/employee/month-plans/new/edit', '/employee/month-plans/:id/edit']),
    withAppShell('/employee/month-plans/:id/ai', EmployeeMonthPlanAiWorkspace, { permission: 'planning:month:view' }),
    withAppShell('/employee/daily-plan', EmployeeDayPlanEdit, { permission: 'planning:day:view' }, '/employee/day-plans/edit'),
    {
      path: '/employee/result-submit',
      alias: '/employee/results/submit',
      redirect: (to) => {
        const weekPlanId = Number(to.query.weekPlanId)
        if (Number.isInteger(weekPlanId) && weekPlanId > 0) {
          return { path: `/employee/results/workspace/WEEK/${weekPlanId}`, query: { month: to.query.weekMonth, taskId: to.query.weekPlanItemId } }
        }
        const monthPlanId = Number(to.query.monthPlanId)
        if (Number.isInteger(monthPlanId) && monthPlanId > 0) {
          return { path: `/employee/results/workspace/MONTH/${monthPlanId}`, query: { month: to.query.month, taskId: to.query.monthPlanItemId } }
        }
        return { path: '/employee/results', query: { view: 'workbench' } }
      },
      meta: { permission: 'planning:result:view' },
    },
    withAppShell('/employee/ledger', EmployeePerformanceEvidence, { permission: 'dashboard:view' }, '/employee/performance-evidence'),
    withAppShell('/employee/appeal', EmployeeAppeals, { permission: 'dashboard:view' }, '/employee/appeals'),
    withAppShell('/employee/month-plans', EmployeeMonthPlanList, { permission: 'planning:month:view' }, '/planning/month'),
    withAppShell('/employee/week-plans', EmployeeWeekPlanList, { permission: 'dashboard:view' }, '/planning/week'),
    withAppShell('/employee/week-plans/new/edit', EmployeeWeekPlanEdit, { permission: 'dashboard:view' }),
    withAppShell('/employee/week-plans/:id/edit', EmployeeWeekPlanEdit, { permission: 'dashboard:view' }),
    {
      path: '/employee/week-plans/:weekPlanId/items/:itemId/results/submit',
      redirect: (to) => ({
        path: '/employee/results/submit',
        query: { planType: 'WEEK', weekPlanId: String(to.params.weekPlanId), weekPlanItemId: String(to.params.itemId) },
      }),
      meta: { permission: 'dashboard:view' },
    },
    withAppShell('/employee/week-plans/:id', EmployeeWeekPlanDetail, { permission: 'dashboard:view' }),
    withAppShell('/employee/day-plans', EmployeeDayPlanList, { permission: 'planning:day:view' }, '/planning/day'),
    withAppShell('/employee/results/workspace/:type/:planId', EmployeeResultPackageWorkspace, { permission: 'planning:result:view' }),
    withAppShell('/employee/results/archive/:type/:resultId', EmployeeResultArchiveDetail, { permission: 'planning:result:view' }),
    withAppShell('/employee/results', EmployeeResultCenter, { permission: 'planning:result:view' }, '/planning/result'),

    withAppShell('/system/performance-schemes', SchemeManagement, { permission: 'performance:schemes:manage' }),
    withAppShell('/department/performance-schemes', SchemeManagement, { permission: 'performance:schemes:view' }),

    withAppShell('/performance/scheme-filling', SchemeFilling, { permission: 'performance:dashboard:view' }),
    // --- 绩效 ---
    withAppShell('/performance', PerformanceDashboard, { permission: 'performance:dashboard:view' }, '/performance/dashboard'),
    withAppShell('/performance/self-reviews', EmployeeSelfReview, { permission: 'performance:self-review:view' }),
    withAppShell('/performance/manager-reviews', ManagerReview, { permission: 'performance:manager-review:view' }),

    // --- ★ BP-2：网盘剪辑工作量 ---
    // ⚠️ **员工页与主管页是同一个路由**，靠权限位区分内容 ——
    //    员工进来看到「我的工作量 + 填报 + 提异议」，
    //    主管进来看到「按人汇总 + 待裁定工单」。
    //    ⇒ 页面内部按权限切换组件，避免两套路由两套菜单。
    //
    // ⚠️⚠️ **2026-11-24：这里曾经重复挂 alias `/performance/dashboard`**（BUG）
    //    `/performance/dashboard` 已经是上面 `/performance` 那条的 alias，
    //    两条路由抢同一个 alias ⇒ **谁先注册谁生效**
    //    ⇒ 一旦有人调整路由顺序，绩效工作台就会渲染成「剪辑工作量」页，
    //       或反过来（用户看到的「点一下跳到另一个页面」）。
    //    ⇒ 这里**不再挂 alias**：`/performance/dashboard` 仍由 `/performance` 提供。
    withAppShell('/performance/pan-workload', PanWorkloadPage, { permission: 'pan:workload:view' }),

    // --- ★ 部门工作量（2026-11-25）---
    // ⚠️ **与剪辑工作量是两个独立板块**（`dept_workload` / `pan_workload`）
    // ⇒ 侧边栏菜单由**后端下发的 moduleMenus** 决定谁能看到哪个
    // ⇒ 这里只是**路由挂载**（后端说谁能进，前端才渲染得出来）。
    //
    // ⚠️ **权限串与剪辑板块共用**（`pan:workload:view`）
    // ⇒ 两者是同一套填报机制，区别只在「哪个部门开通」+「填什么指标」。
    withAppShell('/performance/dept-workload', DeptWorkloadPage, { permission: 'pan:workload:view' }),

    // --- 问答 ---
    // ⚠️ 全角色可见：问答的数据范围由**后端**按权限收敛
    //    （`/v1/qa/tasks` 只返回有权问答的任务），
    //    前端权限位只负责「谁能打开这个页面」。
    withAppShell('/qa', QaPanel, { permission: 'performance:dashboard:view' }),

    // --- 系统管理 ---
    withAppShell('/system/dashboard', SystemDashboard, { permission: 'system:dashboard:view' }, '/dashboard'),
    // ★ 2026-12-21：HR 业务菜单扩展（今日待办 / 统计分析 / 人事日历 / 学历资质 / 薪酬绩效 / 行政事务）
    withAppShell('/system/todo', TodayTodo, { permission: 'system:dashboard:view' }),
    withAppShell('/system/analytics/dashboard', HrAnalytics, {
      permission: 'system:dashboard:view', analyticsView: 'dashboard',
    }),
    withAppShell('/system/analytics/constellations', HrAnalytics, {
      permission: 'system:dashboard:view', analyticsView: 'constellations',
    }),
    withAppShell('/system/analytics/personality', PersonalityTest, {
      permission: 'system:hr-ledger:view',
    }),
    withAppShell('/system/analytics/departments', HrAnalytics, {
      permission: 'system:dashboard:view', analyticsView: 'departments',
    }),
    withAppShell('/system/analytics/employment-status', HrAnalytics, {
      permission: 'system:dashboard:view', analyticsView: 'employment-status',
    }),
    withAppShell('/system/hr-calendar', HrModulePlaceholder, {
      permission: 'system:dashboard:view',
      pageTitle: '人事日历', pageEyebrow: 'HR CALENDAR',
      pageDescription: '展示员工入职、转正、生日、合同到期等人事节点。',
      pageActionLabel: '查看考勤管理', pageActionPath: '/system/attendance-management',
    }),
    withAppShell('/system/education/records', HrModulePlaceholder, {
      permission: 'system:dashboard:view',
      pageTitle: '学历档案', pageEyebrow: 'EDUCATION & QUALIFICATION',
      pageDescription: '集中维护员工学历、学位与资质证书档案。',
    }),
    withAppShell('/system/education/ocr', HrModulePlaceholder, {
      permission: 'system:dashboard:view',
      pageTitle: '学历智能识别', pageEyebrow: 'EDUCATION & QUALIFICATION',
      pageDescription: '上传学历证书图片，智能识别并提取学历信息。',
    }),
    withAppShell('/system/education/verification', HrModulePlaceholder, {
      permission: 'system:dashboard:view',
      pageTitle: '学历验证', pageEyebrow: 'EDUCATION & QUALIFICATION',
      pageDescription: '对员工学历证书信息进行核验与结果记录。',
    }),
    withAppShell('/system/compensation/salary', HrModulePlaceholder, {
      permission: 'system:dashboard:view',
      pageTitle: '薪酬管理', pageEyebrow: 'COMPENSATION',
      pageDescription: '薪酬核算、薪资发放与调薪记录管理。',
    }),
    withAppShell('/system/performance-management', PerformanceManagement, { permission: 'system:dashboard:view' }),
    withAppShell('/system/okr', HrModulePlaceholder, {
      permission: 'system:dashboard:view',
      pageTitle: 'OKR', pageEyebrow: 'OKR',
      pageDescription: '目标（Objectives）与关键结果（Key Results）管理。',
    }),
    withAppShell('/system/approval-center', ApprovalCenter, { permission: 'system:dashboard:view' }),
    withAppShell('/system/social-insurance', HrModulePlaceholder, {
      permission: 'system:dashboard:view',
      pageTitle: '社保公积金', pageEyebrow: 'SOCIAL INSURANCE',
      pageDescription: '员工社保、公积金缴纳基数与缴纳记录管理。',
    }),
    withAppShell('/system/employee-register', EmployeeRegister, { permission: 'system:employee:register' }),
    withAppShell('/system/employees', EmployeeManagement, { permission: 'system:employee:view' }, '/system/users'),
    withAppShell('/system/employee-transfers', EmployeeTransfers, { permission: 'system:employee:view' }),
    withAppShell('/system/employee-offboarding', EmployeeOffboarding, { permission: 'system:employee:view' }),
    withAppShell('/system/orgs', OrgManagement, { permission: 'system:org:view' }),
    // ⚠️ **「角色管理」/「权限管理」已下线**（2026-11-26）——
    //    路由保留（老链接不 404），但指向「已下线说明页」。
    //    菜单入口已移除 ⇒ 用户不会主动点进来。
    withAppShell('/system/roles', RetiredRoleManagement, { permission: 'system:role:view' }),
    withAppShell('/system/permissions', RetiredRoleManagement, { permission: 'system:permission:view' }),
    // ★ 部门功能板块隔离（2026-11-21）—— 管理「哪个部门有哪些业务板块」
    // ⚠️ 用 `system:department-module:manage` —— HR 专属动作位
    withAppShell('/system/department-modules', DepartmentModules, { permission: 'system:department-module:manage' }),
    // ★ 周报维度设置（2026-12-09）：管理员配置各部门主管的汇报指标
    // ★ 员工周报模板（2026-12-10）：部门负责人也可进入，但只能维护本部门员工模板
    withAppShell('/system/weekly-report-settings', WeeklyReportSettings, {
      permissions: ['system:weekly-report:manage', 'weekly-report:employee-template:manage'],
    }),
    withAppShell('/system/workday-rules', WorkdayRules, { permission: 'system:workday:view' }),
    withAppShell('/system/week-plan-standard-supplements', RetiredWeekPlanSupplement, { permission: 'system:week-standard:view' }),
    withAppShell('/system/audits', AuditLog, { permission: 'system:audit:view' }),
    withAppShell('/system/ai', AiManagement, { permission: 'system:dashboard:view' }),
    withAppShell('/system/performance-analytics', PerformanceAnalytics, { permission: 'system:dashboard:view' }),
    withAppShell('/system/knowledge', EnterpriseKnowledge, { permission: 'system:knowledge:view' }),
    withAppShell('/system/feishu-sync', FeishuSyncManagement, { permission: 'system:feishu-sync:manage' }),
    withAppShell('/system/attendance-sync', AttendanceSyncManagement, { permission: 'system:feishu-sync:manage' }),
    // ★ 2026-12-17：考勤管理独立板块 —— 仅人事部 / 系统管理员可访问
    withAppShell('/system/attendance-management', AttendanceManagement, { permission: 'system:attendance-management:view' }),
    // ★ 2027-01-02：考勤设置（人事部管理员在工作台配置现月休/默认工时/免排班部门）
    withAppShell('/system/attendance-settings', AttendanceSettings, { permission: 'system:attendance-management:view' }),
    // ★ 2026-12-21：增员需求（HR / 管理员审批端）
    withAppShell('/system/headcount-requests', HeadcountRequests, { permission: 'system:headcount-request:view' }),
    // ★ 2026-12-21：人事台账（飞书多维表格同步展示，仅 HR / 管理员）
    withAppShell('/system/hr-ledger', HrLedger, { permission: 'system:hr-ledger:view' }),
    withAppShell('/system/pan-verification', PanVerificationManagement, { permission: 'system:pan-verification:manage' }),

    // --- 争议处理 ---
    withAppShell('/dispute/dashboard', DisputeDashboard, { permission: 'dispute:dashboard:view' }),
    withAppShell('/dispute/cases', DisputeCases, { permission: 'dispute:case:view' }),
    withAppShell('/dispute/cases/:id', DisputeCaseDetail, { permission: 'dispute:case:view' }),
    withAppShell('/dispute/cases/:id/review-panel', DisputeReviewPanel, { permission: 'dispute:case:view' }),
  ],
})

router.beforeEach(async (to) => {
  if (to.meta.public) return true
  const token = localStorage.getItem('planning_access_token')
  if (!token) return { path: '/login', query: { redirect: to.fullPath } }
  const authStore = useAuthStore(pinia)
  if (!authStore.user) {
    try { await authStore.loadMe() }
    catch { return { path: '/login', query: { redirect: to.fullPath } } }
  }
  if (authStore.user?.forceChangePassword && to.path !== '/change-password') return '/change-password'
  const permissions = authStore.user?.permissions || []
  const home = defaultWorkspacePath(permissions)
  if (!authStore.user?.forceChangePassword && to.path === '/change-password') return home || '/no-access'
  if (to.path === '/') return home || '/no-access'
  if (to.path === '/no-access') return home || true
  const requiredPermissions = to.meta.permissions?.length
    ? to.meta.permissions
    : typeof to.meta.permission === 'string'
      ? to.meta.permission
      : undefined
  if (!hasAnyPermission(permissions, requiredPermissions)) {
    ElMessage.warning('当前账号无权访问该页面')
    return home || '/no-access'
  }
  // ⚠️⚠️ **部门板块守卫**（2026-11-21）
  //
  // 用户投诉：「别的部门为什么会有剪辑板块？」
  // ⇒ 菜单隐藏只是**表象** —— 用户仍可直接敲 URL 访问
  // ⇒ 这里拦一道，后端 ``_require_pan_module`` 再拦一道
  // ⇒ **两层都拦**，才算真的隔离。
  //
  // ⚠️ 为什么放在权限检查**之后**：没权限的人看到的应该是「无权访问」，
  //    而不是「你的部门没开通这个板块」—— 后者会误导用户。
  const modules = authStore.user?.modules || []
  // ⚠️ **2026-11-24** —— 板块子模块的路径不再写死在 ``workspaces.ts`` 里
  //   ⇒ 守卫要靠后端下发的 ``moduleMenus`` 才知道「这个路径属于哪个板块」
  const moduleMenus = authStore.user?.moduleMenus || []
  if (!canAccessPath(to.path, permissions, modules, moduleMenus)) {
    ElMessage.warning('当前部门未开通该功能板块')
    return home || '/no-access'
  }
  return true
})

export default router
