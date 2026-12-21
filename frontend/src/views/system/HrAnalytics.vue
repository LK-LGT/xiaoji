<template>
  <section class="page-panel hr-analytics">
    <div class="page-header">
      <div>
        <span class="eyebrow">{{ pageMeta.eyebrow }}</span>
        <h1 class="page-title">{{ pageMeta.title }}</h1>
        <p class="page-subtitle">{{ pageMeta.description }}</p>
      </div>
      <el-button :loading="loading" @click="load">刷新数据</el-button>
    </div>

    <div v-if="loading && !data" class="analytics-loading">
      <el-skeleton :rows="8" animated />
    </div>

    <el-empty v-else-if="error" description="统计数据加载失败">
      <div class="analytics-error">
        <p>{{ error }}</p>
        <el-button type="primary" @click="load">重新加载</el-button>
      </div>
    </el-empty>

    <template v-else-if="data">
      <div class="analytics-source">
        <span>数据来源：人事台账 · {{ data.source.tableName }} · 共 {{ data.summary.total }} 人</span>
        <span>最近同步：{{ formatTime(data.source.lastSyncedAt) || '尚未同步' }}</span>
      </div>

      <el-empty v-if="data.summary.total === 0" description="暂无花名册数据，请先到人事台账同步">
        <el-button type="primary" @click="router.push('/system/hr-ledger')">前往人事台账</el-button>
      </el-empty>

      <template v-else>
        <!-- 数据看板 -->
        <template v-if="view === 'dashboard'">
          <div class="analytics-metrics">
            <button type="button" class="analytics-metric is-primary is-clickable" @click="openDrilldown('all', '', '在册员工 · 员工明细')">
              <span>在册员工</span>
              <strong>{{ data.summary.total }}</strong>
              <em>员工在职花名册总人数</em>
            </button>
            <button type="button" class="analytics-metric is-success is-clickable" @click="openDrilldown('active', '', '在职员工 · 员工明细')">
              <span>在职</span>
              <strong>{{ data.summary.active }}</strong>
              <em>占 {{ percent(data.summary.active) }}%</em>
            </button>
            <button type="button" class="analytics-metric is-warning is-clickable" @click="openDrilldown('probation', '', '试用期员工 · 员工明细')">
              <span>试用期</span>
              <strong>{{ data.summary.probation }}</strong>
              <em>占 {{ percent(data.summary.probation) }}%</em>
            </button>
            <button type="button" class="analytics-metric is-clickable" @click="openDrilldown('all', '', '平均年龄 · 员工明细')">
              <span>平均年龄</span>
              <strong>{{ data.summary.averageAge ?? '—' }}<small v-if="data.summary.averageAge !== null"> 岁</small></strong>
              <em>按出生日期计算</em>
            </button>
            <button type="button" class="analytics-metric is-clickable" @click="openDrilldown('all', '', '一级部门 · 员工明细')">
              <span>一级部门</span>
              <strong>{{ data.summary.topDepartmentCount }}</strong>
              <em>细分部门 {{ data.summary.subDepartmentCount }} 个</em>
            </button>
            <button type="button" class="analytics-metric is-clickable" @click="openDrilldown('all', '', '平均入职年限 · 员工明细')">
              <span>平均入职年限</span>
              <strong>{{ data.summary.averageTenureYears ?? '—' }}<small v-if="data.summary.averageTenureYears !== null"> 年</small></strong>
              <em>按入职日期计算</em>
            </button>
            <button type="button" class="analytics-metric is-clickable" @click="openDrilldown('joinedLast90Days', '', '近 90 天入职 · 员工明细')">
              <span>近 90 天入职</span>
              <strong>{{ data.summary.joinedLast90Days }}</strong>
              <em>今年入职 {{ data.summary.joinedThisYear }} 人</em>
            </button>
            <button type="button" class="analytics-metric is-clickable" @click="openDrilldown('birthdayKnown', '', '出生日期已填 · 员工明细')">
              <span>出生日期已填</span>
              <strong>{{ data.summary.knownBirthday }}</strong>
              <em>{{ data.summary.missingBirthday }} 人未填写</em>
            </button>
          </div>

          <div class="analytics-grid-2">
            <section class="section-card">
              <div class="section-header">
                <div><h2>员工状态分布</h2><p>按花名册「员工状态」列统计。</p></div>
              </div>
              <div class="analytics-bar-list">
                <button
                  v-for="(item, idx) in data.statusDistribution"
                  :key="item.label"
                  type="button"
                  class="analytics-bar-row is-clickable"
                  @click="openDrilldown('status', item.label, `${item.label} · 员工明细`)"
                >
                  <span class="bar-label" :title="item.label">{{ item.label }}</span>
                  <div class="bar-track"><div class="bar-fill" :class="`tone-${idx % 6}`" :style="{ width: barWidth(item.count) }"></div></div>
                  <span class="bar-value">{{ item.count }} 人 <small>{{ percent(item.count) }}%</small></span>
                </button>
              </div>
            </section>

            <section class="section-card">
              <div class="section-header">
                <div><h2>性别分布</h2><p>按花名册「性别」列统计。</p></div>
              </div>
              <div class="analytics-bar-list">
                <button
                  v-for="(item, idx) in data.genderDistribution"
                  :key="item.label"
                  type="button"
                  class="analytics-bar-row is-clickable"
                  @click="openDrilldown('gender', item.label, `性别：${item.label} · 员工明细`)"
                >
                  <span class="bar-label">{{ item.label }}</span>
                  <div class="bar-track"><div class="bar-fill" :class="`tone-${(idx + 1) % 6}`" :style="{ width: barWidth(item.count) }"></div></div>
                  <span class="bar-value">{{ item.count }} 人 <small>{{ percent(item.count) }}%</small></span>
                </button>
              </div>
            </section>
          </div>

          <section class="section-card">
            <div class="section-header">
              <div><h2>一级部门人数分布</h2><p>按「所属部门」第一级归类，细分部门见部门人数分布页。</p></div>
              <el-button text type="primary" @click="router.push('/system/analytics/departments')">查看完整部门分布</el-button>
            </div>
            <div class="analytics-bar-list">
              <button
                v-for="(item, idx) in data.departments.slice(0, 12)"
                :key="item.name"
                type="button"
                class="analytics-bar-row is-clickable"
                @click="openDrilldown('department', item.name, `${item.name} · 员工明细`)"
              >
                <span class="bar-label" :title="item.name">{{ item.name }}</span>
                <div class="bar-track"><div class="bar-fill" :class="`tone-${idx % 6}`" :style="{ width: barWidth(item.count) }"></div></div>
                <span class="bar-value">{{ item.count }} 人 <small>{{ percent(item.count) }}%</small></span>
              </button>
            </div>
          </section>

          <div class="analytics-grid-2 mt16">
            <section class="section-card">
              <div class="section-header">
                <div><h2>年龄区间</h2><p>按出生日期（或年龄列）计算。</p></div>
              </div>
              <div class="analytics-bar-list">
                <button
                  v-for="(item, idx) in data.ageRanges"
                  :key="item.label"
                  type="button"
                  class="analytics-bar-row is-clickable"
                  @click="openDrilldown('ageRange', item.label, `年龄：${item.label} · 员工明细`)"
                >
                  <span class="bar-label">{{ item.label }}</span>
                  <div class="bar-track"><div class="bar-fill" :class="`tone-${idx % 6}`" :style="{ width: barWidth(item.count) }"></div></div>
                  <span class="bar-value">{{ item.count }} 人 <small>{{ percent(item.count) }}%</small></span>
                </button>
              </div>
            </section>

            <section class="section-card">
              <div class="section-header">
                <div><h2>学历分布</h2><p>按花名册「学历」列统计。</p></div>
              </div>
              <div v-if="data.educationDistribution.length" class="analytics-bar-list">
                <button
                  v-for="(item, idx) in data.educationDistribution"
                  :key="item.label"
                  type="button"
                  class="analytics-bar-row is-clickable"
                  @click="openDrilldown('education', item.label, `学历：${item.label} · 员工明细`)"
                >
                  <span class="bar-label" :title="item.label">{{ item.label }}</span>
                  <div class="bar-track"><div class="bar-fill" :class="`tone-${idx % 6}`" :style="{ width: barWidth(item.count) }"></div></div>
                  <span class="bar-value">{{ item.count }} 人 <small>{{ percent(item.count) }}%</small></span>
                </button>
              </div>
              <el-empty v-else :image-size="60" description="暂无学历数据" />
            </section>
          </div>

          <section class="section-card mt16 analytics-shortcuts">
            <button type="button" @click="router.push('/system/analytics/constellations')">
              <strong>星座分布</strong><small>已填写生日 {{ data.summary.knownBirthday }} 人 · {{ data.summary.missingBirthday }} 人未填写</small><b>›</b>
            </button>
            <button type="button" @click="router.push('/system/analytics/departments')">
              <strong>部门人数分布</strong><small>{{ data.summary.topDepartmentCount }} 个一级部门 / {{ data.summary.subDepartmentCount }} 个细分部门</small><b>›</b>
            </button>
            <button type="button" @click="router.push('/system/analytics/employment-status')">
              <strong>在职状态统计</strong><small>在职 {{ data.summary.active }} · 试用期 {{ data.summary.probation }} · 其他 {{ data.summary.otherStatus }}</small><b>›</b>
            </button>
          </section>
        </template>

        <!-- 星座分布 -->
        <template v-else-if="view === 'constellations'">
          <div class="analytics-metrics">
            <button type="button" class="analytics-metric is-primary is-clickable" @click="openDrilldown('birthdayKnown', '', '已填写出生日期 · 员工明细')">
              <span>已填写出生日期</span>
              <strong>{{ data.summary.knownBirthday }}</strong>
              <em>占 {{ percent(data.summary.knownBirthday) }}%</em>
            </button>
            <button type="button" class="analytics-metric is-warning is-clickable" @click="openDrilldown('birthdayMissing', '', '未填写出生日期 · 员工明细')">
              <span>未填写出生日期</span>
              <strong>{{ data.summary.missingBirthday }}</strong>
              <em>不参与星座统计</em>
            </button>
            <button
              type="button"
              class="analytics-metric is-success"
              :class="{ 'is-clickable': !!topConstellation }"
              :disabled="!topConstellation"
              @click="topConstellation && openDrilldown('constellation', topConstellation.label, `${topConstellation.label} · 员工明细`)"
            >
              <span>人数最多星座</span>
              <strong class="is-text">{{ topConstellation?.label ?? '—' }}</strong>
              <em>{{ topConstellation?.count ?? 0 }} 人</em>
            </button>
            <button type="button" class="analytics-metric is-clickable" @click="openDrilldown('birthdayKnown', '', '覆盖星座 · 员工明细')">
              <span>覆盖星座数</span>
              <strong>{{ coveredConstellations }}</strong>
              <em>共 12 个星座</em>
            </button>
          </div>

          <el-alert
            v-if="data.summary.missingBirthday > 0"
            type="info"
            :closable="false"
            show-icon
            :title="`有 ${data.summary.missingBirthday} 名员工未填写出生日期，未计入星座分布；可在飞书人事台账补充后同步。`"
            class="analytics-alert"
          />

          <section class="section-card">
            <div class="section-header">
              <div><h2>星座人数分布</h2><p>按出生日期（公历）计算，按人数从高到低排序。</p></div>
            </div>
            <div v-if="data.summary.knownBirthday" class="analytics-bar-list">
              <button
                v-for="(item, idx) in sortedConstellations"
                :key="item.label"
                type="button"
                class="analytics-bar-row is-clickable"
                @click="openDrilldown('constellation', item.label, `${item.label} · 员工明细`)"
              >
                <span class="bar-label" :class="{ 'is-top': idx < 3 && item.count > 0 }">{{ item.label }}</span>
                <div class="bar-track"><div class="bar-fill" :class="`tone-${idx % 6}`" :style="{ width: barWidth(item.count) }"></div></div>
                <span class="bar-value">{{ item.count }} 人 <small>{{ percent(item.count) }}%</small></span>
              </button>
            </div>
            <el-empty v-else :image-size="80" description="花名册中暂无出生日期数据" />
            <p class="analytics-footnote">星座日期按常见公历划分：摩羯 12/22–1/19、水瓶 1/20–2/18、双鱼 2/19–3/20、白羊 3/21–4/19、金牛 4/20–5/20、双子 5/21–6/21、巨蟹 6/22–7/22、狮子 7/23–8/22、处女 8/23–9/22、天秤 9/23–10/23、天蝎 10/24–11/22、射手 11/23–12/21。</p>
          </section>
        </template>

        <!-- 部门人数分布 -->
        <template v-else-if="view === 'departments'">
          <div class="analytics-metrics">
            <button type="button" class="analytics-metric is-primary is-clickable" @click="openDrilldown('all', '', '在册员工 · 员工明细')">
              <span>在册员工</span>
              <strong>{{ data.summary.total }}</strong>
              <em>花名册总人数</em>
            </button>
            <button type="button" class="analytics-metric is-clickable" @click="openDrilldown('all', '', '一级部门 · 员工明细')">
              <span>一级部门</span>
              <strong>{{ data.summary.topDepartmentCount }}</strong>
              <em>按所属部门第一级归类</em>
            </button>
            <button type="button" class="analytics-metric is-clickable" @click="openDrilldown('all', '', '细分部门 · 员工明细')">
              <span>细分部门</span>
              <strong>{{ data.summary.subDepartmentCount }}</strong>
              <em>花名册原文部门数</em>
            </button>
            <button
              type="button"
              class="analytics-metric is-success"
              :class="{ 'is-clickable': !!topDepartment }"
              :disabled="!topDepartment"
              @click="topDepartment && openDrilldown('department', topDepartment.name, `${topDepartment.name} · 员工明细`)"
            >
              <span>人数最多部门</span>
              <strong class="is-text">{{ topDepartment?.name ?? '—' }}</strong>
              <em>{{ topDepartment?.count ?? 0 }} 人</em>
            </button>
          </div>

          <section class="section-card">
            <div class="section-header">
              <div><h2>一级部门人数分布</h2><p>按「所属部门」第一级归类，未填写单独列出。</p></div>
            </div>
            <div class="analytics-bar-list">
              <button
                v-for="(item, idx) in data.departments"
                :key="item.name"
                type="button"
                class="analytics-bar-row is-clickable"
                @click="openDrilldown('department', item.name, `${item.name} · 员工明细`)"
              >
                <span class="bar-label" :title="item.name">{{ item.name }}</span>
                <div class="bar-track"><div class="bar-fill" :class="`tone-${idx % 6}`" :style="{ width: barWidth(item.count) }"></div></div>
                <span class="bar-value">{{ item.count }} 人 <small>{{ percent(item.count) }}%</small></span>
              </button>
            </div>
          </section>

          <section class="section-card mt16">
            <div class="section-header">
              <div><h2>细分部门明细</h2><p>按花名册「所属部门」原文统计，共 {{ data.departmentDetails.length }} 项。</p></div>
            </div>
            <el-table
              :data="data.departmentDetails"
              stripe
              border
              max-height="560"
              empty-text="暂无部门数据"
              class="drill-table"
              @row-click="openDepartmentDetail"
            >
              <el-table-column type="index" label="#" width="60" />
              <el-table-column prop="name" label="部门" min-width="260" show-overflow-tooltip />
              <el-table-column label="人数" width="100">
                <template #default="{ row }"><strong>{{ row.count }}</strong> 人</template>
              </el-table-column>
              <el-table-column label="占比" min-width="220">
                <template #default="{ row }">
                  <div class="table-bar-cell">
                    <div class="bar-track"><div class="bar-fill tone-0" :style="{ width: barWidth(row.count) }"></div></div>
                    <span>{{ percent(row.count) }}%</span>
                  </div>
                </template>
              </el-table-column>
            </el-table>
          </section>
        </template>

        <!-- 在职状态统计 -->
        <template v-else>
          <div class="analytics-metrics">
            <button type="button" class="analytics-metric is-primary is-clickable" @click="openDrilldown('all', '', '在册员工 · 员工明细')">
              <span>在册员工</span>
              <strong>{{ data.summary.total }}</strong>
              <em>花名册总人数</em>
            </button>
            <button type="button" class="analytics-metric is-success is-clickable" @click="openDrilldown('active', '', '在职员工 · 员工明细')">
              <span>在职</span>
              <strong>{{ data.summary.active }}</strong>
              <em>占 {{ percent(data.summary.active) }}%</em>
            </button>
            <button type="button" class="analytics-metric is-warning is-clickable" @click="openDrilldown('probation', '', '试用期员工 · 员工明细')">
              <span>试用期</span>
              <strong>{{ data.summary.probation }}</strong>
              <em>占 {{ percent(data.summary.probation) }}%</em>
            </button>
            <button type="button" class="analytics-metric is-clickable" @click="openDrilldown('otherStatus', '', '其他 / 未填写状态 · 员工明细')">
              <span>其他 / 未填写</span>
              <strong>{{ data.summary.otherStatus }}</strong>
              <em>占 {{ percent(data.summary.otherStatus) }}%</em>
            </button>
          </div>

          <section class="section-card">
            <div class="section-header">
              <div><h2>员工状态分布</h2><p>以花名册「员工状态」列为准，空值归为「未填写」。</p></div>
            </div>
            <div class="analytics-bar-list is-large">
              <button
                v-for="(item, idx) in data.statusDistribution"
                :key="item.label"
                type="button"
                class="analytics-bar-row is-clickable"
                @click="openDrilldown('status', item.label, `${item.label} · 员工明细`)"
              >
                <span class="bar-label" :title="item.label">{{ item.label }}</span>
                <div class="bar-track"><div class="bar-fill" :class="`tone-${idx % 6}`" :style="{ width: barWidth(item.count) }"></div></div>
                <span class="bar-value">{{ item.count }} 人 <small>{{ percent(item.count) }}%</small></span>
              </button>
            </div>
          </section>

          <section class="section-card mt16">
            <div class="section-header">
              <div><h2>状态明细</h2><p>共 {{ data.statusDistribution.length }} 种状态。</p></div>
            </div>
            <el-table
              :data="data.statusDistribution"
              stripe
              border
              class="drill-table"
              @row-click="openStatusRow"
            >
              <el-table-column type="index" label="#" width="60" />
              <el-table-column prop="label" label="员工状态" min-width="180" />
              <el-table-column label="人数" width="120">
                <template #default="{ row }"><strong>{{ row.count }}</strong> 人</template>
              </el-table-column>
              <el-table-column label="占比" width="120">
                <template #default="{ row }">{{ percent(row.count) }}%</template>
              </el-table-column>
            </el-table>
          </section>
        </template>
      </template>
    </template>

    <el-drawer
      v-model="drill.visible"
      :title="drill.title"
      size="760px"
      append-to-body
      class="analytics-drill-drawer"
    >
      <div class="drill-toolbar">
        <el-input
          v-model="drill.keyword"
          placeholder="搜索姓名 / 岗位 / 部门"
          clearable
          @keyup.enter="searchDrill"
          @clear="searchDrill"
        />
        <el-button type="primary" @click="searchDrill">搜索</el-button>
        <span class="drill-count">共 {{ drill.total }} 人</span>
      </div>
      <el-alert
        v-if="drill.error"
        type="error"
        :closable="false"
        :title="drill.error"
        show-icon
        class="drill-error"
      />
      <el-table
        v-loading="drill.loading"
        :data="drill.employees"
        stripe
        border
        max-height="calc(100vh - 220px)"
        empty-text="没有符合条件的员工"
      >
        <el-table-column type="index" label="#" width="52" />
        <el-table-column prop="name" label="姓名" min-width="90" />
        <el-table-column prop="position" label="岗位" min-width="110" show-overflow-tooltip />
        <el-table-column prop="department" label="所属部门" min-width="150" show-overflow-tooltip />
        <el-table-column prop="status" label="员工状态" width="90" />
        <el-table-column prop="gender" label="性别" width="64" />
        <el-table-column label="年龄" width="72">
          <template #default="{ row }">{{ row.age ?? '—' }}</template>
        </el-table-column>
        <el-table-column prop="education" label="学历" width="90" />
        <el-table-column prop="joinedAt" label="入职日期" width="106" />
        <el-table-column label="工龄" width="76">
          <template #default="{ row }">{{ row.tenureYears !== null ? `${row.tenureYears} 年` : '—' }}</template>
        </el-table-column>
      </el-table>
      <div class="drill-pagination">
        <el-pagination
          layout="prev, pager, next"
          :total="drill.total"
          :page-size="drill.pageSize"
          :current-page="drill.pageNo"
          @current-change="changeDrillPage"
        />
      </div>
    </el-drawer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  getHrAnalytics,
  getHrAnalyticsEmployees,
  type HrAnalyticsBucket,
  type HrAnalyticsData,
  type HrAnalyticsDepartmentBucket,
  type HrAnalyticsEmployee,
} from '@/api/hrLedger'

