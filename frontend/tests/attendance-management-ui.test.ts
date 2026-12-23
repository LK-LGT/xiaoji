import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const view = readFileSync(
  fileURLToPath(
    new URL('../src/views/system/AttendanceManagement.vue', import.meta.url),
  ),
  'utf8',
)
const api = readFileSync(
  fileURLToPath(new URL('../src/api/attendance.ts', import.meta.url)),
  'utf8',
)
const router = readFileSync(
  fileURLToPath(new URL('../src/router/index.ts', import.meta.url)),
  'utf8',
)
const workspaces = readFileSync(
  fileURLToPath(new URL('../src/navigation/workspaces.ts', import.meta.url)),
  'utf8',
)

test('菜单新增「考勤管理」，与飞书同步 / 考勤同步同级且使用独立权限位', () => {
  assert.match(workspaces, /label: '考勤管理'/)
  assert.match(workspaces, /path: '\/system\/attendance-management'/)
  assert.match(workspaces, /permission: 'system:attendance-management:view'/)
})

test('路由挂载考勤管理页并做权限守卫', () => {
  assert.match(router, /AttendanceManagement/)
  assert.match(router, /\/system\/attendance-management/)
  assert.match(router, /system:attendance-management:view/)
})

test('前端 API 对接考勤管理看板接口', () => {
  assert.match(api, /'\/attendance\/management\/dashboard'/)
  assert.match(api, /export (async )?function fetchAttendanceManagementDashboard/)
})

test('看板包含顶部统计、指标卡片、两类图表、筛选与明细', () => {
  assert.match(view, /应出勤人数/)
  assert.match(view, /实际出勤人数/)
  assert.match(view, /出勤率/)
  assert.match(view, /迟到/)
  assert.match(view, /早退/)
  assert.match(view, /旷工/)
  assert.match(view, /缺卡/)
  assert.doesNotMatch(view, /各部门工时分布/)
  assert.match(view, /各部门迟到统计/)
  assert.match(view, /工时排行榜/)
  assert.match(view, /el-date-picker/)
  assert.match(view, /el-select/)
  assert.match(view, /el-table/)
  assert.match(view, /刷新/)
})

test('看板展示各部门出勤率 / 缺勤率以及异常员工清单', () => {
  assert.match(view, /缺勤率/)
  assert.match(view, /异常员工/)
  assert.match(view, /department_attendance_stats/)
  assert.match(view, /abnormal_employees/)
})

test('各部门出勤情况新增缺勤人数列，点击人数按部门下钻缺勤名单', () => {
  const tableBlock = view.slice(
    view.indexOf('各部门出勤情况'),
    view.indexOf('<!-- 图表'),
  )
  assert.match(tableBlock, /label="缺勤人数"/)
  assert.match(tableBlock, /row\.absent_count/)
  assert.match(tableBlock, /openDrilldown\('absence_rate', row\.department_name\)/)
  assert.match(view, /function openDrilldown\(metric: AttendanceDrilldownMetric, departmentName = ''\)/)
  assert.match(view, /drilldownDepartment\.value = departmentName/)
})

test('看板提供「同步并刷新」按钮，同步当前日期后重新加载数据', () => {
  assert.match(view, /同步并刷新/)
  assert.match(view, /triggerAttendanceSync/)
  assert.match(view, /syncAndRefresh/)
})

test('考勤明细列表新增「班次」列：显示 HH:MM-HH:MM，无排班显示「未排班」', () => {
  assert.match(view, /label="班次"/)
  assert.match(view, /row\.shift_time/)
  assert.match(view, /未排班/)
  // 列宽固定且足够完整显示 09:00-18:00，避免被截断
  const shiftCol = view.match(/<el-table-column label="班次"[^>]*>/)
  assert.ok(shiftCol, '应存在班次列')
  const width = shiftCol[0].match(/width="(\d+)"/)
  assert.ok(width && Number(width[1]) >= 100, '班次列宽应不少于 100px')
  // 班次列位于明细表（含「上班打卡」的表格）且排在部门列之后
  const detailTable = view.slice(view.indexOf('考勤明细记录'))
  assert.match(detailTable, /label="班次"/)
  assert.ok(detailTable.indexOf('label="班次"') > detailTable.indexOf('label="部门"'))
  assert.match(api, /shift_time:\s*string \| null/)
})

