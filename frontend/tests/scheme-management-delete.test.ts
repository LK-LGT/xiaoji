import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const root = (path: string) => fileURLToPath(new URL(`../${path}`, import.meta.url))
const read = (path: string) => readFileSync(root(path), 'utf8')

const page = read('src/views/performance/SchemeManagement.vue')
const api = read('src/api/schemes.ts')

test('考核方案列表仅对草稿版本显示删除按钮', () => {
  assert.match(
    page,
    /v-if="options\.can_manage && row\.status === 'draft'" link type="danger" @click="run\(\(\) => removeDraft\(row\)\)">删除<\/el-button>/,
  )
})

test('删除草稿需二次确认并携带版本修订号调用删除接口', () => {
  assert.match(page, /await ElMessageBox\.confirm\(`确认删除草稿/)
  assert.match(page, /const result = await deleteScheme\(v\.id, v\.revision\)/)
  assert.match(page, /ElMessage\.success\(result\.scheme_deleted \? '草稿已删除' : '草稿版本已删除'\)/)
})

test('删除接口使用 DELETE 并传递 revision 参数', () => {
  assert.match(
    api,
    /export const deleteScheme = \(id: string, revision: number\) => http\.delete<unknown, \{ id: string; scheme_deleted: boolean \}>\(`\$\{root\}\/scheme-versions\/\$\{id\}`, \{ params: \{ revision \} \}\)/,
  )
})