type AnalyticsView = 'dashboard' | 'constellations' | 'departments' | 'employment-status'

const pageMetaMap: Record<AnalyticsView, { eyebrow: string; title: string; description: string }> = {
  dashboard: {
    eyebrow: 'HR ANALYTICS',
    title: '数据看板',
    description: '汇总员工、部门、性别、年龄、学历、入职年限等人事核心指标。',
  },
  constellations: {
    eyebrow: 'HR ANALYTICS',
    title: '星座分布',
    description: '按员工出生日期统计 12 星座分布；未填写出生日期的员工单独标注。',
  },
  departments: {
    eyebrow: 'HR ANALYTICS',
    title: '部门人数分布',
    description: '按花名册「所属部门」统计一级部门与细分部门人数。',
  },
  'employment-status': {
    eyebrow: 'HR ANALYTICS',
    title: '在职状态统计',
    description: '按花名册「员工状态」统计在职、试用期及未填写人数。',
  },
}

const route = useRoute()
const router = useRouter()

const view = computed<AnalyticsView>(() => {
  const value = route.meta.analyticsView
  return (value && value in pageMetaMap ? value : 'dashboard') as AnalyticsView
})
const pageMeta = computed(() => pageMetaMap[view.value])

const loading = ref(false)
const error = ref('')
const data = ref<HrAnalyticsData | null>(null)

