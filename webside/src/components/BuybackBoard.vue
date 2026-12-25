<template>
  <div class="bb-board" v-loading="loading">
    <!-- 回收行情看板，挂在「品牌型号 → 显卡」里：一个型号一张卡，平铺成一个网格，固定显示最近一次
         有报价的抓取。每次抓取都存成一份完整快照（后端 src/buyback.py），点卡片看那个型号每一次的价。
         数据由品牌型号页拉好传进来（型号表的「绑定行情」下拉用的是同一份）；卡片上标出绑了哪个型号，
         没绑的给「加入型号」，建型号这件事仍由页面做（emit add）。定时开关在「系统配置 → 回收行情」 -->
    <div v-if="cards.length" class="bb-grid">
      <!-- 卡片里还有「加入型号」按钮，按钮不能套按钮，所以卡片是 div + role=button -->
      <div v-for="r in cards" :key="r.model" role="button" tabindex="0" class="bb-card" :class="sparkClass(r.spark)"
        @click="openHistory(r)" @keydown.enter.self="openHistory(r)">
        <div class="card-head">
          <span class="card-name">{{ r.label }}<small v-if="r.vram">{{ r.vram }}</small></span>
          <span class="card-badge pcr-mono" :class="badgeClass(r)">
            <template v-if="r.change">{{ r.change > 0 ? '▲' : '▼' }} {{ Math.abs(r.change).toLocaleString() }}</template>
            <template v-else>{{ r.prev_price == null ? t('buyback.new') : trendText(r.trend) }}</template>
          </span>
        </div>
        <div class="card-cny pcr-mono">
          {{ wholeMoney(r.price) }}<small v-if="r.is_floor" class="floor">{{ t('buyback.floor') }}</small>
        </div>
        <div class="card-jpy pcr-mono">
          {{ r.price_jpy == null ? '—' : wholeMoney(r.price_jpy, 'JPY') }}<small v-if="r.is_floor && r.price_jpy != null" class="floor">{{ t('buyback.floor') }}</small>
        </div>
        <div class="card-bind">
          <span v-if="bound[r.model]" class="bind-tag" :title="t('buyback.boundHint')">
            <el-icon><Link /></el-icon>{{ bound[r.model].join(' / ') }}
          </span>
          <el-button v-else size="small" text type="primary" :icon="Plus" :loading="adding === r.model"
            class="bind-add" @click.stop="emit('add', r)">{{ t('buyback.addModel') }}</el-button>
        </div>
        <!-- 走势：近 30 天每次获取的价，一次一个点（后端 buyback._spark），贴着卡片底边通栏画成面积图。
             颜色跟着卡片的 is-up / is-down 走（currentColor），价一直没变就是一条平线 -->
        <svg class="spark" viewBox="0 0 100 28" preserveAspectRatio="none">
          <template v-if="r.spark.length">
            <polygon :points="sparkArea(r.spark)" />
            <polyline :points="sparkPoints(r.spark)" vector-effect="non-scaling-stroke" />
          </template>
        </svg>
      </div>
    </div>
    <el-empty v-else-if="!loading" :description="t('buyback.empty')" :image-size="80" />

    <!-- 一个型号在每一次抓取里的价 -->
    <el-dialog v-model="historyOpen" :title="historyRow ? historyRow.label : ''" :width="isMobile ? '94vw' : '640px'" append-to-body>
      <div v-loading="historyLoading">
        <EChart v-if="historyItems.length" :option="historyOption" :height="isMobile ? '200px' : '240px'" />
        <el-table :data="historyDesc" size="small" max-height="300" class="history-table">
          <el-table-column :label="t('buyback.fetchedTime')" min-width="150">
            <template #default="{ row }"><span class="pcr-mono">{{ shortTime(row.fetched_at) }}</span></template>
          </el-table-column>
          <el-table-column :label="t('buyback.colPrice')" min-width="110" align="right">
            <template #default="{ row }">
              <span class="pcr-mono">{{ wholeMoney(row.price) }}</span><small v-if="row.is_floor" class="floor">{{ t('buyback.floor') }}</small>
            </template>
          </el-table-column>
          <template #empty><span class="pcr-dim">{{ t('common.noData') }}</span></template>
        </el-table>
      </div>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { Link, Plus } from '@element-plus/icons-vue'
