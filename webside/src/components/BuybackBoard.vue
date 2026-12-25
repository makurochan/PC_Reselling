<template>
  <div class="bb-page" v-loading="loading">
    <!-- 顶部一条：看板是哪儿来的、什么时候抓的，右边是定时开关和「立即获取」。
         抓取规则（为什么定时、怎么存）在后端 src/buyback.py -->
    <div class="bb-hero">
      <div class="hero-main">
        <div class="hero-title">
          {{ t('buyback.board') }}
          <small class="pcr-dim">{{ t('buyback.models', { n: items.length }) }}</small>
        </div>
        <div class="hero-sub pcr-dim">
          {{ t('buyback.boardHint') }}
          · <a :href="sourceUrl" target="_blank" rel="noopener noreferrer" class="src-link">cdgpu.cn ↗</a>
        </div>
        <div class="hero-sub pcr-dim pcr-mono">
          {{ fetchedAt ? t('buyback.fetchedAt', { time: fetchedAt }) : t('buyback.never') }}
        </div>
      </div>
      <div class="hero-side">
        <div class="sched">
          <div class="sched-text">
            <span>{{ t('buyback.schedule') }}</span>
            <small class="pcr-dim">{{ scheduleText }}</small>
            <small v-if="schedule.last_error" class="sched-error">{{ t('fx.scheduleError', { msg: schedule.last_error }) }}</small>
            <small v-else-if="upstreamEmpty" class="sched-warn">{{ t('buyback.upstreamEmpty', { status: schedule.last_result.status }) }}</small>
          </div>
          <el-switch v-model="schedule.enabled" @change="saveSchedule" />
        </div>
        <el-button type="primary" :icon="Download" :loading="fetching" @click="fetchNow">{{ t('fx.fetchNow') }}</el-button>
      </div>
    </div>

    <div class="bb-tools">
      <el-radio-group v-model="seriesFilter" size="small" class="series-filter">
        <el-radio-button value="all">{{ t('buyback.all') }}</el-radio-button>
        <el-radio-button v-for="g in allGroups" :key="g.series" :value="g.series">{{ t('buyback.series.' + g.series) }}</el-radio-button>
      </el-radio-group>
      <el-input v-model="keyword" :prefix-icon="Search" clearable size="small" class="bb-search"
        :placeholder="t('buyback.search')" autocapitalize="off" autocorrect="off" spellcheck="false" />
    </div>

    <div v-if="groups.length" class="bb-groups">
      <el-card v-for="g in groups" :key="g.series" shadow="never" class="bb-group">
        <template #header>
          <div class="group-head">
            <span>{{ t('buyback.series.' + g.series) }}</span>
            <small class="pcr-dim">{{ t('buyback.colPrice') }} · {{ t('buyback.colChange') }}</small>
          </div>
        </template>
        <button v-for="r in g.items" :key="r.model" type="button" class="bb-row" @click="openHistory(r)">
          <span class="row-name">
            <b>{{ r.label }}</b>
            <small v-if="r.vram" class="pcr-dim">{{ r.vram }}</small>
          </span>
          <span class="row-price pcr-mono">
            {{ wholeMoney(r.price) }}<small v-if="r.is_floor" class="floor">{{ t('buyback.floor') }}</small>
          </span>
          <span class="row-change pcr-mono" :class="changeClass(r)">
            <template v-if="r.change">{{ r.change > 0 ? '▲' : '▼' }}{{ Math.abs(r.change).toLocaleString() }}</template>
            <template v-else>{{ trendText(r.trend) }}</template>
            <small class="pcr-dim">{{ t('buyback.since', { date: shortDate(r.first_seen_at) }) }}</small>
          </span>
        </button>
      </el-card>
    </div>
    <el-empty v-else-if="!loading" :description="items.length ? t('common.noData') : t('buyback.empty')" :image-size="80" />

    <div v-if="items.length" class="bb-foot pcr-dim">{{ t('buyback.footnote') }}</div>

    <!-- 一个型号的价段：价没变只推最后看到的时间，变了才新开一段，所以每段就是「这个价挂了多久」 -->
    <el-dialog v-model="historyOpen" :title="historyRow ? historyRow.label : ''" :width="isMobile ? '94vw' : '640px'" append-to-body>
      <div v-loading="historyLoading">
        <EChart v-if="historyItems.length" :option="historyOption" :height="isMobile ? '200px' : '240px'" />
        <el-table :data="[...historyItems].reverse()" size="small" class="history-table">
          <el-table-column :label="t('buyback.colPrice')" min-width="110" align="right">
            <template #default="{ row }">
              <span class="pcr-mono">{{ wholeMoney(row.price) }}</span><small v-if="row.is_floor" class="floor">{{ t('buyback.floor') }}</small>
            </template>
          </el-table-column>
          <el-table-column :label="t('buyback.period')" min-width="220">
            <template #default="{ row }">
              <span class="pcr-mono">{{ shortTime(row.first_seen_at) }} ~ {{ shortTime(row.last_seen_at) }}</span>
            </template>
          </el-table-column>
          <template #empty><span class="pcr-dim">{{ t('common.noData') }}</span></template>
        </el-table>
      </div>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { Download, Search } from '@element-plus/icons-vue'
