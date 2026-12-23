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
  check_in_time: 1797645780,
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
    departments: [{ id: 'd1', name: '抖店小组' }],
    summary: {
      expected_count: 3,
      actual_count: 3,
      attendance_rate: 1,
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
    department_hours: [],
    department_late_stats: [],
    department_attendance_stats: [],
    abnormal_employees: [],
    work_hours_ranking: [],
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
        work_hours: 8,
      },
      {
        ...baseRecord,
        id: 'r3',
        employee_id: 'e3',
        employee_name: '葛鸿飞',
        department_id: 'd3',
        department_name: '客服部',
        status: '休息',
        shift_time: null,
        work_hours: 0,
      },
    ],
  }
}

function detailRows(wrapper: ReturnType<typeof mount>) {
  return wrapper.findAll('.detail-table .el-table__body tbody tr')
}

async function toggleFilterOption(label: string, ...optionTexts: string[]) {
  const trigger = document.querySelector<HTMLButtonElement>(
    `button[aria-label="筛选${label}"]`,
  )
  expect(trigger).toBeTruthy()
  trigger!.click()
  await nextTick()
  await nextTick()
  for (const optionText of optionTexts) {
    const options = Array.from(document.body.querySelectorAll('.header-filter-checkbox'))
    const target = options.find((el) => el.textContent?.trim() === optionText)
    expect(target).toBeTruthy()
    target!.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click()
    await nextTick()
    await nextTick()
  }
}

beforeEach(() => {
  fetchDashboard.mockReset()
  fetchDashboard.mockResolvedValue(dashboard())
})

afterEach(() => {
  document.body.innerHTML = ''
})

describe('考勤明细表头下拉筛选', () => {
  test('按部门筛选后只保留匹配记录并显示筛选后条数，清除后恢复全部', async () => {
    const wrapper = mount(AttendanceManagement, { attachTo: document.body })
    await flushPromises()
    await nextTick()

    expect(detailRows(wrapper).length).toBe(3)
    expect(wrapper.text()).toContain('共 3 条')

    await toggleFilterOption('部门', '抖店小组')

    expect(detailRows(wrapper).length).toBe(1)
    expect(wrapper.find('.detail-table').text()).toContain('刘胜')
    expect(wrapper.find('.detail-table').text()).not.toContain('张叶')
    expect(wrapper.text()).toContain('共 3 条（筛选后 1 条）')

    const clearButton = wrapper
      .findAll('button')
      .find((btn) => btn.text().includes('清除筛选'))
    expect(clearButton).toBeTruthy()
    await clearButton!.trigger('click')
    await nextTick()
    expect(detailRows(wrapper).length).toBe(3)
    expect(wrapper.text()).not.toContain('筛选后')

    wrapper.unmount()
  })

  test('不同列筛选为同时生效（AND），单列多选为并集（OR）', async () => {
    const wrapper = mount(AttendanceManagement, { attachTo: document.body })
    await flushPromises()
    await nextTick()

    await toggleFilterOption('部门', '抖店小组', '广州分部')
    expect(detailRows(wrapper).length).toBe(2)

    await toggleFilterOption('状态', '待打下班卡')
    expect(detailRows(wrapper).length).toBe(1)
    expect(wrapper.find('.detail-table').text()).toContain('刘胜')
    expect(wrapper.find('.detail-table').text()).not.toContain('张叶')

    wrapper.unmount()
  })

  test('原始结果显示中文，并可按中文结果筛选', async () => {
    const wrapper = mount(AttendanceManagement, { attachTo: document.body })
    await flushPromises()
    await nextTick()

    const tableText = wrapper.find('.detail-table').text()
    expect(tableText).toContain('正常 / 待打卡')
    expect(tableText).toContain('正常 / 正常')
    expect(tableText).not.toContain('Normal')
    expect(tableText).not.toContain('Todo')

    await toggleFilterOption('原始结果', '正常 / 待打卡')
    expect(detailRows(wrapper).length).toBe(1)
    expect(wrapper.find('.detail-table').text()).toContain('刘胜')

    wrapper.unmount()
  })
})
