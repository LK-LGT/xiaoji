import { WORKSPACES } from './workspaces.ts'

export interface BreadcrumbRouteLike {
  path: string
  query?: Record<string, unknown>
}

export interface BreadcrumbItem {
  title: string
  path?: string
}

export interface BreadcrumbNavigation {
  title: string
  breadcrumbs: BreadcrumbItem[]
  parentPath?: string
}

interface NavigationNode {
  title: string
  path: string
  parentPath?: string
}

const ROOT_NODES: Record<string, NavigationNode> = {
  '/system/dashboard': { title: '工作台首页', path: '/system/dashboard' },
  '/department/dashboard': { title: '部门工作台', path: '/department/dashboard' },
  '/leader/workbench': { title: '直属领导工作台', path: '/leader/workbench' },
  '/employee/dashboard': { title: '员工工作台', path: '/employee/dashboard' },
  '/dispute/dashboard': { title: '裁决工作台', path: '/dispute/dashboard' },
}

/**
 * ⚠️ **工作区首页的显示名**（2026-11-24）。
 *
 * 板块子模块的面包屑第一级是「当前工作区首页」
 * ⇒ 需要一个「路径 → 中文名」的映射。
 *
 * ⚠️ **为什么不复用 ``ROOT_NODES``**
 * ``ROOT_NODES`` 里的 title 是「管理工作台」这种**页面**名，
 * 而面包屑这里想表达的是「**系统管理端**」这种**工作区**名
 * ⇒ 用户诉求：「HR 在自己工作区就能直接看到，不用切」
 * ⇒ 面包屑要让他一眼看出自己还在原来的工作区里。
 *
 * ⚠️ **为什么不另写一份映射表**
 * ``WORKSPACES`` 才是工作区名的**唯一事实源**
 * ⇒ 这里直接从它派生，避免两处改名不同步。
 */
const WORKSPACE_HOME_TITLES: Record<string, string> = Object.fromEntries(
  WORKSPACES.map((workspace) => [workspace.homePath, workspace.title]),
)

function workspaceTitleForPath(homePath: string): string | undefined {
  return WORKSPACE_HOME_TITLES[homePath]
}

const SECTION_TITLES: Record<string, string> = {
  '/system/todo': '今日待办',
  '/system/analytics/dashboard': '数据看板',
  '/system/analytics/constellations': '星座分布',
  '/system/analytics/personality': '性格测试',
  '/system/analytics/departments': '部门人数分布',
  '/system/analytics/employment-status': '在职状态统计',
  '/system/hr-calendar': '人事日历',
  '/system/education/records': '学历档案',
  '/system/education/ocr': '学历智能识别',
  '/system/education/verification': '学历验证',
  '/system/compensation/salary': '薪酬管理',
  '/system/performance-management': '绩效管理',
  '/system/performance-schemes': '考核方案管理',
  '/system/performance-analytics': '绩效分析',
  '/system/okr': 'OKR',
  '/system/approval-center': '审批中心',
  '/system/social-insurance': '社保公积金',
  '/system/employee-register': '入职办理',
  '/system/employees': '员工花名册',
  '/system/headcount-requests': '增员需求',
  '/system/hr-ledger': '人事台账',
  '/system/employee-transfers': '转正/调岗',
  '/system/employee-offboarding': '离职管理',
  '/system/attendance-management': '考勤管理',
  '/system/attendance-settings': '考勤设置',
  '/system/attendance-sync': '考勤同步',
  '/system/feishu-sync': '飞书同步',
  '/system/weekly-report-settings': '周报维度设置',
  '/system/department-modules': '部门功能板块',
  '/system/pan-verification': '网盘校验',
  '/weekly-report-summary': '周报汇总',
  '/system/orgs': '部门/项目组',
  // ⚠️ **「角色管理」/「权限管理」已下线**（2026-11-26）——
  //    路由保留但指向「已下线说明页」⇒ 面包屑也该说清楚，
  //    否则用户会以为进了一个真能用的功能页。
  '/system/roles': '角色与权限（已下线）',
  '/system/permissions': '角色与权限（已下线）',
  '/system/workday-rules': '工作日规则',
  '/system/audits': '审计日志',
  '/system/ai': 'AI 配置',
  '/system/knowledge': '企业知识',
  '/department/plan-approval': '月计划审批',
  '/department/week-plan-approval': '周计划审批',
  '/department/week-result-approval': '周成果审批',
  '/department/daily-review': '日计划点评',
  '/department/result-confirm': '成果审批与查看',
  '/department/todo': '通知待办',
  '/department/template': '交付物模板',
  '/department/standard': '验收标准',
  '/department/score-rule': '参考分规则',
  '/department/department-ledger': '部门台账',
  '/department/export-tasks': '导出任务',
  '/leader/my-month-plans': '我的月计划',
  '/leader/my-week-plans': '我的周计划',
  '/leader/my-day-plans': '我的日计划',
  '/leader/results': '我的成果',
  '/leader/month-plan-approval': '月计划审批',
  '/leader/week-plan-approval': '周计划审批',
  '/leader/daily-review': '日计划点评',
  '/leader/result-suggest': '员工成果',
  '/leader/plan-adjust': '计划调整',
  '/leader/team-ledger': '下属台账',
  '/leader/ai-month-context': '本月计划要求',
  '/leader/knowledge': '文档入库',
  '/employee/month-plans': '月计划',
  '/employee/week-plans': '周计划',
  '/employee/day-plans': '日计划',
  '/employee/results': '成果管理',
  '/employee/weekly-reports': '周报',
  '/employee/performance-evidence': '绩效依据',
  '/employee/appeals': '申诉记录',
  '/dispute/cases': '争议案件',
  '/qa': '绩效问答',
}