test('统计指标卡片全部可点击下钻，弹窗展示名单、搜索、部门筛选与导出', () => {
  // 9 张卡片均绑定 openDrilldown
  const metricBlock = view.slice(view.indexOf('<!-- 指标卡片 -->'), view.indexOf('<!-- 各部门出勤率'))
  const clicks = metricBlock.match(/@click="openDrilldown\('/g) ?? []
  assert.equal(clicks.length, 9, '9 张指标卡片应全部可点击')
  for (const key of [
    'attendance_rate',
    'absence_rate',
    'expected_count',
    'actual_count',
    'late_count',
    'early_leave_count',
    'absent_count',
    'missing_punch_count',
    'leave_count',
  ]) {
    assert.match(metricBlock, new RegExp(`openDrilldown\\('${key}'\\)`))
  }
  // 可点击视觉提示
  assert.match(view, /class="[^"]*clickable/)
  assert.match(view, /ArrowRight|TopRight/)
  // 抽屉与字段
  assert.match(view, /el-drawer/)
  assert.match(view, /drilldowns/)
  assert.match(view, /搜索姓名/)
  assert.match(view, /导出名单/)
  assert.match(view, /暂无相关记录/)
  for (const label of ['姓名', '部门', '岗位', '班次时间', '上班打卡', '下班打卡', '异常说明']) {
    assert.match(view, new RegExp(`label="${label}"`))
  }
  // 数量汇总（例如「迟到 1 人」）
  assert.match(view, /人/)
  // 类型定义
  assert.match(api, /drilldowns:/)
  assert.match(api, /AttendanceDrilldownRow/)
})

test('考勤状态按排班互斥展示：9 种状态配色与班次/原始结果文案', () => {
  for (const status of [
    '未排班',
    '休息',
    '休息日上班',
    '待打上班卡',
    '待打下班卡',
    '正常',
    '迟到',
    '早退',
    '缺卡',
    '旷工',
    '请假/免打卡',
  ]) {
    assert.match(view, new RegExp(status.replace('/', '\\/')))
  }
  assert.match(view, /statusTagType/)
  assert.match(view, /statusTagClass/)
  assert.match(view, /'待打上班卡'\s*\|\|\s*status === '待打下班卡'|status === '待打上班卡'|status === '待打下班卡'/)
  assert.match(view, /\.status-tag\.status-pending/)
  assert.match(view, /\.status-tag\.status-late/)
  assert.match(view, /--el-tag-bg-color/)
  assert.match(view, /function shiftDisplay/)
  assert.match(view, /function shiftIsMuted/)
  assert.match(view, /function rawResultDisplay/)
  assert.match(view, /const RAW_RESULT_LABELS/)
  for (const label of ['正常', '迟到', '严重迟到', '早退', '缺卡', '待打卡', '免打卡']) {
    assert.match(view, new RegExp(label))
  }
  assert.match(view, /row\.status === '未排班' \|\| row\.status === '休息'\) return '—'/)
  assert.match(view, /return row\.shift_time \|\| '—'/)
})


test('顶部新增「当日休假」卡片：三类名单下钻、人数联动与空态', () => {
  const metricBlock = view.slice(view.indexOf('<!-- 指标卡片 -->'), view.indexOf('<!-- 各部门出勤率'))
  assert.match(metricBlock, /当日休假/)
  assert.match(metricBlock, /openDrilldown\('leave_count'\)/)
  assert.match(metricBlock, /summary\.leave_count/)
  assert.match(metricBlock, /summary\.rest_day_count/)
  assert.match(metricBlock, /summary\.personal_leave_count/)
  assert.match(metricBlock, /summary\.annual_leave_count/)

  // 抽屉标题/汇总展示「当日休假 X 人」及三类分布
  assert.match(view, /当日休假.*人/)
  assert.match(view, /休息日/)
  assert.match(view, /事假/)
  assert.match(view, /年假/)
  assert.match(view, /isLeaveDrilldown/)

  // 休假名单字段与空态
  assert.match(view, /label="休假类型"/)
  assert.match(view, /label="休假时间"/)
  assert.match(view, /row\.leave_type/)
  assert.match(view, /row\.leave_time/)
  assert.match(view, /暂无当日休假记录/)

  // CSV 导出包含休假类型与休假时间
  assert.match(view, /'姓名', '部门', '岗位', '休假类型', '休假时间'/)

  // API 类型定义
  assert.match(api, /leave_count: number/)
  assert.match(api, /rest_day_count: number/)
  assert.match(api, /personal_leave_count: number/)
  assert.match(api, /annual_leave_count: number/)
  assert.match(api, /\| 'leave_count'/)
  assert.match(api, /leave_type\?: string/)
  assert.match(api, /leave_time\?: string/)
})