import { buybackApi } from '@/api'
import { ElMessage } from '@/utils/notify'
import { wholeMoney } from '@/utils/format'
import { INK, tooltipStyle } from '@/utils/chartTheme.js'
import EChart from '@/components/EChart.vue'
import { useIsMobile } from '@/composables/useIsMobile'

const { t, te } = useI18n()
const { isMobile } = useIsMobile()

const loading = ref(false)
const fetching = ref(false)
const items = ref([])
const fetchedAt = ref(null)
const sourceUrl = ref('https://cdgpu.cn/')
const schedule = ref({ enabled: true })

// 分组顺序同对方页面；组是后端按型号名分好的（buyback.series），这里只排版
const SERIES_ORDER = ['rtx50', 'rtx40', 'rtx30', 'other', 'professional']
const seriesFilter = ref('all')
const keyword = ref('')

// 搜索与对方页面一样不分大小写、不看空格符号：输 4090d 能找到 RTX 4090 D
const norm = (s) => String(s || '').toUpperCase().replace(/[^A-Z0-9一-鿿]/g, '')

function grouped(rows) {
  return SERIES_ORDER
    .map((series) => ({
      series,
      // 组内按价从高到低：看板上最常找的是旗舰卡
      items: rows.filter((r) => r.series === series).sort((a, b) => (b.price ?? -1) - (a.price ?? -1))
    }))
    .filter((g) => g.items.length)
}

const allGroups = computed(() => grouped(items.value))
const groups = computed(() => {
  const kw = norm(keyword.value)
  return grouped(items.value.filter((r) =>
    (seriesFilter.value === 'all' || r.series === seriesFilter.value) && (!kw || r.model.includes(kw))))
})

const trendText = (v) => (v && te('buyback.trend.' + v) ? t('buyback.trend.' + v) : v || '')
const changeClass = (r) => (r.change > 0 ? 'is-up' : r.change < 0 ? 'is-down' : '')
// 时间是「YYYY-MM-DD HH:MM:SS」
const shortDate = (v) => (v ? String(v).slice(5, 10) : '')
const shortTime = (v) => (v ? String(v).slice(0, 16) : '')

const scheduleText = computed(() => {
  const sc = schedule.value || {}
  if (!sc.enabled) return t('fx.scheduleOff')
  const parts = []
  if (sc.next_run) parts.push(t('fx.scheduleNext', { time: String(sc.next_run).slice(5, 16) }))
  if (fetchedAt.value) parts.push(t('fx.scheduleLast', { time: String(fetchedAt.value).slice(5, 16) }))
  return parts.join(' · ') || t('buyback.scheduleHint')
})
// 抓成功了但对方这会儿没有有效报价（凌晨还没更新、撤下了）：不是失败，但看板停在上一次，得说一声
const upstreamEmpty = computed(() => schedule.value.last_result && !schedule.value.last_result.count)

function apply(res) {
  // 「较上次」只在上一段的价能比时给；第一次抓到的型号没有上一段
  items.value = res.items.map((r) => ({
    ...r,
    change: r.price != null && r.prev_price != null ? r.price - r.prev_price : null
  }))
  fetchedAt.value = res.fetched_at
  sourceUrl.value = res.source_url || sourceUrl.value
  schedule.value = res.schedule
}

async function load() {
  loading.value = true
  try {
    apply(await buybackApi.board())
  } catch { /* 拦截器已提示 */ } finally {
    loading.value = false
  }
}

async function fetchNow() {
  fetching.value = true
  try {
    const res = await buybackApi.fetch()
    apply(res)
    if (res.count) ElMessage.success(t('buyback.fetchDone', { n: res.count, changed: res.changed }))
    else ElMessage.warning(t('buyback.upstreamEmpty', { status: res.status }))
  } catch { /* 拦截器已提示 */ } finally {
    fetching.value = false
  }
}

async function saveSchedule() {
  try {
    schedule.value = (await buybackApi.setConfig({ schedule: schedule.value.enabled })).schedule
    ElMessage.success(t('common.saved'))
  } catch {
    schedule.value.enabled = !schedule.value.enabled
  }
}

// ── 单个型号的价段 ────────────────────────────────────────────────────
const historyOpen = ref(false)
const historyRow = ref(null)
const historyItems = ref([])
const historyLoading = ref(false)

async function openHistory(row) {
  historyRow.value = row
  historyItems.value = []
  historyOpen.value = true
  historyLoading.value = true
  try {
    historyItems.value = (await buybackApi.history(row.model)).items
  } catch { /* 拦截器已提示 */ } finally {
    historyLoading.value = false
  }
}