async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = await getHrAnalytics()
  } catch (err: unknown) {
    const detail = (err as { response?: { data?: { detail?: string } }; message?: string })?.response?.data?.detail
    error.value = detail || (err as Error)?.message || '加载统计数据失败'
  } finally {
    loading.value = false
  }
}

onMounted(load)

const drill = reactive({
  visible: false,
  title: '',
  dimension: 'all',
  value: '',
  keyword: '',
  pageNo: 1,
  pageSize: 20,
  total: 0,
  employees: [] as HrAnalyticsEmployee[],
  loading: false,
  error: '',
})

async function loadDrill() {
  drill.loading = true
  drill.error = ''
  try {
    const result = await getHrAnalyticsEmployees({
      dimension: drill.dimension,
      value: drill.value || undefined,
      keyword: drill.keyword.trim() || undefined,
      pageNo: drill.pageNo,
      pageSize: drill.pageSize,
    })
    drill.employees = result.employees
    drill.total = result.total
  } catch (err: unknown) {
    const detail = (err as { response?: { data?: { detail?: string } }; message?: string })?.response?.data?.detail
    drill.error = detail || (err as Error)?.message || '加载员工明细失败'
    drill.employees = []
    drill.total = 0
  } finally {
    drill.loading = false
  }
}

function openDrilldown(dimension: string, value: string, title: string) {
  drill.dimension = dimension
  drill.value = value
  drill.title = title
  drill.keyword = ''
  drill.pageNo = 1
  drill.total = 0
  drill.employees = []
  drill.error = ''
  drill.visible = true
  void loadDrill()
}

