import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

function readSource(relativePath: string): string {
  return readFileSync(fileURLToPath(new URL(relativePath, import.meta.url)), 'utf8')
}

const apiSource = readSource('../src/api/personality.ts')
const viewSource = readSource('../src/views/system/PersonalityTest.vue')
const routerSource = readSource('../src/router/index.ts')
const workspacesSource = readSource('../src/navigation/workspaces.ts')
const breadcrumbsSource = readSource('../src/navigation/breadcrumbs.ts')

test('性格测试页面接入工作台：星座分布下方入口 + 管理接口', () => {
  assert.match(apiSource, /\/personality\/admin/)
  assert.match(apiSource, /fetchPersonalityPositions/)
  assert.match(apiSource, /createPersonalityPosition/)
  assert.match(apiSource, /togglePersonalityPosition/)
  assert.match(apiSource, /fetchPersonalitySubmissions/)
  assert.match(apiSource, /deletePersonalitySubmission/)
  assert.match(apiSource, /retryPersonalityOutbox/)
  assert.match(apiSource, /fetchPersonalityQrBlob/)
  assert.match(apiSource, /exportPersonalitySubmissionsCsv/)

  assert.match(viewSource, /四色性格测试（招聘版）/)
  assert.match(viewSource, /新建岗位码/)
  assert.match(viewSource, /下载二维码/)
  assert.match(viewSource, /导出 CSV/)
  assert.match(viewSource, /重试推送/)
  assert.match(viewSource, /openReport/)
  assert.match(viewSource, /el-drawer/)
  assert.match(viewSource, /<iframe :src="reportUrl"/)
  assert.doesNotMatch(viewSource, /window\.open/)

  assert.match(routerSource, /withAppShell\('\/system\/analytics\/personality', PersonalityTest/)
  assert.match(
    workspacesSource,
    /\{ label: '星座分布'[^\n]*\},\s*\{ label: '性格测试', path: '\/system\/analytics\/personality'/,
  )
  assert.match(breadcrumbsSource, /'\/system\/analytics\/personality': '性格测试'/)
})