import { buybackApi } from '@/api'
import { wholeMoney } from '@/utils/format'
import { INK, tooltipStyle } from '@/utils/chartTheme.js'
import EChart from '@/components/EChart.vue'
import { useIsMobile } from '@/composables/useIsMobile'

const { t, te } = useI18n()
const { isMobile } = useIsMobile()

const props = defineProps({
  // /buyback/board 的 items，原样传进来
  items: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  // 行情型号键 → 绑了它的字典型号名
  bound: { type: Object, default: () => ({}) },
  // 正在「加入型号」的那个行情型号键，按钮转圈用
  adding: { type: String, default: '' }
})
const emit = defineEmits(['add'])

// 「较上次」比的是前一次有报价的抓取；那次里没有这个型号就标「新」
const items = computed(() => props.items.map((r) => ({
  ...r,
  change: r.price != null && r.prev_price != null ? r.price - r.prev_price : null
})))

// 卡片的顺序：按系列（顺序同对方页面，组是后端分好的 buyback.series），同系列里价高的在前——
// 最常找的是旗舰卡。不分组、不加段头，就是一个网格
const SERIES_ORDER = ['rtx50', 'rtx40', 'rtx30', 'other', 'professional']
const seriesRank = (s) => {
  const i = SERIES_ORDER.indexOf(s)
  return i < 0 ? SERIES_ORDER.length : i
}
const cards = computed(() => [...items.value].sort((a, b) =>
  seriesRank(a.series) - seriesRank(b.series) || (b.price ?? -1) - (a.price ?? -1)))

const trendText = (v) => (v && te('buyback.trend.' + v) ? t('buyback.trend.' + v) : v || '')
// 走势小图的点：横轴按时间（抓取间隔可能不均，比如中间停过），纵轴按这一张卡自己的高低撑满；
// 只有一个点或价一直没变时是一条偏下的平线——放在正中的话底下那块填色占掉半张卡，太重
const sparkTs = (v) => new Date(String(v).replace(' ', 'T')).getTime()
function sparkPoints(pts) {
  const xs = pts.map((p) => sparkTs(p[0]))
  const ys = pts.map((p) => p[1])
  const x0 = Math.min(...xs)
  const xr = Math.max(...xs) - x0
  const y0 = Math.min(...ys)
  const yr = Math.max(...ys) - y0
  const coords = pts.map((_, i) => [
    xr ? ((xs[i] - x0) / xr) * 100 : (i ? 100 : 0),
    yr ? 26 - ((ys[i] - y0) / yr) * 24 : 20
  ])
  if (coords.length === 1) coords.push([100, coords[0][1]])
  return coords.map(([x, y]) => `${x.toFixed(2)},${y.toFixed(2)}`).join(' ')
}
// 面积图：折线两端各垂一条到底边，围成一块
const sparkArea = (pts) => `0,28 ${sparkPoints(pts)} 100,28`
const sparkClass = (pts) => {
  if (pts.length < 2) return ''
  const d = pts[pts.length - 1][1] - pts[0][1]
  return d > 0 ? 'is-up' : d < 0 ? 'is-down' : ''
}
// 较上次的药丸：涨绿跌红，第一次出现的型号用强调色，没变就是灰的
const badgeClass = (r) => (r.change > 0 ? 'is-up' : r.change < 0 ? 'is-down' : r.prev_price == null ? 'is-new' : '')
// 时间是「YYYY-MM-DD HH:MM:SS」
const shortTime = (v) => (v ? String(v).slice(0, 16) : '')

// ── 单个型号的价格记录 ────────────────────────────────────────────────
const historyOpen = ref(false)
const historyRow = ref(null)
const historyItems = ref([])
const historyLoading = ref(false)
const historyDesc = computed(() => [...historyItems.value].reverse())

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