test('看板提供部门考勤规则配置入口并对接规则接口', () => {
  assert.match(api, /export async function fetchAttendanceRules/)
  assert.match(api, /export async function saveAttendanceRules/)
  assert.match(api, /'\/attendance\/rules'/)
  assert.match(view, /考勤规则/)
  assert.match(view, /openRules/)
  assert.match(view, /submitRules/)
  assert.match(view, /leader_exempt/)
  assert.match(view, /late_buffer/)
  assert.match(view, /flex_time/)
  assert.match(view, /monthly_buffer/)
  assert.match(view, /hours_only/)
})

test('无排班数据时看板展示回退旧口径提示', () => {
  assert.match(api, /schedule_fallback: boolean/)
  assert.match(api, /schedule_fallback_notice: string \| null/)
  assert.match(view, /dashboard\?\.schedule_fallback/)
  assert.match(view, /排班数据尚未同步/)
  assert.match(view, /schedule_fallback_notice/)
})

test('考勤通知链接直达明细，员工端提示补卡 / 异常申诉入口', () => {
  const employeeView = readFileSync(
    fileURLToPath(new URL('../src/views/employee/EmployeeDashboard.vue', import.meta.url)),
    'utf8',
  )
  const panel = readFileSync(
    fileURLToPath(
      new URL('../src/views/employee/components/AttendanceRecordsPanel.vue', import.meta.url),
    ),
    'utf8',
  )
  assert.match(employeeView, /route\.query\.section === 'attendance'/)
  assert.match(employeeView, /attendance-records-panel/)
  assert.match(panel, /route\.query\.start/)
  assert.match(panel, /route\.query\.end/)
  assert.match(panel, /补卡 YYYY-MM-DD/)
  assert.match(panel, /考勤异议 YYYY-MM-DD/)
  assert.match(view, /route\.query\.date/)
  assert.match(view, /attendance-detail-section/)
  assert.match(view, /route\.query\.detail === '1'/)
})

test('考勤规则支持全局岗位免打卡（主播不要求打卡）', () => {
  assert.match(api, /positions\?: string\[\]/)
  assert.match(view, /免打卡岗位/)
  assert.match(view, /setExemptPositions/)
  assert.match(view, /config\.positions/)
})

test('考勤明细表头支持下拉多选筛选并联动条数与清除', () => {
  const detailTable = view.slice(
    view.indexOf('考勤明细记录'),
    view.indexOf('指标卡片下钻名单抽屉'),
  )
  assert.match(view, /import TableHeaderFilter from '@\/components\/TableHeaderFilter\.vue'/)
  assert.match(detailTable, /:data="filteredRecords"/)
  assert.match(detailTable, /没有符合筛选条件的记录/)
  assert.match(detailTable, /筛选后 \{\{ filteredRecords\.length \}\} 条/)
  assert.match(detailTable, /clearRecordFilters/)
  assert.match(detailTable, /清除筛选/)
  const filterHeaders = detailTable.match(/<TableHeaderFilter/g) ?? []
  assert.equal(filterHeaders.length, 9, '明细表 9 列均应配置表头下拉筛选')
  for (const label of ['日期', '员工', '部门', '班次', '上班打卡', '下班打卡', '工时', '状态', '原始结果']) {
    assert.match(detailTable, new RegExp(`label="${label}"`))
  }
  for (const key of [
    'work_date',
    'employee_name',
    'department_name',
    'shift',
    'check_in',
    'check_out',
    'work_hours',
    'status',
    'raw_result',
  ]) {
    assert.match(detailTable, new RegExp(`recordFilters\\.${key}`))
    assert.match(detailTable, new RegExp(`recordFilterOptions\\.${key}`))
  }
})

test('考勤明细筛选切换日期或部门时重置筛选条件', () => {
  assert.match(view, /@change="onQueryChange"/)
  assert.match(view, /function onQueryChange\(\) \{\s*clearRecordFilters\(\)\s*loadDashboard\(\)/)
})

test('当日待打下班卡记录的工时按当前时间实时计算并定时刷新', () => {
  assert.match(view, /LIVE_TICK_MS = 30_000/)
  assert.match(view, /liveHourStats/)
  assert.match(view, /setInterval\(\(\) => \{\s*nowMs\.value = Date\.now\(\)\s*\}, LIVE_TICK_MS\)/)
  assert.match(view, /onBeforeUnmount\(\(\) => \{\s*if \(liveTimer\) \{\s*clearInterval\(liveTimer\)/)
  assert.match(view, /进行中：按上班打卡时间至当前时间实时计算/)
})