function searchDrill() {
  drill.pageNo = 1
  void loadDrill()
}

function changeDrillPage(page: number) {
  drill.pageNo = page
  void loadDrill()
}

function openDepartmentDetail(row: HrAnalyticsDepartmentBucket) {
  openDrilldown('departmentDetail', row.name, `${row.name} · 员工明细`)
}

function openStatusRow(row: HrAnalyticsBucket) {
  openDrilldown('status', row.label, `${row.label} · 员工明细`)
}

const total = computed(() => data.value?.summary.total || 0)

const percent = (count: number) => {
  if (!total.value) return 0
  return Math.round((count / total.value) * 1000) / 10
}

const barWidth = (count: number) => {
  const p = percent(count)
  if (count > 0 && p < 1.5) return '1.5%'
  return `${Math.min(p, 100)}%`
}

const sortedConstellations = computed(() =>
  [...(data.value?.constellations || [])].sort((a, b) => b.count - a.count),
)

const topConstellation = computed(() => sortedConstellations.value.find((item) => item.count > 0))

const coveredConstellations = computed(
  () => (data.value?.constellations || []).filter((item) => item.count > 0).length,
)

const topDepartment = computed(() => {
  const list = data.value?.departments || []
  const known = list.filter((item) => item.name !== '未填写')
  return known[0] || list[0]
})