const WORKSPACE_HOME_BY_PREFIX: ReadonlyArray<readonly [string, string]> = [
  ['/system', '/system/dashboard'],
  ['/department', '/department/dashboard'],
  ['/leader', '/leader/workbench'],
  ['/employee', '/employee/dashboard'],
  ['/dispute', '/dispute/dashboard'],
  // ⚠️ 顺序有意义：`/qa` 必须排在 `/performance` **之前**吗？—— 不需要，
  //    两者前缀互不包含。但 `/qa` 归属「绩效管理」工作区，
  //    所以它的面包屑上级应该是绩效管理工作台。
  ['/qa', '/performance/dashboard'],
]

const EXACT_NODES: Record<string, NavigationNode> = {
  ...ROOT_NODES,
  ...Object.fromEntries(Object.entries(SECTION_TITLES).map(([path, title]) => [
    path,
    { title, path, parentPath: workspaceHomeForPath(path) },
  ])),
  '/employee/results/submit': {
    title: '成果提交',
    path: '/employee/results/submit',
    parentPath: '/employee/results',
  },
  '/leader/results/submit': {
    title: '成果提交',
    path: '/leader/results/submit',
    parentPath: '/leader/results',
  },
  '/no-access': { title: '暂无工作台权限', path: '/no-access' },
}

const EXACT_ALIASES: Record<string, string> = {
  '/dashboard': '/system/dashboard',
  '/system/users': '/system/employees',
  '/employee/workbench': '/employee/dashboard',
  '/planning/month': '/employee/month-plans',
  '/planning/week': '/employee/week-plans',
  '/planning/day': '/employee/day-plans',
  '/planning/result': '/employee/results',
  '/employee/month-detail': '/employee/month-plans',
  '/employee/result-submit': '/employee/results/submit',
  '/employee/ledger': '/employee/performance-evidence',
  '/employee/appeal': '/employee/appeals',
}

function workspaceHomeForPath(path: string) {
  return WORKSPACE_HOME_BY_PREFIX.find(([prefix]) => path === prefix || path.startsWith(`${prefix}/`))?.[1]
}

function firstQueryValue(value: unknown) {
  if (Array.isArray(value)) return value[0]
  return value
}

function positiveId(value: unknown) {
  const candidate = firstQueryValue(value)
  return typeof candidate === 'string' && /^\d+$/.test(candidate) ? candidate : undefined
}

