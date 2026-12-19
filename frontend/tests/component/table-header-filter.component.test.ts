import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { afterEach, describe, expect, test } from 'vitest'
import TableHeaderFilter from '../../src/components/TableHeaderFilter.vue'

const mounted: ReturnType<typeof mount>[] = []

function mountFilter(modelValue: string[] | null = null) {
  const wrapper = mount(TableHeaderFilter, {
    props: {
      label: '部门',
      options: ['客服部', '剪辑组', '运营部'],
      modelValue,
    },
    attachTo: document.body,
  })
  mounted.push(wrapper)
  return wrapper
}

async function openPanel(wrapper: ReturnType<typeof mount>) {
  await wrapper.find('.header-filter-trigger').trigger('click')
  await nextTick()
  await nextTick()
  return document.body.querySelector('.header-filter-panel') as HTMLElement
}

afterEach(() => {
  while (mounted.length) mounted.pop()?.unmount()
  document.body.innerHTML = ''
})

describe('TableHeaderFilter 表头下拉筛选', () => {
  test('点击表头打开下拉面板，未筛选时选项均未勾选且无激活态', async () => {
    const wrapper = mountFilter(null)
    const panel = await openPanel(wrapper)
    expect(panel).toBeTruthy()
    expect(panel.textContent).toContain('筛选 · 部门')
    expect(panel.textContent).toContain('全部 3 项')
    const inputs = panel.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')
    expect(inputs.length).toBe(3)
    expect(Array.from(inputs).every((input) => input.checked)).toBe(false)
    expect(wrapper.find('.header-filter-trigger').classes()).not.toContain('is-active')
  })

  test('勾选某一项后仅保留选中选项（可多选）', async () => {
    const wrapper = mountFilter(null)
    const panel = await openPanel(wrapper)
    const inputs = panel.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')
    inputs[1].click()
    await nextTick()
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([['剪辑组']])
    await wrapper.setProps({ modelValue: ['剪辑组'] })
    await nextTick()
    const refreshed = panel.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')
    refreshed[2].click()
    await nextTick()
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([['剪辑组', '运营部']])
  })

  test('已筛选时显示选中项，取消最后一项恢复全部，恢复全部按钮清空筛选', async () => {
    const wrapper = mountFilter(['客服部'])
    const panel = await openPanel(wrapper)
    expect(panel.textContent).toContain('已选 1 项')
    expect(wrapper.find('.header-filter-trigger').classes()).toContain('is-active')
    const inputs = panel.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')
    expect(inputs[0].checked).toBe(true)
    expect(inputs[1].checked).toBe(false)
    inputs[0].click()
    await nextTick()
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([null])

    const reset = Array.from(panel.querySelectorAll('button')).find((btn) =>
      btn.textContent?.includes('恢复全部'),
    )
    expect(reset).toBeTruthy()
    reset!.click()
    await nextTick()
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([null])
  })

  test('选项较多时提供搜索框并按关键字过滤选项', async () => {
    const options = Array.from({ length: 10 }, (_, i) => `岗位${i + 1}`)
    const wrapper = mount(TableHeaderFilter, {
      props: { label: '员工', options, modelValue: null },
      attachTo: document.body,
    })
    mounted.push(wrapper)
    const panel = await openPanel(wrapper)
    const search = panel.querySelector<HTMLInputElement>('input[placeholder="搜索选项"]')
    expect(search).toBeTruthy()
    search!.value = '岗位1'
    search!.dispatchEvent(new Event('input'))
    await nextTick()
    const labels = Array.from(panel.querySelectorAll('.header-filter-option-text')).map(
      (el) => el.textContent,
    )
    expect(labels).toEqual(['岗位1', '岗位10'])
  })
})