const formatTime = (value: string | null) => {
  if (!value) return ''
  return value.replace('T', ' ').slice(0, 19)
}
</script>

<style scoped>
.hr-analytics {
  padding: 20px;
}

.page-header {
  margin-bottom: 20px;
}

.eyebrow {
  display: block;
  margin-bottom: 6px;
  color: #909399;
  font-size: 11px;
  letter-spacing: 0.6px;
  text-transform: uppercase;
}

.page-title {
  margin: 0 0 6px;
  color: var(--ink, #303133);
  font-size: 22px;
  font-weight: 600;
}

.page-subtitle {
  max-width: 760px;
  margin: 0;
  color: #606266;
  font-size: 13px;
  line-height: 1.7;
}

.analytics-loading {
  padding: 24px;
  border: 1px solid var(--line, #e5e7eb);
  border-radius: 12px;
  background: var(--surface, #fff);
}

.analytics-error {
  text-align: center;
  color: #909399;
}

.analytics-source {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px 18px;
  margin-bottom: 16px;
  padding: 10px 14px;
  border: 1px solid var(--line, #e5e7eb);
  border-radius: 10px;
  background: #f7f9fb;
  color: #606266;
  font-size: 12px;
}

.analytics-alert {
  margin-bottom: 16px;
}

.analytics-metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
  margin-bottom: 16px;
}

.analytics-metric {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  padding: 18px;
  border: 1px solid var(--line, #e5e7eb);
  border-radius: 12px;
  background: var(--surface, #fff);
  box-shadow: var(--shadow-soft, 0 4px 16px rgb(15 23 42 / 4%));
}

button.analytics-metric {
  font: inherit;
  text-align: left;
}

.analytics-metric.is-clickable {
  cursor: pointer;
  transition: border-color 0.18s ease, transform 0.18s ease, box-shadow 0.18s ease;
}

.analytics-metric.is-clickable:hover {
  border-color: rgb(45 119 108 / 45%);
  box-shadow: 0 6px 20px rgb(45 119 108 / 12%);
  transform: translateY(-1px);
}

.analytics-metric.is-clickable:focus-visible,
.analytics-bar-row.is-clickable:focus-visible {
  outline: 2px solid rgb(45 119 108 / 45%);
  outline-offset: 2px;
}

.analytics-metric:disabled {
  cursor: default;
  opacity: 0.75;
}

.analytics-metric > span {
  color: #909399;
  font-size: 12px;
}

.analytics-metric > strong {
  overflow: hidden;
  color: #2d776c;
  font-size: 28px;
  line-height: 1.15;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.analytics-metric > strong small {
  font-size: 14px;
  font-weight: 500;
}

.analytics-metric > strong.is-text {
  font-size: 20px;
}

.analytics-metric > em {
  color: #909399;
  font-size: 12px;
  font-style: normal;
}

.analytics-metric.is-success > strong {
  color: #1f9d6b;
}

.analytics-metric.is-warning > strong {
  color: #d88935;
}

.analytics-metric.is-primary {
  border-color: rgb(45 119 108 / 22%);
}

.analytics-grid-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.mt16 {
  margin-top: 16px;
}

.section-card {
  min-width: 0;
  padding: 20px;
  border: 1px solid var(--line, #e5e7eb);
  border-radius: 12px;
  background: var(--surface, #fff);
}

.section-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 16px;
}

.section-header h2 {
  margin: 0 0 4px;
  color: var(--ink, #303133);
  font-size: 15px;
  font-weight: 600;
}

.section-header p {
  margin: 0;
  color: #909399;
  font-size: 12px;
}

.analytics-bar-list {
  display: grid;
  gap: 12px;
}

.analytics-bar-list.is-large {
  gap: 16px;
}

.analytics-bar-list.is-large .bar-label {
  font-size: 14px;
}

.analytics-bar-list.is-large .bar-track {
  height: 14px;
}

.analytics-bar-row {
  display: grid;
  grid-template-columns: 96px minmax(0, 1fr) 116px;
  align-items: center;
  gap: 12px;
}

button.analytics-bar-row {
  width: 100%;
  margin: 0;
  padding: 3px 4px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
}

.analytics-bar-row.is-clickable {
  cursor: pointer;
  transition: background 0.16s ease;
}

.analytics-bar-row.is-clickable:hover {
  background: #f2f7f6;
}

.drill-table :deep(.el-table__row) {
  cursor: pointer;
}

.bar-label {
  overflow: hidden;
  color: #303133;
  font-size: 13px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.bar-label.is-top {
  color: #2d776c;
  font-weight: 600;
}

.bar-track {
  height: 10px;
  overflow: hidden;
  border-radius: 999px;
  background: #edf1f5;
}

.bar-fill {
  height: 100%;
  min-width: 2px;
  border-radius: 999px;
  transition: width 0.25s ease;
}

.bar-value {
  color: #303133;
  font-size: 13px;
  text-align: right;
  white-space: nowrap;
}

.bar-value small {
  color: #909399;
  font-size: 12px;
}

.tone-0 { background: #2d776c; }
.tone-1 { background: #d88935; }
.tone-2 { background: #3b82f6; }
.tone-3 { background: #8b5cf6; }
.tone-4 { background: #10b981; }
.tone-5 { background: #ef6b6b; }

.analytics-footnote {
  margin: 18px 0 0;
  color: #909399;
  font-size: 12px;
  line-height: 1.7;
}

.table-bar-cell {
  display: flex;
  align-items: center;
  gap: 10px;
}

.table-bar-cell .bar-track {
  flex: 1;
}

.table-bar-cell span {
  width: 44px;
  color: #606266;
  font-size: 12px;
  text-align: right;
}

.analytics-shortcuts {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.analytics-shortcuts button {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 14px 16px;
  border: 1px solid var(--line, #e5e7eb);
  border-radius: 10px;
  background: #f8fafb;
  color: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.18s ease, background 0.18s ease;
}

.analytics-shortcuts button:hover {
  border-color: rgb(45 119 108 / 40%);
  background: #f0f7f5;
}

.analytics-shortcuts strong {
  color: #303133;
  font-size: 13px;
}

.analytics-shortcuts small {
  color: #909399;
  font-size: 12px;
  line-height: 1.5;
}

.analytics-shortcuts b {
  align-self: flex-end;
  color: #909399;
  font-weight: 400;
}

@media (max-width: 1100px) {
  .analytics-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .analytics-grid-2,
  .analytics-shortcuts {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 640px) {
  .analytics-metrics {
    grid-template-columns: 1fr;
  }

  .analytics-bar-row {
    grid-template-columns: 76px minmax(0, 1fr) 96px;
    gap: 8px;
  }
}

.drill-toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 14px;
}

.drill-toolbar .el-input {
  max-width: 280px;
}

.drill-count {
  margin-left: auto;
  color: #606266;
  font-size: 13px;
  white-space: nowrap;
}

.drill-error {
  margin-bottom: 12px;
}

.drill-pagination {
  display: flex;
  justify-content: flex-end;
  margin-top: 14px;
}
</style>
