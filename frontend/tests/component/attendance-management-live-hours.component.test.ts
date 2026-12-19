import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

const { fetchDashboard } = vi.hoisted(() => ({
  fetchDashboard: vi.fn(),
}))

vi.mock('@/api/attendance', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/attendance')>()
  return {
    ...actual,
    fetchAttendanceManagementDashboard: (...args: unknown[]) => fetchDashboard(...args),
  }
})

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {} }),
}))

import AttendanceManagement from '../../src/views/system/AttendanceManagement.vue'

const NOW = new Date(2026, 11, 19, 12, 0, 0)
const nowSec = Math.floor(NOW.getTime() / 1000)

const baseRecord = {
  id: 'r1',
  employee_id: 'e1',
  employee_name: '刘胜',
  department_id: 'd1',
  department_name: '抖店小组',
  work_date: '2026-12-19',
  shift_seq: 1,
  task_shift_type: 1,
  shift_time: '10:03-19:03',
  check_in_result: 'Normal',
  check_out_result: 'Todo',
  check_in_time: nowSec - 7200,
  check_out_time: null,
  check_in_location: null,
  check_out_location: null,
  is_field: false,
  anomaly_types: [],
  work_hours: 0,
  status: '待打下班卡',
}

function dashboard() {
  return {
    date: '2026-12-19',
    disclaimer: '考勤数据只作参考，不参与算分',
    departments: [
      { id: 'd1', name: '抖店小组' },
      { id: 'd2', name: '广州分部' },
      { id: 'd3', name: '客服部' },
    ],
    summary: {
      expected_count: 3,
      actual_count: 2,
      attendance_rate: 0.67,
      absence_rate: 0,
      late_count: 0,
      early_leave_count: 0,
      absent_count: 0,
      missing_punch_count: 0,
      total_work_hours: 8,
      leave_count: 0,
      rest_day_count: 0,
      personal_leave_count: 0,
      annual_leave_count: 0,
    },
    department_hours: [
      { department_id: 'd1', department_name: '抖店小组', total_hours: 0, employee_count: 1 },
      { department_id: 'd2', department_name: '广州分部', total_hours: 8, employee_count: 1 },
      { department_id: 'd3', department_name: '客服部', total_hours: 0, employee_count: 1 },
    ],
    department_late_stats: [],
    department_attendance_stats: [],
    abnormal_employees: [],
    work_hours_ranking: [
      {
        employee_id: 'e2',
        employee_name: '张叶',
        department_id: 'd2',
        department_name: '广州分部',
        work_hours: 8,
      },
    ],
    drilldowns: {},
    records: [
      baseRecord,
      {
        ...baseRecord,
        id: 'r2',
        employee_id: 'e2',
        employee_name: '张叶',
        department_id: 'd2',
        department_name: '广州分部',
        status: '正常',
        check_out_result: 'Normal',
        check_in_time: nowSec - 30000,
        check_out_time: nowSec - 1200,
        work_hours: 8,
      },
      {
        ...baseRecord,
        id: 'r3',
        employee_id: 'e3',
        employee_name: '葛鸿飞',
        department_id: 'd3',
        department_name: '客服部',
        work_date: '2026-12-18',
        check_in_time: nowSec - 86400 - 7200,
        status: '待打下班卡',
      },
    ],
  }
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] })
  vi.setSystemTime(NOW)
  fetchDashboard.mockReset()
  fetchDashboard.mockResolvedValue(dashboard())
})

afterEach(() => {
  vi.useRealTimers()
  document.body.innerHTML = ''
})

describe('考勤管理实时工时', () => {
  test('当日只打上班卡的记录按当前时间计算工时并每 30 秒刷新，历史日期不变', async () => {
    const wrapper = mount(AttendanceManagement, { attachTo: document.body })
    await flushPromises()
    await nextTick()
    await nextTick()

    const detailTable = () => wrapper.find('.detail-table')
    expect(detailTable().text()).toContain('2.00h')
    expect(detailTable().text()).toContain('8.00h')
    expect(detailTable().text()).toContain('0.00h')
    expect(wrapper.text()).toContain('合计 10.0h')
    expect(wrapper.find('.rank-list').text()).toContain('2.0h')
    expect(wrapper.find('.detail-table [title^="进行中"]').exists()).toBe(true)

    vi.advanceTimersByTime(30 * 60 * 1000)
    await nextTick()

    expect(detailTable().text()).toContain('2.50h')
    expect(wrapper.text()).toContain('合计 10.5h')
    expect(wrapper.find('.rank-list').text()).toContain('2.5h')
    const yesterdayRow = wrapper
      .findAll('.detail-table .el-table__body tbody tr')
      .find((row) => row.text().includes('葛鸿飞'))
    expect(yesterdayRow?.text()).toContain('0.00h')

    wrapper.unmount()
  })
})
