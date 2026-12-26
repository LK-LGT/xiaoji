<template>
  <section class="page-panel attendance-management-page" v-loading="loading">
    <div class="page-header">
      <div>
        <span class="eyebrow">ATTENDANCE MANAGEMENT</span>
        <h1 class="page-title">考勤管理</h1>
        <p class="page-subtitle">
          对接已有考勤同步数据，自动汇总每日出勤情况与部门统计。仅人事部与系统管理员可见。
        </p>
      </div>
      <div class="toolbar">
        <el-date-picker
          v-model="selectedDate"
          type="date"
          value-format="YYYY-MM-DD"
          placeholder="选择日期"
          :clearable="false"
          style="width: 160px"
          @change="onQueryChange"
        />
        <el-select
          v-model="departmentId"
          placeholder="全部部门"
          clearable
          style="width: 180px"
          @change="onQueryChange"
        >
          <el-option
            v-for="dept in departments"
            :key="dept.id"
            :label="dept.name"
            :value="dept.id"
          />
        </el-select>
        <el-button :icon="Refresh" :loading="loading" @click="loadDashboard">刷新</el-button>
        <el-button
          type="primary"
          :icon="Refresh"
          :loading="syncing"
          @click="syncAndRefresh"
        >同步并刷新</el-button>
        <el-button :icon="Setting" @click="openRules">考勤规则</el-button>
      </div>
    </div>

    <el-alert
      v-if="error"
      type="error"
      show-icon
      :closable="false"
      title="考勤数据加载失败"
      :description="error"
    />

    <el-alert
      v-if="dashboard?.schedule_fallback"
      type="warning"
      show-icon
      :closable="false"
      title="排班数据尚未同步，部分员工暂按打卡记录口径统计"
      :description="dashboard.schedule_fallback_notice || '排班同步完成后自动切换为新规则口径。'"
    />

    <!-- 指标卡片 -->
    <div class="metric-grid">
      <div
        class="metric primary clickable"
        role="button"
        tabindex="0"
        @click="openDrilldown('attendance_rate')"
        @keydown.enter="openDrilldown('attendance_rate')"
      >
        <span class="metric-label">出勤率<el-icon class="metric-arrow"><ArrowRight /></el-icon></span>
        <strong>{{ rateText }}</strong>
        <small>实际出勤 / 应出勤</small>
      </div>
      <div
        class="metric danger clickable"
        role="button"
        tabindex="0"
        @click="openDrilldown('absence_rate')"
        @keydown.enter="openDrilldown('absence_rate')"
      >
        <span class="metric-label">缺勤率<el-icon class="metric-arrow"><ArrowRight /></el-icon></span>
        <strong>{{ absenceRateText }}</strong>
        <small>缺勤 / 应出勤（应出勤但无任何打卡）</small>
      </div>
      <div
        class="metric clickable"
        role="button"
        tabindex="0"
        @click="openDrilldown('expected_count')"
        @keydown.enter="openDrilldown('expected_count')"
      >
        <span class="metric-label">应出勤人数<el-icon class="metric-arrow"><ArrowRight /></el-icon></span>
        <strong>{{ summary.expected_count }}</strong>
        <small>当日有排班 / 非休息记录的在职员工</small>
      </div>
      <div
        class="metric success clickable"
        role="button"
        tabindex="0"
        @click="openDrilldown('actual_count')"
        @keydown.enter="openDrilldown('actual_count')"
      >
        <span class="metric-label">实际出勤人数<el-icon class="metric-arrow"><ArrowRight /></el-icon></span>
        <strong>{{ summary.actual_count }}</strong>
        <small>当日有实际打卡时间</small>
      </div>
      <div
        class="metric warning clickable"
        role="button"
        tabindex="0"
        @click="openDrilldown('late_count')"
        @keydown.enter="openDrilldown('late_count')"
      >
        <span class="metric-label">迟到<el-icon class="metric-arrow"><ArrowRight /></el-icon></span>
        <strong>{{ summary.late_count }}</strong>
        <small>沿用考勤同步异常归类</small>
      </div>
      <div
        class="metric warning clickable"
        role="button"
        tabindex="0"
        @click="openDrilldown('early_leave_count')"
        @keydown.enter="openDrilldown('early_leave_count')"
      >
        <span class="metric-label">早退<el-icon class="metric-arrow"><ArrowRight /></el-icon></span>
        <strong>{{ summary.early_leave_count }}</strong>
        <small>沿用考勤同步异常归类</small>
      </div>
      <div
        class="metric danger clickable"
        role="button"
        tabindex="0"
        @click="openDrilldown('absent_count')"
        @keydown.enter="openDrilldown('absent_count')"
      >
        <span class="metric-label">旷工<el-icon class="metric-arrow"><ArrowRight /></el-icon></span>
        <strong>{{ summary.absent_count }}</strong>
        <small>应出勤但上下班均无打卡</small>
      </div>
      <div
        class="metric danger clickable"
        role="button"
        tabindex="0"
        @click="openDrilldown('missing_punch_count')"
        @keydown.enter="openDrilldown('missing_punch_count')"
      >
        <span class="metric-label">缺卡<el-icon class="metric-arrow"><ArrowRight /></el-icon></span>
        <strong>{{ summary.missing_punch_count }}</strong>
        <small>缺少上班 / 下班打卡</small>
      </div>
      <div
        class="metric clickable"
        role="button"
        tabindex="0"
        aria-label="当日休假"
        @click="openDrilldown('leave_count')"
        @keydown.enter="openDrilldown('leave_count')"
      >
        <span class="metric-label">当日休假<el-icon class="metric-arrow"><ArrowRight /></el-icon></span>
        <strong>{{ summary.leave_count }}</strong>
        <small>休息日 {{ summary.rest_day_count }} · 事假 {{ summary.personal_leave_count }} · 年假 {{ summary.annual_leave_count }}</small>
      </div>
    </div>

    <!-- 各部门出勤率 / 缺勤率 + 异常员工清单 -->
    <div class="insight-grid mt16">
      <div class="section-card">
        <div class="section-header">
          <div>
            <h2>各部门出勤情况</h2>
            <p class="muted-text">按部门展示应出勤、实际出勤、缺勤人数、出勤率与缺勤率（缺勤 = 应出勤但无任何打卡，点击缺勤人数查看名单）</p>
          </div>
        </div>
        <el-table
          :data="departmentAttendanceStats"
          stripe
          class="mt16 mgmt-table"
          max-height="560"
          empty-text="当日暂无部门出勤数据"
        >
          <el-table-column prop="department_name" label="部门" min-width="110" show-overflow-tooltip />
          <el-table-column label="应出勤" width="72" align="right">
            <template #default="{ row }">{{ row.expected_count }}</template>
          </el-table-column>
          <el-table-column label="实际出勤" width="80" align="right">
            <template #default="{ row }">{{ row.actual_count }}</template>
          </el-table-column>
          <el-table-column label="缺勤人数" width="90" align="right">
            <template #default="{ row }">
              <button
                v-if="row.absent_count > 0"
                type="button"
                class="dept-absence-link"
                :title="`查看${row.department_name}缺勤名单`"
                @click="openDrilldown('absence_rate', row.department_name)"
              >{{ row.absent_count }}</button>
              <span v-else>0</span>
            </template>
          </el-table-column>
          <el-table-column label="出勤率" width="90" align="right">
            <template #default="{ row }">
              <span :class="rateClass(row.attendance_rate)">{{ formatRate(row.attendance_rate) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="缺勤率" width="90" align="right">
            <template #default="{ row }">
              <span :class="row.absence_rate > 0 ? 'rate-danger' : 'rate-ok'">
                {{ formatRate(row.absence_rate) }}
              </span>
            </template>
          </el-table-column>
          <el-table-column label="迟到" width="64" align="right">
            <template #default="{ row }">{{ row.late_count }}</template>
          </el-table-column>
          <el-table-column label="早退" width="64" align="right">
            <template #default="{ row }">{{ row.early_leave_count }}</template>
          </el-table-column>
          <el-table-column label="缺卡" width="64" align="right">
            <template #default="{ row }">{{ row.missing_punch_count }}</template>
          </el-table-column>
        </el-table>
      </div>

      <div class="section-card">
        <div class="section-header">
          <div>
            <h2>异常员工</h2>
            <p class="muted-text">当日存在迟到、早退、缺卡或旷工的员工，共 {{ abnormalEmployees.length }} 人</p>
          </div>
        </div>
        <el-table
          :data="abnormalEmployees"
          stripe
          class="mt16 mgmt-table"
          max-height="560"
          empty-text="当日无考勤异常员工"
        >
          <el-table-column prop="employee_name" label="员工" min-width="90" />
          <el-table-column prop="department_name" label="部门" min-width="110" show-overflow-tooltip />
          <el-table-column label="异常" width="140">
            <template #default="{ row }">
              <el-tag
                :type="statusTagType(row.status)"
                :class="['status-tag', statusTagClass(row.status)]"
              >{{ row.status }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="上班打卡" width="90">
            <template #default="{ row }">{{ formatTime(row.check_in_time) }}</template>
          </el-table-column>
          <el-table-column label="下班打卡" width="90">
            <template #default="{ row }">{{ formatTime(row.check_out_time) }}</template>
          </el-table-column>
          <el-table-column label="工时" width="76" align="right">
            <template #default="{ row }">
              <span :title="isLiveRow(row) ? '进行中：按上班打卡时间至当前时间实时计算' : undefined">
                {{ row.work_hours.toFixed(2) }}h
              </span>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </div>

    <!-- 图表：各部门迟到统计 / 工时排行榜 -->
    <div class="chart-grid mt16">
      <div class="section-card">
        <div class="section-header">
          <h2>各部门迟到统计</h2>
          <span class="muted-text">单位：人</span>
        </div>
        <div v-if="departmentLateStats.length" class="bar-list">
          <div v-for="row in departmentLateStats" :key="row.department_name" class="bar-row">
            <span class="bar-label">{{ row.department_name }}</span>
            <div class="bar-track">
              <div
                class="bar-fill late"
                :style="{ width: `${barWidth(row.late_count || 0, maxDepartmentLate)}%` }"
              />
            </div>
            <span class="bar-value">{{ row.late_count || 0 }} 人</span>
          </div>
        </div>
        <p v-else class="muted-text empty-tip">当日暂无部门迟到数据</p>
      </div>

      <div class="section-card">
        <div class="section-header">
          <h2>工时排行榜</h2>
          <span class="muted-text">单位：小时</span>
        </div>
        <div v-if="ranking.length" class="rank-list">
          <div v-for="(row, index) in ranking" :key="row.employee_id" class="rank-row">
            <span class="rank-index">{{ index + 1 }}</span>
            <div class="rank-main">
              <div class="rank-title">
                <strong>{{ row.employee_name }}</strong>
                <span class="muted-text">{{ row.department_name }}</span>
              </div>
              <div class="bar-track">
                <div
                  class="bar-fill rank"
                  :style="{ width: `${barWidth(row.work_hours, maxRankingHours)}%` }"
                />
              </div>
            </div>
            <span class="bar-value">{{ row.work_hours.toFixed(1) }}h</span>
          </div>
        </div>
        <p v-else class="muted-text empty-tip">当日暂无工时排行数据</p>
      </div>
    </div>

    <!-- 明细考勤记录列表 -->
    <div id="attendance-detail-section" class="section-card mt16">
      <div class="section-header">
        <div>
          <h2>考勤明细记录</h2>
          <p class="muted-text detail-summary">
            共 {{ records.length }} 条<template v-if="hasRecordFilters">（筛选后 {{ filteredRecords.length }} 条）</template>
            · {{ dashboard?.disclaimer || '考勤数据只作参考，不参与算分' }}
            <el-button
              v-if="hasRecordFilters"
              link
              type="primary"
              size="small"
              @click="clearRecordFilters"
            >清除筛选</el-button>
          </p>
        </div>
      </div>
      <el-table
        :data="filteredRecords"
        stripe
        size="small"
        class="mt16 detail-table"
        :empty-text="records.length ? '没有符合筛选条件的记录' : '当日暂无考勤记录'"
      >
        <el-table-column prop="work_date" width="110">
          <template #header>
            <TableHeaderFilter
              label="日期"
              :options="recordFilterOptions.work_date"
              v-model="recordFilters.work_date"
            />
          </template>
        </el-table-column>
        <el-table-column prop="employee_name" min-width="100">
          <template #header>
            <TableHeaderFilter
              label="员工"
              :options="recordFilterOptions.employee_name"
              v-model="recordFilters.employee_name"
            />
          </template>
        </el-table-column>
        <el-table-column prop="department_name" min-width="120">
          <template #header>
            <TableHeaderFilter
              label="部门"
              :options="recordFilterOptions.department_name"
              v-model="recordFilters.department_name"
            />
          </template>
        </el-table-column>
        <el-table-column label="班次" width="110">
          <template #header>
            <TableHeaderFilter
              label="班次"
              :options="recordFilterOptions.shift"
              v-model="recordFilters.shift"
            />
          </template>
          <template #default="{ row }">
            <span :class="{ 'muted-text': shiftIsMuted(row) }">{{ shiftDisplay(row) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="上班打卡" width="100">
          <template #header>
            <TableHeaderFilter
              label="上班打卡"
              :options="recordFilterOptions.check_in"
              v-model="recordFilters.check_in"
            />
          </template>
          <template #default="{ row }">{{ formatTime(row.check_in_time) }}</template>
        </el-table-column>
        <el-table-column label="下班打卡" width="100">
          <template #header>
            <TableHeaderFilter
              label="下班打卡"
              :options="recordFilterOptions.check_out"
              v-model="recordFilters.check_out"
            />
          </template>
          <template #default="{ row }">{{ formatTime(row.check_out_time) }}</template>
        </el-table-column>
        <el-table-column label="工时" width="90">
          <template #header>
            <TableHeaderFilter
              label="工时"
              :options="recordFilterOptions.work_hours"
              v-model="recordFilters.work_hours"
            />
          </template>
          <template #default="{ row }">
            <span :title="isLiveRow(row) ? '进行中：按上班打卡时间至当前时间实时计算' : undefined">
              {{ row.work_hours.toFixed(2) }}h
            </span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="144">
          <template #header>
            <TableHeaderFilter
              label="状态"
              :options="recordFilterOptions.status"
              v-model="recordFilters.status"
            />
          </template>
          <template #default="{ row }">
            <el-tag
              :type="statusTagType(row.status)"
              :class="['status-tag', statusTagClass(row.status)]"
              size="small"
            >{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="原始结果" min-width="160">
          <template #header>
            <TableHeaderFilter
              label="原始结果"
              :options="recordFilterOptions.raw_result"
              v-model="recordFilters.raw_result"
            />
          </template>
          <template #default="{ row }">
            {{ rawResultDisplay(row) }}
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 指标卡片下钻名单抽屉 -->
    <el-drawer
      v-model="drilldownVisible"
      :title="drilldownTitle"
      size="72%"
      destroy-on-close
    >
      <div class="drilldown-toolbar">
        <el-input
          v-model="drilldownKeyword"
          placeholder="搜索姓名"
          clearable
          :prefix-icon="Search"
          style="width: 200px"
        />
        <el-select
          v-model="drilldownDepartment"
          placeholder="全部部门"
          clearable
          style="width: 180px"
        >
          <el-option
            v-for="name in drilldownDepartments"
            :key="name"
            :label="name"
            :value="name"
          />
        </el-select>
        <span class="drilldown-summary">
          <template v-if="isLeaveDrilldown">
            当日休假 {{ summary.leave_count }} 人（休息日 {{ summary.rest_day_count }} 人 /
            事假 {{ summary.personal_leave_count }} 人 / 年假 {{ summary.annual_leave_count }} 人）
          </template>
          <template v-else>{{ drilldownMetricLabel }} {{ drilldownBaseRows.length }} 人</template>
          <template v-if="drilldownRows.length !== drilldownBaseRows.length">
            （筛选后 {{ drilldownRows.length }} 人）
          </template>
        </span>
        <el-button
          type="primary"
          plain
          :icon="Download"
          :disabled="!drilldownRows.length"
          @click="exportDrilldown"
        >导出名单</el-button>
      </div>
      <el-table
        :data="drilldownRows"
        stripe
        size="small"
        class="mt16 mgmt-table"
        :empty-text="drilldownEmptyText"
      >
        <el-table-column prop="employee_name" label="姓名" width="100" />
        <el-table-column prop="department_name" label="部门" min-width="120" show-overflow-tooltip />
        <el-table-column label="岗位" min-width="120" show-overflow-tooltip>
          <template #default="{ row }">{{ row.position || '-' }}</template>
        </el-table-column>
        <template v-if="isLeaveDrilldown">
          <el-table-column prop="leave_type" label="休假类型" width="120" />
          <el-table-column label="休假时间" width="140">
            <template #default="{ row }">{{ row.leave_time || '全天' }}</template>
          </el-table-column>
        </template>
        <template v-else>
          <el-table-column label="班次时间" width="120">
            <template #default="{ row }">
              <span v-if="row.shift_time">{{ row.shift_time }}</span>
              <span v-else class="muted-text">—</span>
            </template>
          </el-table-column>
          <el-table-column label="上班打卡" width="100">
            <template #default="{ row }">{{ formatTime(row.check_in_time) }}</template>
          </el-table-column>
          <el-table-column label="下班打卡" width="100">
            <template #default="{ row }">{{ formatTime(row.check_out_time) }}</template>
          </el-table-column>
          <el-table-column prop="anomaly_detail" label="异常说明" min-width="160" show-overflow-tooltip />
        </template>
      </el-table>
    </el-drawer>

    <!-- 多部门差异化考勤规则配置 -->
    <el-drawer v-model="rulesVisible" title="部门考勤规则" size="72%" destroy-on-close>
      <el-alert
        type="info"
        :closable="false"
        title="规则绑定到部门后对其全部下级部门生效；同一部门及其上下级不能重复绑定。修改保存后，看板、明细、异常名单、周期提醒与评分参考证据立即按新规则重算。"
      />
      <div v-if="rulesLoading" class="rules-loading">加载中…</div>
      <template v-else>
        <div v-for="(rule, idx) in ruleDraft" :key="idx" class="rule-card">
          <div class="rule-head">
            <el-input v-model="rule.rule_name" style="width: 220px" placeholder="规则名称" />
            <el-select v-model="rule.rule_type" style="width: 160px">
              <el-option
                v-for="opt in RULE_TYPE_OPTIONS"
                :key="opt.value"
                :label="opt.label"
                :value="opt.value"
              />
            </el-select>
            <el-switch v-model="rule.enabled" active-text="启用" />
            <el-button link type="danger" @click="ruleDraft.splice(idx, 1)">删除规则</el-button>
          </div>
          <div class="rule-config">
            <template v-if="rule.rule_type === 'flex_time' || rule.rule_type === 'fixed_time'">
              <label>上班 <el-input v-model="rule.config.start" style="width: 90px" placeholder="10:00" /></label>
              <label>下班 <el-input v-model="rule.config.end" style="width: 90px" placeholder="19:00" /></label>
            </template>
            <template v-if="rule.rule_type === 'flex_time'">
              <label>迟到宽限至 <el-input v-model="rule.config.late_grace_until" style="width: 90px" placeholder="10:30" /></label>
              <label>在岗分钟 <el-input v-model.number="rule.config.required_minutes" type="number" style="width: 90px" /></label>
            </template>
            <template v-if="rule.rule_type === 'shift_flex'">
              <label>早退月累计阈值(分钟)
                <el-input v-model.number="rule.config.early_buffer!.threshold_minutes" type="number" style="width: 80px" />
              </label>
              <label>岗位基准（每行 岗位=HH:MM-HH:MM，如 仓储主管=09:00-18:00）
                <el-input
                  v-model="rule.position_shifts_text"
                  type="textarea"
                  :rows="2"
                  placeholder="仓储主管=09:00-18:00"
                  style="width: 260px"
                />
              </label>
            </template>
            <label v-if="rule.rule_type !== 'hours_only' && rule.rule_type !== 'exempt'">
              <el-checkbox v-model="rule.use_late_buffer">迟到月度缓冲</el-checkbox>
            </label>
            <template v-if="rule.use_late_buffer && rule.rule_type !== 'hours_only' && rule.rule_type !== 'exempt'">
              <label>次数 <el-input v-model.number="rule.config.late_buffer!.max_count" type="number" style="width: 70px" /></label>
              <label>分钟 <el-input v-model.number="rule.config.late_buffer!.max_minutes" type="number" style="width: 70px" /></label>
            </template>
            <label v-if="rule.rule_type === 'flex_time'">
              <el-checkbox v-model="rule.use_leader_buffer">主管迟到月度缓冲</el-checkbox>
            </label>
            <template v-if="rule.use_leader_buffer && rule.rule_type === 'flex_time'">
              <label>次数 <el-input v-model.number="rule.config.leader_late_buffer!.max_count" type="number" style="width: 70px" /></label>
              <label>分钟 <el-input v-model.number="rule.config.leader_late_buffer!.max_minutes" type="number" style="width: 70px" /></label>
            </template>
            <label v-if="rule.rule_type === 'exempt'">
              免打卡岗位（全局，逗号分隔，留空表示免打卡整个绑定部门）
              <el-input
                :model-value="(rule.config.positions || []).join(', ')"
                placeholder="主播, 买手主管, 商务主管"
                style="width: 220px"
                @update:model-value="(value: string) => setExemptPositions(rule, value)"
              />
            </label>
          </div>
          <div class="rule-bindings">
            <div v-for="(binding, bi) in rule.departments" :key="bi" class="binding-row">
              <el-select
                v-model="binding.department_id"
                filterable
                placeholder="选择部门"
                style="width: 220px"
              >
                <el-option
                  v-for="dept in ruleDepartments"
                  :key="dept.id"
                  :label="dept.name"
                  :value="dept.id"
                />
              </el-select>
              <el-checkbox v-model="binding.leader_exempt">主管免打卡</el-checkbox>
              <el-button link type="danger" @click="rule.departments.splice(bi, 1)">移除</el-button>
            </div>
            <el-button size="small" @click="rule.departments.push({ department_id: '', leader_exempt: false })">
              + 绑定部门
            </el-button>
          </div>
        </div>
        <el-alert v-if="rulesError" type="error" :closable="false" :title="rulesError" />
        <div class="rules-footer">
          <el-button @click="addRule">+ 新增规则</el-button>
          <el-button type="primary" :loading="rulesSaving" @click="submitRules">保存规则</el-button>
        </div>
      </template>
    </el-drawer>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ArrowRight, Download, Refresh, Search, Setting } from '@element-plus/icons-vue'
import { useRoute } from 'vue-router'
import TableHeaderFilter from '@/components/TableHeaderFilter.vue'
import {
  fetchAttendanceManagementDashboard,
  fetchAttendanceRules,
  saveAttendanceRules,
  triggerAttendanceSync,
  type AttendanceAbnormalEmployee,
  type AttendanceDepartmentAttendanceStat,
  type AttendanceDepartmentStat,
  type AttendanceDepartmentRuleItem,
  type AttendanceDrilldownMetric,
  type AttendanceDrilldownRow,
  type AttendanceManagementDashboard,
  type AttendanceManagementRecord,
  type AttendanceRankingItem,
  type AttendanceRuleDepartmentOption,
  type AttendanceRuleType,
} from '@/api/attendance'

const route = useRoute()
const loading = ref(false)
const syncing = ref(false)
const error = ref('')
const dashboard = ref<AttendanceManagementDashboard | null>(null)

const selectedDate = ref(formatDateInput(new Date()))
const departmentId = ref<string>('')

const departments = computed(() => dashboard.value?.departments ?? [])

// 当日已打上班卡、尚未打下班卡的记录：工时按「当前时间 - 上班打卡时间」实时累加。
const LIVE_TICK_MS = 30_000
const nowMs = ref(Date.now())
let liveTimer: ReturnType<typeof setInterval> | null = null

const liveHourStats = computed(() => {
  const byEmployee = new Map<string, number>()
  const byDepartment = new Map<string | null, { hours: number; employeeIds: Set<string> }>()
  const today = formatDateInput(new Date(nowMs.value))
  const nowSeconds = Math.floor(nowMs.value / 1000)
  for (const row of dashboard.value?.records ?? []) {
    if (row.work_date !== today) continue
    if (!row.check_in_time || row.check_out_time !== null) continue
    if (row.status === '休息' || row.status === '未排班') continue
    const elapsedSeconds = nowSeconds - row.check_in_time
    if (elapsedSeconds <= 0) continue
    const hours = elapsedSeconds / 3600
    byEmployee.set(row.employee_id, (byEmployee.get(row.employee_id) ?? 0) + hours)
    const dept = byDepartment.get(row.department_id) ?? {
      hours: 0,
      employeeIds: new Set<string>(),
    }
    dept.hours += hours
    dept.employeeIds.add(row.employee_id)
    byDepartment.set(row.department_id, dept)
  }
  return { byEmployee, byDepartment }
})

function roundHours(value: number, digits = 4) {
  return Number(value.toFixed(digits))
}

function isLiveRow(row: AttendanceManagementRecord) {
  return (liveHourStats.value.byEmployee.get(row.employee_id) ?? 0) > 0
}

const summary = computed(() => {
  const base = dashboard.value?.summary ?? {
    expected_count: 0,
    actual_count: 0,
    attendance_rate: 0,
    absence_rate: 0,
    late_count: 0,
    early_leave_count: 0,
    absent_count: 0,
    missing_punch_count: 0,
    total_work_hours: 0,
    leave_count: 0,
    rest_day_count: 0,
    personal_leave_count: 0,
    annual_leave_count: 0,
  }
  const extra = Array.from(liveHourStats.value.byEmployee.values()).reduce(
    (total, hours) => total + hours,
    0,
  )
  if (extra <= 0) return base
  return {
    ...base,
    total_work_hours: roundHours(base.total_work_hours + extra, 2),
  }
})
const departmentLateStats = computed<AttendanceDepartmentStat[]>(
  () => dashboard.value?.department_late_stats ?? [],
)
const departmentAttendanceStats = computed<AttendanceDepartmentAttendanceStat[]>(
  () => dashboard.value?.department_attendance_stats ?? [],
)
const abnormalEmployees = computed<AttendanceAbnormalEmployee[]>(() => {
  const base = dashboard.value?.abnormal_employees ?? []
  const byEmployee = liveHourStats.value.byEmployee
  if (byEmployee.size === 0) return base
  return base.map((row) => {
    const extra = byEmployee.get(row.employee_id) ?? 0
    return extra > 0 ? { ...row, work_hours: roundHours(row.work_hours + extra) } : row
  })
})
const ranking = computed<AttendanceRankingItem[]>(() => {
  const base = dashboard.value?.work_hours_ranking ?? []
  const byEmployee = liveHourStats.value.byEmployee
  if (byEmployee.size === 0) return base
  const rows = new Map<string, AttendanceRankingItem>()
  for (const item of base) {
    const extra = byEmployee.get(item.employee_id) ?? 0
    rows.set(item.employee_id, {
      ...item,
      work_hours: roundHours(item.work_hours + extra, 2),
    })
  }
  const rawRecords = dashboard.value?.records ?? []
  for (const [employeeId, extra] of byEmployee) {
    if (rows.has(employeeId) || extra <= 0) continue
    const record = rawRecords.find((row) => row.employee_id === employeeId)
    if (!record) continue
    const total = roundHours(record.work_hours + extra, 2)
    if (total <= 0) continue
    rows.set(employeeId, {
      employee_id: employeeId,
      employee_name: record.employee_name,
      department_id: record.department_id,
      department_name: record.department_name,
      work_hours: total,
    })
  }
  return Array.from(rows.values())
    .filter((row) => row.work_hours > 0)
    .sort(
      (a, b) =>
        b.work_hours - a.work_hours ||
        a.employee_name.localeCompare(b.employee_name, 'zh-CN'),
    )
    .slice(0, 10)
})
const records = computed<AttendanceManagementRecord[]>(() => {
  const base = dashboard.value?.records ?? []
  const byEmployee = liveHourStats.value.byEmployee
  if (byEmployee.size === 0) return base
  return base.map((row) => {
    const extra = byEmployee.get(row.employee_id) ?? 0
    return extra > 0 ? { ...row, work_hours: roundHours(row.work_hours + extra) } : row
  })
})

type DetailFilterKey =
  | 'work_date'
  | 'employee_name'
  | 'department_name'
  | 'shift'
  | 'check_in'
  | 'check_out'
  | 'work_hours'
  | 'status'
  | 'raw_result'

const DETAIL_FILTER_KEYS: DetailFilterKey[] = [
  'work_date',
  'employee_name',
  'department_name',
  'shift',
  'check_in',
  'check_out',
  'work_hours',
  'status',
  'raw_result',
]

function createEmptyRecordFilters(): Record<DetailFilterKey, string[] | null> {
  return {
    work_date: null,
    employee_name: null,
    department_name: null,
    shift: null,
    check_in: null,
    check_out: null,
    work_hours: null,
    status: null,
    raw_result: null,
  }
}

const recordFilters = reactive<Record<DetailFilterKey, string[] | null>>(createEmptyRecordFilters())

function recordFieldValue(row: AttendanceManagementRecord, key: DetailFilterKey): string {
  switch (key) {
    case 'work_date':
      return row.work_date || '-'
    case 'employee_name':
      return row.employee_name || '-'
    case 'department_name':
      return row.department_name || '-'
    case 'shift':
      return shiftDisplay(row)
    case 'check_in':
      return formatTime(row.check_in_time)
    case 'check_out':
      return formatTime(row.check_out_time)
    case 'work_hours':
      return `${row.work_hours.toFixed(2)}h`
    case 'status':
      return row.status || '-'
    case 'raw_result':
      return rawResultDisplay(row)
  }
}

function sortRecordFilterOptions(key: DetailFilterKey, values: string[]): string[] {
  if (key === 'work_hours') {
    return [...values].sort((a, b) => Number.parseFloat(a) - Number.parseFloat(b))
  }
  return [...values].sort((a, b) => {
    const aMissing = a === '-' || a === '—'
    const bMissing = b === '-' || b === '—'
    if (aMissing !== bMissing) return aMissing ? 1 : -1
    return a.localeCompare(b, 'zh-CN', { numeric: true })
  })
}

const recordFilterOptions = computed<Record<DetailFilterKey, string[]>>(() => {
  const result = {} as Record<DetailFilterKey, string[]>
  for (const key of DETAIL_FILTER_KEYS) {
    const unique = Array.from(new Set(records.value.map((row) => recordFieldValue(row, key))))
    result[key] = sortRecordFilterOptions(key, unique)
  }
  return result
})

const filteredRecords = computed<AttendanceManagementRecord[]>(() =>
  records.value.filter((row) =>
    DETAIL_FILTER_KEYS.every((key) => {
      const selected = recordFilters[key]
      return selected === null || selected.includes(recordFieldValue(row, key))
    }),
  ),
)

const hasRecordFilters = computed(() =>
  DETAIL_FILTER_KEYS.some((key) => recordFilters[key] !== null),
)

function clearRecordFilters() {
  for (const key of DETAIL_FILTER_KEYS) {
    recordFilters[key] = null
  }
}

const DRILLDOWN_LABELS: Record<AttendanceDrilldownMetric, string> = {
  attendance_rate: '出勤率',
  absence_rate: '缺勤',
  expected_count: '应出勤人数',
  actual_count: '实际出勤人数',
  late_count: '迟到',
  early_leave_count: '早退',
  absent_count: '旷工',
  missing_punch_count: '缺卡',
  leave_count: '当日休假',
}

const drilldownVisible = ref(false)
const drilldownMetric = ref<AttendanceDrilldownMetric | null>(null)
const drilldownKeyword = ref('')
const drilldownDepartment = ref('')

const drilldownMetricLabel = computed(() =>
  drilldownMetric.value ? DRILLDOWN_LABELS[drilldownMetric.value] : '',
)
const drilldownBaseRows = computed<AttendanceDrilldownRow[]>(() => {
  if (!drilldownMetric.value) return []
  return dashboard.value?.drilldowns?.[drilldownMetric.value] ?? []
})
const isLeaveDrilldown = computed(() => drilldownMetric.value === 'leave_count')
const drilldownTitle = computed(() => {
  if (isLeaveDrilldown.value) {
    return `当日休假 ${summary.value.leave_count} 人 · ${selectedDate.value}`
  }
  return `${drilldownMetricLabel.value}名单 · ${selectedDate.value}`
})
const drilldownEmptyText = computed(() =>
  isLeaveDrilldown.value ? '暂无当日休假记录' : '暂无相关记录',
)
const drilldownDepartments = computed(() =>
  Array.from(new Set(drilldownBaseRows.value.map((row) => row.department_name))),
)
const drilldownRows = computed<AttendanceDrilldownRow[]>(() => {
  const keyword = drilldownKeyword.value.trim().toLowerCase()
  const dept = drilldownDepartment.value
  return drilldownBaseRows.value.filter((row) => {
    if (dept && row.department_name !== dept) return false
    if (keyword && !row.employee_name.toLowerCase().includes(keyword)) return false
    return true
  })
})

function openDrilldown(metric: AttendanceDrilldownMetric, departmentName = '') {
  drilldownMetric.value = metric
  drilldownKeyword.value = ''
  drilldownDepartment.value = departmentName
  drilldownVisible.value = true
}

function escapeCsvCell(value: string) {
  return `"${value.replace(/"/g, '""')}"`
}

function exportDrilldown() {
  const header = isLeaveDrilldown.value
    ? ['姓名', '部门', '岗位', '休假类型', '休假时间']
    : ['姓名', '部门', '岗位', '班次时间', '上班打卡时间', '下班打卡时间', '异常说明']
  const lines = drilldownRows.value.map((row) =>
    (isLeaveDrilldown.value
      ? [
          row.employee_name,
          row.department_name,
          row.position || '',
          row.leave_type || '',
          row.leave_time || '全天',
        ]
      : [
          row.employee_name,
          row.department_name,
          row.position || '',
          row.shift_time || '—',
          formatTime(row.check_in_time),
          formatTime(row.check_out_time),
          row.anomaly_detail,
        ]
    )
      .map((cell) => escapeCsvCell(String(cell)))
      .join(','),
  )
  const csv = `\ufeff${header.map(escapeCsvCell).join(',')}\n${lines.join('\n')}`
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `${drilldownMetricLabel.value}名单-${selectedDate.value}.csv`
  link.click()
  URL.revokeObjectURL(url)
}

const rateText = computed(() => formatRate(summary.value.attendance_rate))
const absenceRateText = computed(() => formatRate(summary.value.absence_rate))
const maxDepartmentLate = computed(() =>
  Math.max(1, ...departmentLateStats.value.map((row) => row.late_count || 0)),
)
const maxRankingHours = computed(() =>
  Math.max(1, ...ranking.value.map((row) => row.work_hours || 0)),
)

function formatDateInput(value: Date) {
  const year = value.getFullYear()
  const month = `${value.getMonth() + 1}`.padStart(2, '0')
  const day = `${value.getDate()}`.padStart(2, '0')
  return `${year}-${month}-${day}`
}

function formatTime(epochSeconds: number | null) {
  if (!epochSeconds) return '-'
  const value = new Date(epochSeconds * 1000)
  const hours = `${value.getHours()}`.padStart(2, '0')
  const minutes = `${value.getMinutes()}`.padStart(2, '0')
  return `${hours}:${minutes}`
}

function formatRate(rate: number) {
  return `${(rate * 100).toFixed(1)}%`
}

function rateClass(rate: number) {
  if (rate >= 0.95) return 'rate-ok'
  if (rate >= 0.8) return 'rate-warn'
  return 'rate-danger'
}

function barWidth(value: number, max: number) {
  if (!max) return 0
  return Math.max(2, Math.round((value / max) * 100))
}

function shiftDisplay(row: AttendanceManagementRecord) {
  if (row.status === '未排班') return '未排班'
  if (row.status === '休息') return '休息'
  if (row.status === '休息日上班') return row.shift_time || '休息日上班'
  return row.shift_time || '—'
}

function shiftIsMuted(row: AttendanceManagementRecord) {
  return (
    row.status === '未排班' ||
    row.status === '休息' ||
    !row.shift_time
  )
}

const RAW_RESULT_LABELS: Record<string, string> = {
  Normal: '正常',
  Late: '迟到',
  SeriousLate: '严重迟到',
  Early: '早退',
  Lack: '缺卡',
  Todo: '待打卡',
  NoNeedCheck: '免打卡',
  Outside: '外勤',
}

function rawResultLabel(value: string | null | undefined) {
  if (!value) return '-'
  return RAW_RESULT_LABELS[value] ?? value
}

function rawResultDisplay(row: AttendanceManagementRecord) {
  if (row.status === '未排班' || row.status === '休息') return '—'
  return `${rawResultLabel(row.check_in_result)} / ${rawResultLabel(row.check_out_result)}`
}

function statusTagType(status: string) {
  if (status === '正常' || status === '休息日上班') return 'success'
  if (status === '未排班' || status === '休息' || status === '请假/免打卡' || status === '免打卡') {
    return 'info'
  }
  if (status === '旷工' || status === '缺卡') return 'danger'
  return 'warning'
}

// ---------------------------------------------------------------------------
// 部门考勤规则配置
// ---------------------------------------------------------------------------
const RULE_TYPE_OPTIONS: { value: AttendanceRuleType; label: string }[] = [
  { value: 'flex_time', label: '弹性班（宽限+顺延）' },
  { value: 'fixed_time', label: '固定班' },
  { value: 'monthly_buffer', label: '月度迟到缓冲' },
  { value: 'hours_only', label: '仅统计工时' },
  { value: 'exempt', label: '免打卡' },
  { value: 'shift_flex', label: '排班弹性（早来早走+早退月累计）' },
]

interface RuleDraft extends AttendanceDepartmentRuleItem {
  use_late_buffer: boolean
  use_leader_buffer: boolean
  position_shifts_text: string
}

const rulesVisible = ref(false)
const rulesLoading = ref(false)
const rulesSaving = ref(false)
const rulesError = ref('')
const ruleDraft = ref<RuleDraft[]>([])
const ruleDepartments = ref<AttendanceRuleDepartmentOption[]>([])

function formatPositionShifts(shifts?: Record<string, { start: string; end: string }>) {
  return Object.entries(shifts || {})
    .map(([position, range]) => `${position}=${range.start}-${range.end}`)
    .join('\n')
}

function parsePositionShifts(text: string): Record<string, { start: string; end: string }> {
  const result: Record<string, { start: string; end: string }> = {}
  for (const rawLine of (text || '').split('\n')) {
    const line = rawLine.trim()
    if (!line) continue
    const match = /^(.+?)\s*[=＝]\s*(\d{2}:\d{2})\s*[-–~]\s*(\d{2}:\d{2})$/.exec(line)
    if (!match) {
      throw new Error(`岗位基准格式应为 岗位=HH:MM-HH:MM：${line}`)
    }
    result[match[1].trim()] = { start: match[2], end: match[3] }
  }
  return result
}

function toRuleDraft(rule: AttendanceDepartmentRuleItem): RuleDraft {
  const config = { ...(rule.config || {}) }
  const lateBuffer = config.late_buffer ?? { max_count: 5, max_minutes: 30 }
  const leaderBuffer = config.leader_late_buffer ?? { max_count: 5, max_minutes: 30 }
  const earlyBuffer = config.early_buffer ?? { threshold_minutes: 30 }
  return {
    ...rule,
    config: {
      ...config,
      late_buffer: { ...lateBuffer },
      leader_late_buffer: { ...leaderBuffer },
      early_buffer: { ...earlyBuffer },
    },
    departments: (rule.departments || []).map((d) => ({ ...d })),
    use_late_buffer: Boolean(config.late_buffer),
    use_leader_buffer: Boolean(config.leader_late_buffer),
    position_shifts_text: formatPositionShifts(config.position_shifts),
  }
}

function setExemptPositions(rule: RuleDraft, value: string) {
  rule.config.positions = value
    .split(/[,，]/)
    .map((item) => item.trim())
    .filter(Boolean)
}

function toRulePayload(rule: RuleDraft): AttendanceDepartmentRuleItem {
  const config: Record<string, unknown> = {}
  if (rule.rule_type === 'flex_time' || rule.rule_type === 'fixed_time') {
    config.start = rule.config.start
    config.end = rule.config.end
  }
  if (rule.rule_type === 'flex_time') {
    config.late_grace_until = rule.config.late_grace_until
    config.required_minutes = Number(rule.config.required_minutes ?? 540)
  }
  if (rule.use_late_buffer && rule.rule_type !== 'hours_only' && rule.rule_type !== 'exempt') {
    config.late_buffer = rule.config.late_buffer
  }
  if (rule.use_leader_buffer && rule.rule_type === 'flex_time') {
    config.leader_late_buffer = rule.config.leader_late_buffer
  }
  if (rule.rule_type === 'shift_flex') {
    config.early_buffer = {
      threshold_minutes: Number(rule.config.early_buffer?.threshold_minutes ?? 30),
    }
    const positionShifts = parsePositionShifts(rule.position_shifts_text)
    if (Object.keys(positionShifts).length > 0) {
      config.position_shifts = positionShifts
    }
  }
  if (rule.rule_type === 'exempt') {
    config.positions = (rule.config.positions || [])
      .map((item) => String(item).trim())
      .filter(Boolean)
  }
  return {
    rule_key: rule.rule_key,
    rule_name: rule.rule_name,
    rule_type: rule.rule_type,
    config,
    enabled: rule.enabled,
    sort_order: rule.sort_order,
    departments: (rule.departments || [])
      .filter((d) => d.department_id)
      .map((d) => ({ department_id: d.department_id, leader_exempt: d.leader_exempt })),
  }
}

async function openRules() {
  rulesVisible.value = true
  rulesError.value = ''
  rulesLoading.value = true
  try {
    const data = await fetchAttendanceRules()
    ruleDepartments.value = data.departments || []
    ruleDraft.value = (data.rules || []).map(toRuleDraft)
  } catch (err) {
    rulesError.value = err instanceof Error ? err.message : '加载考勤规则失败'
  } finally {
    rulesLoading.value = false
  }
}

function addRule() {
  const nextOrder = ruleDraft.value.reduce((max, r) => Math.max(max, r.sort_order || 0), 0) + 1
  ruleDraft.value.push(
    toRuleDraft({
      rule_key: `custom_${Date.now()}`,
      rule_name: '新规则',
      rule_type: 'fixed_time',
      config: { start: '09:00', end: '18:00' },
      enabled: true,
      sort_order: nextOrder,
      departments: [],
    }),
  )
}

async function submitRules() {
  rulesSaving.value = true
  rulesError.value = ''
  try {
    const data = await saveAttendanceRules({ rules: ruleDraft.value.map(toRulePayload) })
    ruleDepartments.value = data.departments || []
    ruleDraft.value = (data.rules || []).map(toRuleDraft)
  } catch (err) {
    rulesError.value = err instanceof Error ? err.message : '保存考勤规则失败'
  } finally {
    rulesSaving.value = false
  }
}

function statusTagClass(status: string) {
  if (status === '待打上班卡' || status === '待打下班卡' || status === '待打卡') return 'status-pending'
  if (status === '迟到' || status === '早退') return 'status-late'
  return ''
}

function onQueryChange() {
  clearRecordFilters()
  loadDashboard()
}

async function loadDashboard() {
  loading.value = true
  error.value = ''
  try {
    dashboard.value = await fetchAttendanceManagementDashboard({
      date: selectedDate.value,
      departmentId: departmentId.value || null,
    })
  } catch (err) {
    error.value = err instanceof Error ? err.message : '考勤数据加载失败'
  } finally {
    loading.value = false
  }
}

async function syncAndRefresh() {
  syncing.value = true
  error.value = ''
  try {
    await triggerAttendanceSync({
      startDate: selectedDate.value,
      endDate: selectedDate.value,
    })
    await loadDashboard()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '考勤同步失败'
  } finally {
    syncing.value = false
  }
}

onMounted(async () => {
  liveTimer = setInterval(() => {
    nowMs.value = Date.now()
  }, LIVE_TICK_MS)
  const queryDate = typeof route.query.date === 'string' ? route.query.date : ''
  if (/^\d{4}-\d{2}-\d{2}$/.test(queryDate)) {
    selectedDate.value = queryDate
  }
  await loadDashboard()
  if (route.query.detail === '1') {
    await nextTick()
    document
      .getElementById('attendance-detail-section')
      ?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
})

onBeforeUnmount(() => {
  if (liveTimer) {
    clearInterval(liveTimer)
    liveTimer = null
  }
})
</script>

<style scoped>
.insight-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 16px;
}
.insight-grid .section-card + .section-card { margin-top: 0; }
.mgmt-table {
  font-size: 14px;
}
.mgmt-table :deep(.el-table__cell) {
  padding: 10px 0;
}
.mgmt-table :deep(.el-table__header .cell) {
  font-size: 13px;
  font-weight: 600;
}
.metric.clickable {
  position: relative;
  cursor: pointer;
  transition: transform 0.15s ease, border-color 0.15s ease, box-shadow 0.15s ease;
}
.metric.clickable:hover,
.metric.clickable:focus-visible {
  transform: translateY(-2px);
  border-color: #4d8fb2;
  box-shadow: 0 8px 20px rgba(77, 143, 178, 0.18);
  outline: none;
}
.metric-label {
  display: inline-flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.metric-arrow {
  color: var(--muted);
  font-size: 13px;
  opacity: 0.65;
  transition: transform 0.15s ease, opacity 0.15s ease;
}
.metric.clickable:hover .metric-arrow {
  opacity: 1;
  transform: translateX(2px);
}
.drilldown-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}
.drilldown-summary {
  margin-left: auto;
  color: var(--ink);
  font-size: 14px;
  font-weight: 600;
}
.rate-ok { color: #2f7d5f; font-family: "IBM Plex Mono", "Cascadia Mono", monospace; }
.dept-absence-link {
  border: 0;
  background: transparent;
  padding: 0 2px;
  color: #c0392b;
  font: inherit;
  font-weight: 600;
  font-family: "IBM Plex Mono", "Cascadia Mono", monospace;
  text-decoration: underline;
  text-underline-offset: 3px;
  cursor: pointer;
}
.dept-absence-link:hover,
.dept-absence-link:focus-visible {
  color: #922b21;
  outline: none;
}
.rate-warn { color: #b8741f; font-family: "IBM Plex Mono", "Cascadia Mono", monospace; }
.rate-danger { color: #c0392b; font-family: "IBM Plex Mono", "Cascadia Mono", monospace; font-weight: 600; }
.detail-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
}
.detail-table :deep(.el-table__header .cell) {
  overflow: visible;
}
.status-tag {
  white-space: nowrap;
}
.status-tag.status-pending {
  --el-tag-bg-color: #fff0e0;
  --el-tag-border-color: #f0b27a;
  --el-tag-text-color: #d35400;
}
.status-tag.status-late {
  --el-tag-bg-color: #fff8e1;
  --el-tag-border-color: #e6c36a;
  --el-tag-text-color: #a36a00;
}
.chart-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 13px;
}
.chart-grid .section-card + .section-card { margin-top: 0; }
.bar-list { display: grid; gap: 10px; margin-top: 14px; }
.bar-row {
  display: grid;
  grid-template-columns: 96px 1fr 64px;
  align-items: center;
  gap: 10px;
}
.bar-label {
  overflow: hidden;
  color: var(--ink);
  font-size: 13px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.bar-track {
  height: 10px;
  overflow: hidden;
  border-radius: 999px;
  background: #eef0e8;
}
.bar-fill { height: 100%; border-radius: 999px; }
.bar-fill.late { background: #d98b3a; }
.bar-fill.rank { background: #4c9a7f; }
.bar-value {
  color: var(--muted);
  font-family: "IBM Plex Mono", "Cascadia Mono", monospace;
  font-size: 12px;
  text-align: right;
}
.rank-list { display: grid; gap: 10px; margin-top: 14px; }
.rank-row {
  display: grid;
  grid-template-columns: 22px 1fr 60px;
  align-items: center;
  gap: 10px;
}
.rank-index {
  color: var(--muted);
  font-family: "IBM Plex Mono", "Cascadia Mono", monospace;
  font-size: 13px;
}
.rank-main { display: grid; gap: 5px; }
.rank-title {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  font-size: 13px;
}
.empty-tip { margin-top: 14px; font-size: 13px; }
.rules-loading { padding: 24px 0; color: var(--muted); }
.rule-card {
  margin-top: 14px;
  padding: 14px;
  border: 1px solid #e3e6dc;
  border-radius: 10px;
  background: #fafbf7;
}
.rule-head { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.rule-config { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; margin-top: 10px; font-size: 13px; }
.rule-bindings { display: grid; gap: 8px; margin-top: 10px; }
.binding-row { display: flex; align-items: center; gap: 10px; }
.rules-footer { display: flex; justify-content: space-between; margin-top: 16px; }
@media (max-width: 1200px) {
  .chart-grid { grid-template-columns: 1fr; }
  .insight-grid { grid-template-columns: 1fr; }
}
</style>
