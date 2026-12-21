import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const root = (path: string) => fileURLToPath(new URL(`../${path}`, import.meta.url))
const read = (path: string) => readFileSync(root(path), 'utf8')

const page = read('src/views/performance/SchemeManagement.vue')

test('指标类型下拉使用中文显示，提交值仍为英文枚举', () => {
  assert.match(
    page,
    /const metricTypes: Record<string, ?string> = \{\s*number: ?'数值',\s*percentage: ?'百分比',\s*currency: ?'金额',\s*count: ?'计数',\s*narrative: ?'文字描述',\s*rating: ?'等级评级',?\s*\}/,
  )
  assert.match(
    page,
    /<el-option v-for="\(label, t\) in metricTypes" :key="t" :label="label" :value="t" \/>/,
  )
})

test('填报字段的阶段和类型下拉使用中文显示', () => {
  assert.match(
    page,
    /const fieldStages: Record<string, ?string> = \{\s*plan: ?'计划阶段',\s*result: ?'成果填报',\s*self_review: ?'员工自评',\s*manager_review: ?'主管评价',?\s*\}/,
  )
  assert.match(
    page,
    /const fieldTypes: Record<string, ?string> = \{\s*text: ?'单行文本',\s*textarea: ?'多行文本',\s*number: ?'数字',\s*attachment: ?'附件',?\s*\}/,
  )
  assert.match(
    page,
    /<el-option v-for="\(label, s\) in fieldStages" :key="s" :label="label" :value="s" \/>/,
  )
  assert.match(
    page,
    /<el-option v-for="\(label, t\) in fieldTypes" :key="t" :label="label" :value="t" \/>/,
  )
})

test('页面不再把指标类型和字段枚举原样显示给用户', () => {
  assert.doesNotMatch(page, /v-for="t in \['number', 'percentage', 'currency', 'count', 'narrative', 'rating'\]"[^>]*:label="t"/)
  assert.doesNotMatch(page, /v-for="s in \['plan','result','self_review','manager_review'\]"[^>]*:label="s"/)
  assert.doesNotMatch(page, /v-for="t in \['text','textarea','number','attachment'\]"[^>]*:label="t"/)
})