function dynamicNode(path: string, query: Record<string, unknown> = {}): NavigationNode | undefined {
  if (path === '/employee/results/submit' && firstQueryValue(query.planType) === 'WEEK') {
    const weekPlanId = positiveId(query.weekPlanId)
    if (weekPlanId) {
      return { title: '成果提交', path, parentPath: `/employee/week-plans/${weekPlanId}` }
    }
  }

  let resultMatch = path.match(/^\/(employee|leader)\/results\/workspace\/(MONTH|WEEK)\/\d+$/)
  if (resultMatch) {
    return { title: '成果填写', path, parentPath: `/${resultMatch[1]}/results` }
  }

  resultMatch = path.match(/^\/(employee|leader)\/results\/archive\/(MONTH|WEEK)\/\d+$/)
  if (resultMatch) {
    return { title: '成果档案详情', path, parentPath: `/${resultMatch[1]}/results` }
  }

  let match = path.match(/^\/(employee\/month-plans|leader\/my-month-plans)\/new\/edit$/)
  if (match) {
    const basePath = `/${match[1]}`
    return { title: '新建月计划', path, parentPath: basePath }
  }

  match = path.match(/^\/(employee\/month-plans|leader\/my-month-plans)\/(\d+)\/ai$/)
  if (match) {
    return { title: '月计划 AI 助手', path, parentPath: `/${match[1]}/${match[2]}/edit` }
  }

  match = path.match(/^\/(employee\/month-plans|leader\/my-month-plans)\/new\/ai$/)
  if (match) {
    return { title: '月计划 AI 助手', path, parentPath: `/${match[1]}/new/edit` }
  }

  match = path.match(/^\/(employee\/month-plans|leader\/my-month-plans)\/(\d+)\/edit$/)
  if (match) {
    return { title: '月计划编制', path, parentPath: `/${match[1]}` }
  }

  match = path.match(/^\/(employee\/month-plans|leader\/my-month-plans)\/(\d+)$/)
  if (match) {
    return { title: '月计划详情', path, parentPath: `/${match[1]}` }
  }

  match = path.match(/^\/(employee\/week-plans|leader\/my-week-plans)\/new\/edit$/)
  if (match) {
    return { title: '新建周计划', path, parentPath: `/${match[1]}` }
  }

  match = path.match(/^\/(employee\/week-plans|leader\/my-week-plans)\/(\d+)\/edit$/)
  if (match) {
    return { title: '周计划编制', path, parentPath: `/${match[1]}/${match[2]}` }
  }

  match = path.match(/^\/(employee\/week-plans|leader\/my-week-plans)\/(\d+)$/)
  if (match) {
    return { title: '周计划详情', path, parentPath: `/${match[1]}` }
  }

  match = path.match(/^\/dispute\/cases\/(\d+)\/review-panel$/)
  if (match) {
    return { title: '案件评审', path, parentPath: `/dispute/cases/${match[1]}` }
  }

  match = path.match(/^\/dispute\/cases\/(\d+)$/)
  if (match) {
    return { title: '案件详情', path, parentPath: '/dispute/cases' }
  }

  match = path.match(/^\/(leader|department)\/employees\/[^/]+\/work$/)
  if (match) {
    const parentPath = match[1] === 'leader' ? '/leader/team-ledger' : '/department/department-ledger'
    return { title: '员工工作记录', path, parentPath }
  }

  if (path === '/employee/month-edit') {
    return { title: '月计划编制', path, parentPath: '/employee/month-plans' }
  }

  if (path === '/employee/daily-plan' || path === '/employee/day-plans/edit') {
    return { title: '日计划编制', path, parentPath: '/employee/day-plans' }
  }

  if (path === '/leader/my-day-plans/edit') {
    return { title: '日计划编制', path, parentPath: '/leader/my-day-plans' }
  }

  return undefined
}

/**
 * ⚠️ **板块子模块的面包屑**（2026-11-24）。
 *
 * ⚠️ **为什么需要**
 * 板块子模块的路径由**后端**下发（``moduleMenus``），
 * 前端写死的 ``SECTION_TITLES`` 里没有它们
 * ⇒ 以前只能落到兜底的「成果计划」，层级完全看不出来。
 *
 * ⚠️ **面包屑长什么样**
 *   工作区首页 / 板块名 / 子模块名
 *   例：系统管理端 / 剪辑工作量 / 剪辑工作量
 */