// 一次抓取一个点。带空格的时间 Safari 解析不了，换成 T
const ts = (v) => new Date(String(v).replace(' ', 'T')).getTime()
const historyOption = computed(() => {
  const pts = historyItems.value.filter((h) => h.price != null).map((h) => [ts(h.fetched_at), h.price])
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
      type: 'line', step: 'end', showSymbol: pts.length <= 30,
      data: pts,
      itemStyle: { color: '#5b8cff' },
      lineStyle: { width: 2 }
    }]
  }
})

</script>

<style scoped>
/* 一个型号一张卡：型号 + 较上次药丸 / 人民币大字 / 日元 / 贴底的走势面积图 */
.bb-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 14px; }
.bb-card {
  --spark: var(--pcr-accent);
  position: relative;
  display: flex;
  flex-direction: column;
  min-width: 0;
  padding: 16px 18px 0;
  overflow: hidden;
  border: 1px solid var(--pcr-border);
  border-radius: 12px;
  background: linear-gradient(180deg, rgba(255, 255, 255, 0.025), transparent 60%), var(--pcr-card);
  font: inherit;
  text-align: left;
  color: var(--pcr-text);
  cursor: pointer;
  transition: transform 0.15s, border-color 0.15s, box-shadow 0.15s;
}
.bb-card.is-up { --spark: var(--pcr-profit); }
.bb-card.is-down { --spark: var(--pcr-loss); }
.card-bind { display: flex; align-items: center; min-height: 24px; margin-top: 8px; }
.bind-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 100%;
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 12px;
  color: var(--pcr-accent);
  background: rgba(91, 140, 255, 0.12);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.bind-add { padding: 0 !important; height: 24px; }
.bb-card:focus-visible { outline: 2px solid var(--pcr-accent); outline-offset: 2px; }
@media (hover: hover) {
  .bb-card:hover {
    transform: translateY(-2px);
    border-color: rgba(91, 140, 255, 0.5);
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
  }
}

.card-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; min-height: 22px; }
.card-name {
  min-width: 0;
  font-size: 14px;
  font-weight: 600;
  letter-spacing: 0.2px;
  color: var(--pcr-text-dim);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.card-name small { margin-left: 6px; font-size: 12px; font-weight: 400; }
.card-badge {
  flex: none;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
  line-height: 18px;
  white-space: nowrap;
  color: var(--pcr-text-dim);
  background: rgba(255, 255, 255, 0.06);
}
.card-badge.is-up { color: var(--pcr-profit); background: rgba(74, 222, 128, 0.12); }
.card-badge.is-down { color: var(--pcr-loss); background: rgba(248, 113, 113, 0.12); }
.card-badge.is-new { color: var(--pcr-accent); background: rgba(91, 140, 255, 0.14); }

.card-cny {
  margin-top: 12px;
  font-size: 28px;
  font-weight: 700;
  line-height: 1.1;
  font-variant-numeric: tabular-nums;
  color: var(--pcr-text);
}
.card-jpy { margin-top: 4px; font-size: 13px; color: #f5a623; font-variant-numeric: tabular-nums; }
.floor { margin-left: 3px; font-size: 12px; font-weight: 400; color: var(--pcr-text-dim); }

/* 走势贴底通栏：左右抵掉卡片的内边距 */
.spark { display: block; width: calc(100% + 36px); height: 44px; margin: 8px -18px 0; }
.spark polygon { fill: var(--spark); fill-opacity: 0.14; stroke: none; }
.spark polyline { fill: none; stroke: var(--spark); stroke-width: 1.75; stroke-linejoin: round; stroke-linecap: round; }

.history-table { margin-top: 12px; }

/* 手机两列：360px 宽减去两侧内边距后一张卡一百五十来像素，字小一号、药丸挪到型号下面 */
@media (max-width: 768px) {
  .bb-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
  .bb-card { padding: 12px 12px 0; border-radius: 10px; }
  .card-head { flex-direction: column; align-items: flex-start; gap: 6px; }
  .card-name { max-width: 100%; font-size: 13px; }
  .card-cny { margin-top: 8px; font-size: 20px; }
  .card-jpy { font-size: 12px; }
  .spark { width: calc(100% + 24px); height: 34px; margin: 8px -12px 0; }
}
</style>
