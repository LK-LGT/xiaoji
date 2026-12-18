import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const root = (path: string) => fileURLToPath(new URL(`../${path}`, import.meta.url))
const read = (path: string) => readFileSync(root(path), 'utf8')

const http = read('src/api/http.ts')
const appShell = read('src/components/AppShell.vue')
const basePath = read('src/utils/basePath.ts')

test('整页跳转登录页必须带部署 base（支持 /perf/ 子路径）', () => {
  assert.doesNotMatch(http, /window\.location\.href\s*=\s*['"]\/login['"]/)
  assert.doesNotMatch(appShell, /window\.location\.replace\(['"]\/login['"]\)/)
  assert.match(http, /withBasePath\(['"]\/login['"]\)/)
  assert.match(appShell, /withBasePath\(['"]\/login['"]\)/)
})

test('withBasePath 按 BASE_URL 拼接并去掉重复斜杠', () => {
  assert.match(basePath, /import\.meta\.env\.BASE_URL/)
  assert.match(basePath, /export function withBasePath/)
  assert.match(basePath, /replace\(\/\^\\\/\+\//)
})
