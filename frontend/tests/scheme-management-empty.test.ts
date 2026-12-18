import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const root = (path: string) => fileURLToPath(new URL(`../${path}`, import.meta.url))
const read = (path: string) => readFileSync(root(path), 'utf8')

const page = read('src/views/performance/SchemeManagement.vue')

test('考核方案页空列表只显示正常空态提示，不额外抛错', () => {
  assert.match(page, /versions = ref<SchemeVersion\[\]>\(\[\]\)/)
  assert.match(page, /empty-text="暂无方案，请由HR导入或新建"/)
  assert.match(page, /v-if="error"/)
})

test('页面加载同时调用方案选项与方案列表接口', () => {
  assert.match(page, /Promise\.all\(\[schemeOptions\(\),listSchemes\(\)\]\)/)
})
