import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

function readSource(relativePath: string): string {
  return readFileSync(fileURLToPath(new URL(relativePath, import.meta.url)), 'utf8')
}

const apiSource = readSource('../src/api/attendance.ts')
const viewSource = readSource('../src/views/system/AttendanceSettings.vue')

test('考勤设置页支持部门/员工休息制度（含大小周）配置', () => {
  assert.match(apiSource, /interface AttendanceRestRule[\s\S]*?restMode: 'weekly' \| 'alternating' \| 'schedule' \| 'fixed'/)
  assert.match(apiSource, /saveAttendanceRestRule[\s\S]*?\/attendance\/settings\/rest-rules/)
  assert.match(apiSource, /deleteAttendanceRestRule[\s\S]*?\/attendance\/settings\/rest-rules\/\$\{ruleId\}/)
  assert.match(viewSource, /部门 \/ 个人休息制度（大小周等）/)
  assert.match(viewSource, /value="alternating"/)
  assert.match(viewSource, /基准日期所在周是/)
  assert.match(viewSource, /大周休息日/)
  assert.match(viewSource, /小周休息日/)
  assert.match(viewSource, /saveAttendanceRestRule\(/)
  assert.match(viewSource, /deleteAttendanceRestRule\(/)
})

test('休息制度支持按岗位配置与无休/固定天数快捷选项', () => {
  assert.match(apiSource, /scopeType: 'department' \| 'position' \| 'employee'/)
  assert.match(viewSource, /<el-radio value="position">岗位<\/el-radio>/)
  assert.match(viewSource, /选择岗位（员工档案里的岗位）/)
  assert.match(viewSource, /positionOptions/)
  assert.match(viewSource, /无休（0 天）/)
  assert.match(viewSource, /员工 &gt; 岗位 &gt; 所在部门/)
})