export interface ModuleBreadcrumbGroup {
  label: string
  children: Array<{ path: string; label: string }>
}

/**
 * 找出当前路径命中的**板块子模块**。
 *
 * @returns ``{ groupLabel, itemLabel }``，没命中返回 ``undefined``
 */
export function findModuleSubmodule(
  path: string,
  moduleMenus: readonly ModuleBreadcrumbGroup[] = [],
): { groupLabel: string; itemLabel: string } | undefined {
  for (const group of moduleMenus) {
    for (const item of group.children ?? []) {
      if (!item.path) continue
      if (path === item.path || path.startsWith(`${item.path}/`)) {
        return { groupLabel: group.label, itemLabel: item.label }
      }
    }
  }
  return undefined
}

function resolveNode(path: string, query?: Record<string, unknown>, workspaceHome?: string) {
  const canonicalPath = EXACT_ALIASES[path] || path
  const resolved = dynamicNode(canonicalPath, query) || EXACT_NODES[canonicalPath]
  if (resolved) return resolved

  if ((canonicalPath === '/messages' || canonicalPath === '/profile') && workspaceHome) {
    return {
      title: canonicalPath === '/messages' ? '消息中心' : '用户中心',
      path: canonicalPath,
      parentPath: workspaceHome,
    }
  }

  return undefined
}

export function resolveBreadcrumbNavigation(
  route: BreadcrumbRouteLike,
  workspaceHome?: string,
  moduleMenus: readonly ModuleBreadcrumbGroup[] = [],
): BreadcrumbNavigation {
  /**
   * ⚠️ **板块子模块优先**（2026-11-24）。
   *
   * 子模块的路径由后端下发 ⇒ 写死的 ``SECTION_TITLES`` 里没有
   * ⇒ 不先处理的话会落到兜底的「成果计划」，层级完全看不出来。
   *
   * ⚠️ **面包屑结构**：工作区首页 / 板块名 / 子模块名
   *   - 「工作区首页」和「板块名」都**不是页面** ⇒ 不能给 ``path``
   *     ⇒ 只有「子模块名」是当前页（不给 path）。
   */
  const moduleHit = findModuleSubmodule(route.path, moduleMenus)
  if (moduleHit) {
    const crumbs: BreadcrumbItem[] = []
    if (workspaceHome) {
      const homeTitle = workspaceTitleForPath(workspaceHome) ?? '首页'
      crumbs.push({ title: homeTitle, path: workspaceHome })
    }
    // ⚠️ 板块名与子模块名同名时（如「剪辑工作量」板块下的「剪辑工作量」子模块）
    //    不重复显示两遍。
    if (moduleHit.groupLabel !== moduleHit.itemLabel) {
      crumbs.push({ title: moduleHit.groupLabel })
    }
    crumbs.push({ title: moduleHit.itemLabel })

    return {
      title: moduleHit.itemLabel,
      breadcrumbs: crumbs,
      parentPath: crumbs.length > 1 ? crumbs[crumbs.length - 2].path : undefined,
    }
  }

  const currentNode = resolveNode(route.path, route.query, workspaceHome)
  if (!currentNode) {
    return { title: '喜又人力资源智能体', breadcrumbs: [{ title: '喜又人力资源智能体' }] }
  }

  const chain: NavigationNode[] = []
  const visited = new Set<string>()
  let node: NavigationNode | undefined = currentNode

  while (node && chain.length < 12 && !visited.has(node.path)) {
    chain.push(node)
    visited.add(node.path)
    node = node.parentPath ? resolveNode(node.parentPath, undefined, workspaceHome) : undefined
  }

  const ordered = chain.reverse()
  const breadcrumbs = ordered.map<BreadcrumbItem>((item, index) => ({
    title: item.title,
    ...(index < ordered.length - 1 ? { path: item.path } : {}),
  }))
  const parentPath = breadcrumbs.length > 1 ? breadcrumbs[breadcrumbs.length - 2].path : undefined

  return { title: currentNode.title, breadcrumbs, parentPath }
}