// 阶梯线：每段从第一次看到画到最后一次看到。带空格的时间 Safari 解析不了，换成 T
const ts = (v) => new Date(String(v).replace(' ', 'T')).getTime()
const historyOption = computed(() => {
  const pts = []
  for (const h of historyItems.value) {
    if (h.price == null) continue
    pts.push([ts(h.first_seen_at), h.price], [ts(h.last_seen_at), h.price])
  }
  return {
    backgroundColor: 'transparent',
    textStyle: { color: INK.primary },
    tooltip: { trigger: 'axis', ...tooltipStyle, valueFormatter: (v) => wholeMoney(v) },
    grid: { left: 4, right: 12, bottom: 4, top: 16, containLabel: true },
    xAxis: {
      type: 'time',
      axisLine: { lineStyle: { color: INK.axis } },
      axisLabel: { color: INK.muted, fontSize: 11, formatter: '{MM}-{dd}' }
    },
    yAxis: {
      type: 'value',
      scale: true,
      axisLine: { show: false },
      splitLine: { lineStyle: { color: INK.grid } },
      axisLabel: { color: INK.muted, fontSize: 11 }
    },
    series: [{
      type: 'line', step: 'end', showSymbol: pts.length <= 2,
      data: pts,
      itemStyle: { color: '#5b8cff' },
      lineStyle: { width: 2 }
    }]
  }
})

onMounted(load)
</script>

<style scoped>
.bb-hero {
  display: flex;
  align-items: center;
  gap: 24px;
  padding: 20px 24px;
  margin-bottom: 16px;
  border: 1px solid var(--pcr-border);
  border-radius: 10px;
  background:
    radial-gradient(120% 140% at 0% 0%, rgba(91, 140, 255, 0.16), transparent 55%),
    var(--pcr-card);
}
.hero-main { flex: 1 1 auto; min-width: 0; }
.hero-title { font-size: 20px; font-weight: 600; color: var(--pcr-text); margin-bottom: 6px; }
.hero-title small { font-size: 13px; font-weight: 400; margin-left: 8px; }
.hero-sub { font-size: 12px; line-height: 1.7; }
.src-link { color: var(--pcr-accent); text-decoration: none; }
.hero-side { flex: none; display: flex; align-items: center; gap: 16px; padding-left: 24px; border-left: 1px solid var(--pcr-border); }
.sched { display: flex; align-items: center; gap: 12px; }
.sched-text { display: flex; flex-direction: column; gap: 2px; font-size: 14px; color: var(--pcr-text); }
.sched-text small { font-size: 12px; }
.sched-error { color: var(--el-color-danger); }
.sched-warn { color: #f5a623; }

.bb-tools { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 16px; }
.bb-search { width: 220px; }

.bb-groups { display: grid; grid-template-columns: repeat(auto-fill, minmax(420px, 1fr)); gap: 16px; align-items: start; }
.bb-group :deep(.el-card__body) { padding: 4px 0; }
.group-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.group-head small { font-size: 12px; }

/* 一行一个型号：名字 —— 价 —— 较上次；整行可点，打开价段记录 */
.bb-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto 120px;
  align-items: center;
  gap: 12px;
  width: 100%;
  padding: 10px 20px;
  border: none;
  border-bottom: 1px solid var(--pcr-border);
  background: transparent;
  font: inherit;
  text-align: left;
  color: var(--pcr-text);
  cursor: pointer;
  transition: background-color 0.15s;
}
.bb-row:last-child { border-bottom: none; }
.bb-row:hover { background: rgba(91, 140, 255, 0.08); }
.row-name { display: flex; align-items: baseline; gap: 6px; min-width: 0; }
.row-name b { font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.row-name small { font-size: 12px; }
.row-price { font-size: 16px; font-weight: 600; text-align: right; white-space: nowrap; }
.floor { margin-left: 2px; font-size: 12px; font-weight: 400; color: var(--pcr-text-dim); }
.row-change { display: flex; flex-direction: column; align-items: flex-end; font-size: 13px; color: var(--pcr-text-dim); white-space: nowrap; }
.row-change small { font-size: 11px; }
.row-change.is-up { color: var(--pcr-profit); }
.row-change.is-down { color: var(--pcr-loss); }

.bb-foot { margin-top: 12px; font-size: 12px; }
.history-table { margin-top: 12px; }

@media (max-width: 768px) {
  .bb-hero { flex-direction: column; align-items: stretch; gap: 14px; padding: 16px; }
  .hero-side { padding: 12px 0 0; border-left: none; border-top: 1px solid var(--pcr-border); justify-content: space-between; flex-wrap: wrap; }
  .bb-search { width: 100%; }
  .series-filter { width: 100%; overflow-x: auto; flex-wrap: nowrap; }
  .bb-groups { grid-template-columns: minmax(0, 1fr); }
  .bb-row { grid-template-columns: minmax(0, 1fr) auto 84px; padding: 10px 14px; gap: 8px; }
}
</style>
