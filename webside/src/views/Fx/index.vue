<template>
  <div class="fx-page" v-loading="loading">
    <!-- 二级菜单：el-tabs 只当标签条用，内容在下面按 tab 自己渲染（同包裹回款 / 系统配置页）。
         「外部接口」要管理员，普通用户这一项整个不出现 -->
    <el-tabs v-model="tab" class="fx-tabs pcr-touch-tabs">
      <el-tab-pane v-for="s in sections" :key="s.name" :name="s.name">
        <template #label>
          <span class="tab-label"><el-icon><component :is="s.icon" /></el-icon>{{ t(s.labelKey) }}</span>
        </template>
      </el-tab-pane>
    </el-tabs>

    <template v-if="tab === 'rate'">
      <!-- 顶部一条：今日汇率是这一页最常看的数，单独放大；右边几格是走势图那段区间的
           高 / 低 / 涨跌，跟着图的区间切换，不另外请求 -->
      <div class="fx-hero">
        <div class="hero-main">
          <div class="hero-label">
            {{ t('fx.today') }}
            <span v-if="today" class="hero-source">{{ sourceLabel(today.source) }}</span>
          </div>
          <div class="hero-rate pcr-mono">
            <b>{{ today ? formatRate(today.rate) : '—' }}</b>
            <span class="hero-unit">{{ t('fx.perUnit', { unit: RATE_UNIT }) }}</span>
          </div>
          <div v-if="today" class="hero-sub pcr-dim pcr-mono">
            {{ t('fx.inverse', { v: inverseRate(today.rate) }) }} · {{ today.rate_date }}
            <span v-if="today.stale" class="hero-stale">{{ t('fx.stale', { date: today.rate_date }) }}</span>
          </div>
        </div>
        <div class="hero-stats">
          <div class="hs">
            <span class="hs-label">{{ t('fx.rangeHigh') }}</span>
            <b class="pcr-mono">{{ trendStats ? formatRate(trendStats.high) : '—' }}</b>
          </div>
          <div class="hs">
            <span class="hs-label">{{ t('fx.rangeLow') }}</span>
            <b class="pcr-mono">{{ trendStats ? formatRate(trendStats.low) : '—' }}</b>
          </div>
          <div class="hs">
            <span class="hs-label">{{ t('fx.rangeChange') }}</span>
            <b v-if="trendStats" class="pcr-mono" :class="trendStats.change > 0 ? 'is-up' : trendStats.change < 0 ? 'is-down' : ''">
              {{ trendStats.change > 0 ? '▲' : trendStats.change < 0 ? '▼' : '' }}{{ Math.abs(trendStats.change).toFixed(4) }}
              <small>{{ trendStats.pct >= 0 ? '+' : '' }}{{ trendStats.pct.toFixed(2) }}%</small>
            </b>
            <b v-else>—</b>
          </div>
          <div class="hs-foot pcr-dim">{{ t('fx.rangeDays', { n: trendDays }) }}</div>
        </div>
      </div>

      <div class="fx-main">
        <el-card shadow="never" class="trend-card">
          <template #header>
            <!-- 线画的是库里存下的中行牌价、当前选中的那一列，标出来免得换了列还以为是同一条线 -->
            <div class="card-head">
              <span>{{ t('fx.trend') }}<small v-if="trendSource" class="pcr-dim head-note">{{ sourceLabel(trendSource) }}</small></span>
              <el-radio-group v-model="trendDays" size="small">
                <el-radio-button v-for="d in TREND_RANGES" :key="d" :value="d">{{ t('fx.rangeDays', { n: d }) }}</el-radio-button>
              </el-radio-group>
            </div>
          </template>
          <EChart v-if="trendAll.length" :option="trendOption" :height="isMobile ? '240px' : '340px'" />
          <el-empty v-else :description="t('common.noData')" :image-size="80" />
        </el-card>

        <!-- 两个金额框哪边都能输，另一边跟着算。汇率不给选也不给改：一律按最新的今日汇率
             （与顶部那个大数是同一个），夹在两个框中间标出来，出处放在卡片标题右边 -->
        <el-card shadow="never" class="calc-card">
          <template #header>
            <div class="card-head">
              <span>{{ t('fx.calc') }}</span>
              <small v-if="today" class="pcr-dim calc-src">
                {{ today.rate_date.slice(5) }} · {{ sourceLabel(today.source) }}<template v-if="today.stale"> {{ t('fx.stale', { date: today.rate_date }) }}</template>
              </small>
            </div>
          </template>
          <!-- 日元按「万 + 零头」分两格输，照着「117万1500」的念法填：前一格是万，后一格是万以下的
               日元原数（不再乘一千）。零头那格空着就只按万算 -->
          <div class="amt">
            <span class="amt-cur">JPY</span>
            <el-input-number v-model="calcWan" :min="0" :controls="false" inputmode="decimal"
              placeholder="0" class="amt-input" @input="onJpyPart('wan', $event)" />
            <span class="amt-unit">{{ t('fx.unitWan') }}</span>
            <el-input-number v-model="calcRest" :min="0" :precision="0" :controls="false" inputmode="numeric"
              placeholder="0" class="amt-input amt-input--rest" @input="onJpyPart('rest', $event)" />
            <span class="amt-unit">{{ t('fx.unitYen') }}</span>
          </div>
          <div class="amt-total pcr-mono">{{ calcJpy == null ? '' : jpy(calcJpy) }}</div>
          <div class="amt-rate">
            <span class="amt-rate-pill pcr-mono">
              <el-icon><Sort /></el-icon>
              {{ RATE_UNIT }} {{ t('currency.JPY_short') }} = <b>{{ today ? formatRate(today.rate) : '—' }}</b> {{ t('currency.CNY_short') }}
            </span>
          </div>
          <div class="amt">
            <span class="amt-cur amt-cur--cny">CNY</span>
            <el-input-number v-model="calcCny" :min="0" :precision="2" :controls="false" inputmode="decimal"
              placeholder="0" class="amt-input" @input="onCny" />
          </div>

          <!-- 常用金额速查：看一眼就知道几个整数价位折多少，点一行把它填进上面的日元框 -->
          <div class="quick">
            <div class="quick-head">{{ t('fx.calcQuick') }}</div>
            <div class="quick-list">
              <button v-for="r in quickRows" :key="r.jpy" type="button" class="quick-row"
                :class="{ 'is-on': calcJpy === r.jpy }" @click="pickQuick(r.jpy)">
                <span class="pcr-mono quick-jpy">{{ jpy(r.jpy) }}</span>
                <span class="pcr-mono quick-cny">{{ r.cny == null ? '—' : cny(r.cny) }}</span>
              </button>
            </div>
          </div>
        </el-card>
      </div>

      <el-card shadow="never" class="config-card">
        <template #header>
          <div class="card-head"><span>{{ t('settings.tabFx') }}</span></div>
        </template>
        <div class="cfg-grid">
          <div class="cfg-cell">
            <span class="cfg-title">{{ t('fx.source') }}</span>
            <el-select v-model="config.source" class="cfg-select" @change="saveConfig">
              <el-option v-for="a in config.available" :key="a.key" :label="a.label" :value="a.key" />
            </el-select>
          </div>
          <div class="cfg-cell cfg-cell--switch">
            <div>
              <span class="cfg-title">{{ t('fx.autoFetch') }}</span>
              <small class="pcr-dim">{{ t('fx.autoFetchHint') }}</small>
            </div>
            <el-switch v-model="config.auto_fetch" @change="saveConfig" />
          </div>
          <div class="cfg-cell cfg-cell--switch">
            <div>
              <span class="cfg-title">{{ t('fx.schedule') }}</span>
              <small class="pcr-dim">{{ scheduleText }}</small>
              <small v-if="config.schedule.last_error" class="sched-error">{{ t('fx.scheduleError', { msg: config.schedule.last_error }) }}</small>
            </div>
            <el-switch v-model="config.schedule.enabled" @change="saveConfig" />
          </div>
          <div class="cfg-cell">
            <span class="cfg-title">{{ t('fx.cachedRange') }}</span>
            <small class="pcr-dim pcr-mono">
              {{ t('fx.cachedCount', { n: config.cached_count }) }}
              <template v-if="config.cached_range?.min_date"><br />{{ config.cached_range.min_date }} ~ {{ config.cached_range.max_date }}</template>
            </small>
          </div>
        </div>
      </el-card>
    </template>

    <!-- 给其他系统调用的接口（后端 api/open_api.py）：一个系统一把 UUID 密钥，按系统记调用数。
         管密钥要管理员，普通用户这张卡整个不出现 -->
    <el-card v-if="tab === 'open' && auth.isAdmin" shadow="never" class="open-card">
      <template #header>
        <div class="quotes-head">
          <span>{{ t('fx.openApi') }} <small class="pcr-dim">{{ t('fx.openApiHint') }}</small></span>
          <el-button size="small" type="primary" :icon="Plus" @click="addKey">{{ t('fx.openKeyAdd') }}</el-button>
        </div>
      </template>
      <div class="open-usage">
        <span class="pcr-mono open-url">GET {{ openApiUrl }}</span>
        <el-button size="small" link type="primary" class="ml" @click="copy(openApiUrl)">{{ t('common.copy') }}</el-button>
        <div class="pcr-dim open-help">{{ t('fx.openKeyUsage') }}</div>
      </div>

      <!-- 七列在手机上排不下，换成一个系统一块：同一份数据、同一组操作 -->
      <div v-if="isMobile" class="quote-list">
        <div v-for="k in openKeys" :key="k.id" class="quote-item" :class="{ 'is-off': !k.is_active }">
          <div class="key-head">
            <b>{{ k.name }}</b>
            <el-switch v-model="k.is_active" size="small" @change="toggleKey(k)" />
          </div>
          <div class="key-line">
            <span class="pcr-mono open-url">{{ k.api_key }}</span>
            <el-button size="small" link type="primary" class="ml" @click="copy(k.api_key)">{{ t('common.copy') }}</el-button>
          </div>
          <div class="pcr-dim key-stats">
            {{ t('fx.openKeyToday') }} {{ k.calls_today }} · {{ t('fx.openKeyTotal') }} {{ k.calls_total }}
            · {{ t('fx.openKeyLast') }} {{ k.last_called_at || '—' }}
          </div>
          <div class="key-actions">
            <el-button size="small" link @click="renameKey(k)">{{ t('fx.openKeyRename') }}</el-button>
            <el-button size="small" link @click="resetKey(k)">{{ t('fx.openKeyReset') }}</el-button>
            <el-button size="small" link type="danger" @click="removeKey(k)">{{ t('common.delete') }}</el-button>
          </div>
        </div>
        <el-empty v-if="!openKeys.length" :description="t('fx.openKeyEmpty')" :image-size="60" />
      </div>
      <el-table v-else :data="openKeys" size="small" :row-class-name="({ row }) => row.is_active ? '' : 'is-off'">
        <el-table-column :label="t('fx.openKeyName')" prop="name" min-width="120" />
        <el-table-column :label="t('fx.openKey')" min-width="340">
          <template #default="{ row }">
            <span class="pcr-mono">{{ row.api_key }}</span>
            <el-button size="small" link type="primary" class="ml" @click="copy(row.api_key)">{{ t('common.copy') }}</el-button>
          </template>
        </el-table-column>
        <el-table-column :label="t('fx.openKeyToday')" prop="calls_today" width="80" align="right" />
        <el-table-column :label="t('fx.openKeyTotal')" prop="calls_total" width="90" align="right" />
        <el-table-column :label="t('fx.openKeyLast')" min-width="160">
          <template #default="{ row }">{{ row.last_called_at || '—' }}</template>
        </el-table-column>
        <el-table-column :label="t('fx.openKeyActive')" width="70" align="center">
          <template #default="{ row }"><el-switch v-model="row.is_active" size="small" @change="toggleKey(row)" /></template>
        </el-table-column>
        <el-table-column width="190" align="right">
          <template #default="{ row }">
            <el-button size="small" link @click="renameKey(row)">{{ t('fx.openKeyRename') }}</el-button>
            <el-button size="small" link @click="resetKey(row)">{{ t('fx.openKeyReset') }}</el-button>
            <el-button size="small" link type="danger" @click="removeKey(row)">{{ t('common.delete') }}</el-button>
          </template>
        </el-table-column>
        <template #empty><span class="pcr-dim">{{ t('fx.openKeyEmpty') }}</span></template>
      </el-table>
    </el-card>

    <!-- 定时抓下来的中行牌价，永久保存。中行不公开历史，这张表就是唯一的记录 -->
    <el-card v-if="tab === 'quotes'" shadow="never" class="quotes-card">
      <template #header>
        <div class="quotes-head">
          <span>{{ t('fx.quotes') }} <small class="pcr-dim">{{ t('fx.quoteCount', { n: quoteTotal }) }}</small></span>
          <div class="quotes-tools">
            <el-date-picker v-model="quoteDate" type="date" value-format="YYYY-MM-DD" size="small" clearable
              :placeholder="t('fx.queryDate')" :editable="!isTouch" class="quotes-date" @change="reloadQuotes" />
            <el-button size="small" type="primary" :icon="Download" :loading="fetching" @click="fetchNow">{{ t('fx.fetchNow') }}</el-button>
          </div>
        </div>
      </template>

      <!-- 六列在手机上排不下，换成一条一块：同一批数据、同一个分页，只是另一种排法 -->
      <div v-if="isMobile" class="quote-list" v-loading="quotesLoading">
        <div v-for="q in quotes" :key="q.id" class="quote-item">
          <div class="quote-time pcr-mono">{{ q.published_at }}</div>
          <div class="quote-grid">
            <div v-for="c in QUOTE_COLS" :key="c" :class="{ 'is-live': c === liveCol }">
              <span class="pcr-dim">{{ t('fx.quoteCol.' + c) }}</span>
              <b class="pcr-mono">{{ q[c] == null ? '—' : formatRate(q[c]) }}</b>
            </div>
          </div>
        </div>
        <el-empty v-if="!quotes.length && !quotesLoading" :description="t('common.noData')" :image-size="60" />
      </div>
      <el-table v-else :data="quotes" v-loading="quotesLoading" size="small">
        <el-table-column :label="t('fx.publishedAt')" prop="published_at" min-width="160" />
        <el-table-column v-for="c in QUOTE_COLS" :key="c" :label="t('fx.quoteCol.' + c)" min-width="100" align="right"
          :class-name="c === liveCol ? 'is-live' : ''">
          <template #default="{ row }"><span class="pcr-mono">{{ row[c] == null ? '—' : formatRate(row[c]) }}</span></template>
        </el-table-column>
        <template #empty><span class="pcr-dim">{{ t('common.noData') }}</span></template>
      </el-table>

      <div v-if="quoteTotal > quotePageSize" class="pager">
        <el-pagination
          v-model:current-page="quotePage"
          :page-size="quotePageSize"
          :total="quoteTotal"
          :layout="isMobile ? 'prev, pager, next' : 'total, prev, pager, next'"
          :pager-count="isMobile ? 5 : 7"
          background
          @current-change="loadQuotes"
        />
      </div>
    </el-card>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { Connection, Download, Plus, Sort, Tickets, TrendCharts } from '@element-plus/icons-vue'
import { ElMessageBox } from 'element-plus'
import { fxApi } from '@/api'
import { ElMessage } from '@/utils/notify'
import { RATE_UNIT, cny, formatRate, inverseRate, jpy } from '@/utils/format'
import { INK, tooltipStyle } from '@/utils/chartTheme.js'
import EChart from '@/components/EChart.vue'
import { useIsMobile, useIsTouch } from '@/composables/useIsMobile'
import { useAuthStore } from '@/stores/auth'

const { t } = useI18n()
const { isMobile } = useIsMobile()
const { isTouch } = useIsTouch()
const auth = useAuthStore()
const route = useRoute()
const router = useRouter()

const sections = computed(() => [
  { name: 'rate', labelKey: 'fx.tabRate', icon: TrendCharts },
  { name: 'quotes', labelKey: 'fx.quotes', icon: Tickets },
  ...(auth.isAdmin ? [{ name: 'open', labelKey: 'fx.openApi', icon: Connection }] : [])
])
// 在哪一块记在 URL 上，刷新还停在同一块；非管理员拿着 ?tab=open 的地址进来时退回第一块
const tab = ref(sections.value.some((s) => s.name === route.query.tab) ? route.query.tab : 'rate')
watch(tab, (v) => router.replace({ query: { ...route.query, tab: v } }))

const loading = ref(false)
const today = ref(null)
const trendAll = ref([])
const trendLoadedAt = ref(Date.now())
const trendSource = ref('')
const config = ref({ source: '', auto_fetch: true, available: [], labels: {}, cached_count: 0, cached_range: null, schedule: { enabled: true } })

// 今天用中行、历史日期用欧洲央行（规则在后端 fx/service.py），所以每个数都要标出是谁给的
const sourceLabel = (key) => config.value.labels?.[key] || key

// 定时任务的状态一行字：开着时给「下次 / 上次」，关着时只说已停止
const shortTime = (v) => String(v).slice(5, 16)
const scheduleText = computed(() => {
  const sc = config.value.schedule || {}
  if (!sc.enabled) return t('fx.scheduleOff')
  const parts = []
  if (sc.next_run) parts.push(t('fx.scheduleNext', { time: shortTime(sc.next_run) }))
  if (sc.last_fetched) parts.push(t('fx.scheduleLast', { time: shortTime(sc.last_fetched) }))
  return parts.join(' · ') || t('fx.scheduleHint')
})

// fx_quotes 的五列，顺序同中行牌价页；当前选中的那一列高亮
const QUOTE_COLS = ['spot_buy', 'cash_buy', 'spot_sell', 'cash_sell', 'mid']
const liveCol = computed(() => String(config.value.source || '').replace(/^boc_/, ''))
const quotes = ref([])
const quoteTotal = ref(0)
const quotePage = ref(1)
const quotePageSize = 24
const quoteDate = ref(null)
const quotesLoading = ref(false)
const fetching = ref(false)

async function loadQuotes() {
  quotesLoading.value = true
  try {
    const res = await fxApi.quotes({ page: quotePage.value, page_size: quotePageSize, date: quoteDate.value || undefined })
    quotes.value = res.items
    quoteTotal.value = res.total
  } catch { /* 拦截器已提示 */ } finally {
    quotesLoading.value = false
  }
}

function reloadQuotes() {
  quotePage.value = 1
  loadQuotes()
}

async function fetchNow() {
  fetching.value = true
  try {
    const res = await fxApi.fetchQuote()
    config.value.schedule = res.schedule
    ElMessage.success(t(res.inserted ? 'fx.fetchDone' : 'fx.fetchSame', { time: res.published_at }))
    await Promise.all([loadQuotes(), loadTrend()])
  } catch { /* 拦截器已提示 */ } finally {
    fetching.value = false
  }
}

// 地址按当前页面拼：经门户代理打开时站点根不是 /，写死 /api/... 会指到门户自己身上
const openApiUrl = `${location.origin}${location.pathname.replace(/[^/]*$/, '')}api/v1/open/fx/latest`

// navigator.clipboard 只在 https / localhost 下有，局域网 http 打开时退回老办法
async function copy(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
    } else {
      const el = document.createElement('textarea')
      el.value = text
      el.setAttribute('readonly', '')
      el.style.position = 'fixed'
      el.style.opacity = '0'
      document.body.appendChild(el)
      el.select()
      document.execCommand('copy')
      document.body.removeChild(el)
    }
    ElMessage.success(t('common.copied'))
  } catch { /* 复制不了就算了，地址就在眼前 */ }
}

const openKeys = ref([])

async function loadKeys() {
  if (!auth.isAdmin) return
  try {
    openKeys.value = (await fxApi.openKeys()).items
  } catch { /* 拦截器已提示 */ }
}

// 每个操作都回一整行，原地换掉即可，不必重拉整张表
function replaceKey(row) {
  const i = openKeys.value.findIndex((k) => k.id === row.id)
  if (i >= 0) openKeys.value[i] = row
  else openKeys.value.push(row)
}

async function promptName(title, value = '') {
  const { value: name } = await ElMessageBox.prompt(t('fx.openKeyNamePrompt'), title, {
    inputValue: value,
    inputValidator: (v) => Boolean(String(v || '').trim()) || t('fx.openKeyNamePrompt')
  })
  return name.trim()
}

async function addKey() {
  try {
    replaceKey(await fxApi.createOpenKey({ name: await promptName(t('fx.openKeyAdd')) }))
    ElMessage.success(t('common.saved'))
  } catch { /* 取消或拦截器已提示 */ }
}

async function renameKey(row) {
  try {
    replaceKey(await fxApi.updateOpenKey(row.id, { name: await promptName(t('fx.openKeyRename'), row.name) }))
    ElMessage.success(t('common.saved'))
  } catch { /* 取消或拦截器已提示 */ }
}

async function toggleKey(row) {
  try {
    replaceKey(await fxApi.updateOpenKey(row.id, { is_active: row.is_active }))
  } catch {
    row.is_active = !row.is_active
  }
}

async function resetKey(row) {
  try {
    await ElMessageBox.confirm(t('fx.openKeyResetConfirm', { name: row.name }), t('fx.openKeyReset'), { type: 'warning' })
    replaceKey(await fxApi.resetOpenKey(row.id))
    ElMessage.success(t('common.saved'))
  } catch { /* 取消或拦截器已提示 */ }
}

async function removeKey(row) {
  try {
    await ElMessageBox.confirm(t('fx.openKeyRemoveConfirm', { name: row.name }), t('common.delete'), { type: 'warning' })
    await fxApi.deleteOpenKey(row.id)
    openKeys.value = openKeys.value.filter((k) => k.id !== row.id)
    ElMessage.success(t('common.deleted'))
  } catch { /* 取消或拦截器已提示 */ }
}

// ── 汇率计算器 ────────────────────────────────────────────────────────
// 只是给人随手换算的，不落库、不参与任何账。口径与全站一致：日元 × rate ÷ RATE_UNIT，
// rate 一律是最新的今日汇率（today），不给选日期也不给手改。
// 记住最后改的是哪一边：汇率刷新时从那一边重算另一边，否则输进去的数会被反算回来、
// 被取整吃掉零头（日元没有小数，人民币两位）。
// 日元框拆成「万」「零头」两格，calcJpy 是两格合起来的总数（换算、速查表高亮都认它）。
// 零头是万以下的日元原数，直接加、不乘一千（117 万 + 1500 = 1,171,500）。
// 两格都空才算没输；只填了万就按万算，零头空着当 0。
const calcWan = ref(null)
const calcRest = ref(null)
const calcJpy = ref(null)
const calcCny = ref(null)
let calcFrom = 'jpy'

const filled = (v) => v !== null && v !== undefined && v !== '' && !Number.isNaN(Number(v))

// el-input-number 的 @input 在敲字时就触发（v-model 要等失焦），换算要跟着手走
function onJpyPart(part, value) {
  calcFrom = 'jpy'
  if (part === 'wan') calcWan.value = value
  else calcRest.value = value
  calcJpy.value = filled(calcWan.value) || filled(calcRest.value)
    ? Math.round((Number(calcWan.value) || 0) * 10000 + (Number(calcRest.value) || 0)) : null
  recalc()
}

function onCny(value) {
  calcFrom = 'cny'
  calcCny.value = value
  recalc()
}

// 反过来由人民币算出日元时，拆回两格：万取整数，万以下的放进零头。
// 不满一万时万那格留空，与「只填零头」是同一个样子
function splitJpy(value) {
  if (value == null) {
    calcWan.value = calcRest.value = null
    return
  }
  const wan = Math.floor(value / 10000)
  const rest = value - wan * 10000
  calcWan.value = wan || !rest ? wan : null
  calcRest.value = rest || null
}

// 速查表的几个价位：二手显卡 / 部件常见的成交区间
const QUICK_JPY = [1000, 5000, 10000, 30000, 50000, 100000]
const quickRows = computed(() => {
  const rate = Number(today.value?.rate)
  return QUICK_JPY.map((v) => ({ jpy: v, cny: rate > 0 ? Math.round(v * rate / RATE_UNIT * 100) / 100 : null }))
})

function pickQuick(value) {
  calcFrom = 'jpy'
  calcJpy.value = value
  splitJpy(value)
  recalc()
}

function recalc() {
  const rate = Number(today.value?.rate)
  if (calcFrom === 'jpy') {
    calcCny.value = filled(calcJpy.value) && rate > 0
      ? Math.round(Number(calcJpy.value) * rate / RATE_UNIT * 100) / 100 : null
  } else {
    calcJpy.value = filled(calcCny.value) && rate > 0
      ? Math.round(Number(calcCny.value) * RATE_UNIT / rate) : null
    splitJpy(calcJpy.value)
  }
}

// 文字色、轴标签色、提示框底色都显式给全，不靠 echarts 自带的 'dark' 主题——
// EChart.vue 按需引入之后已经不挂那个主题了（理由见 utils/chartTheme.js 的开头）。
// 少给一项的表现是深色卡片上出现一个白底提示框、或者一排几乎看不见的灰色刻度。
// 走势图的区间，顶部那几格高 / 低 / 涨跌也按它算（就是图上这段线，不另外请求）
//
// 切换区间不重新请求、也不换 series 的数据：一次拉最长的那段（90 天）常驻，切换只改
// 两根轴的范围，多出来的点由网格裁掉。echarts 的更新动画是按数据下标一一对应着挪点的，
// 换成另一段长短不同的数据时第 i 个点会挪到另一个时刻的位置上去，过渡中整条线拧成麻花；
// 数据不变时每个点只是跟着轴缩放滑过去，看起来就是平滑地拉近拉远。
const TREND_RANGES = [7, 30, 90]
const TREND_MAX_DAYS = Math.max(...TREND_RANGES)
const DAY_MS = 86400000
const trendDays = ref(7)
// 按「拉数那一刻」往回数，与后端 quotes/trend 的 since 同一个算法
const trendSince = computed(() => trendLoadedAt.value - trendDays.value * DAY_MS)
const trend = computed(() => trendAll.value.filter((p) => p.ts >= trendSince.value))

// y 轴范围也得自己算：轴上没有 min/max 时 echarts 按整个 series 定范围（包括裁掉的那部分），
// 7 天的线会被 90 天的高低点压扁。按可见点取整到一个「好看」的步长，刻度落在整数位上
function niceStep(raw) {
  const exp = 10 ** Math.floor(Math.log10(raw))
  const f = raw / exp
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * exp
}
const trendYAxis = computed(() => {
  const rates = trend.value.map((p) => p.rate)
  if (!rates.length) return {}
  const lo = Math.min(...rates)
  const hi = Math.max(...rates)
  const step = niceStep((hi - lo || 0.001) / 4)
  return { min: Math.floor(lo / step) * step, max: Math.ceil(hi / step) * step, interval: step }
})

const trendStats = computed(() => {
  const rates = trend.value.map((p) => p.rate)
  if (!rates.length) return null
  const first = rates[0]
  const change = rates[rates.length - 1] - first
  return { high: Math.max(...rates), low: Math.min(...rates), change, pct: first ? (change / first) * 100 : 0 }
})

const trendOption = computed(() => ({
  backgroundColor: 'transparent',
  textStyle: { color: INK.primary },
  tooltip: { trigger: 'axis', ...tooltipStyle, valueFormatter: (v) => formatRate(v) },
  grid: { left: 4, right: 12, bottom: 4, top: 16, containLabel: true },
  animationDurationUpdate: 600,
  animationEasingUpdate: 'cubicInOut',
  // 一次发布一个点、间隔不均（夜里中行不更新），所以是时间轴而不是按日的类目轴
  xAxis: {
    type: 'time',
    min: trendSince.value,
    max: trendLoadedAt.value,
    axisLine: { lineStyle: { color: INK.axis } },
    // 刻度只写月-日：九十天都在一年左右之内，带上年份的十个字符在手机上一屏只放得下
    // 三四个刻度。提示框里仍是完整时间。
    axisLabel: { color: INK.muted, fontSize: 11, formatter: '{MM}-{dd}' }
  },
  yAxis: {
    type: 'value',
    ...trendYAxis.value,
    axisLine: { show: false },
    splitLine: { lineStyle: { color: INK.grid } },
    axisLabel: { color: INK.muted, fontSize: 11, formatter: (v) => v.toFixed(4) }
  },
  series: [{
    type: 'line', showSymbol: false,
    data: trendAll.value.map((p) => [p.ts, p.rate]),
    itemStyle: { color: '#5b8cff' },
    lineStyle: { width: 2 },
    // 渐变用对象写法：echarts.graphic.LinearGradient 要整包引入 echarts 才拿得到
    areaStyle: {
      color: {
        type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
        colorStops: [{ offset: 0, color: 'rgba(91,140,255,0.28)' }, { offset: 1, color: 'rgba(91,140,255,0)' }]
      }
    }
  }]
}))

async function loadAll() {
  loading.value = true
  try {
    const [tRate, cfg] = await Promise.all([
      fxApi.rate({}).catch(() => null),
      fxApi.getConfig(),
      loadTrend()
    ])
    today.value = tRate
    recalc()
    config.value = cfg
  } finally {
    loading.value = false
  }
}

// 最长区间的中行牌价，切换区间不重拉（理由见 TREND_RANGES 上面）。换了牌价列、手动抓了一次
// 之后才重拉。时间是「YYYY-MM-DD HH:MM:SS」，换成 T 再解析：带空格的写法 Safari 解析不了
async function loadTrend() {
  try {
    const res = await fxApi.quoteTrend({ days: TREND_MAX_DAYS })
    trendLoadedAt.value = Date.now()
    trendAll.value = res.items.map((p) => ({ ts: new Date(p.time.replace(' ', 'T')).getTime(), rate: p.rate }))
    trendSource.value = res.source
  } catch { /* 拦截器已提示 */ }
}

async function saveConfig() {
  try {
    config.value = await fxApi.setConfig({
      source: config.value.source,
      auto_fetch: config.value.auto_fetch,
      schedule: config.value.schedule.enabled
    })
    ElMessage.success(t('common.saved'))
    if (config.value.source !== trendSource.value) loadTrend()
  } catch { /* 拦截器已提示 */ }
}

onMounted(() => { loadAll(); loadQuotes(); loadKeys() })
</script>

<style scoped>
.fx-tabs { margin-bottom: 16px; }
.fx-tabs :deep(.el-tabs__content) { display: none; }
.fx-tabs :deep(.el-tabs__header) { margin-bottom: 0; }
.fx-tabs :deep(.el-tabs__nav-wrap::after) { background-color: var(--pcr-border); }
.tab-label { display: inline-flex; align-items: center; gap: 6px; }

/* ── 汇率页：顶部大数 + 图 / 计算器 + 设置 ────────────────────────────── */
.fx-hero {
  display: flex;
  align-items: stretch;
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
.hero-label { display: flex; align-items: center; gap: 8px; color: var(--pcr-text-dim); font-size: 13px; }
.hero-source {
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 12px;
  color: var(--pcr-accent);
  background: rgba(91, 140, 255, 0.12);
}
.hero-rate { display: flex; align-items: baseline; flex-wrap: wrap; gap: 4px 10px; margin: 6px 0 4px; }
.hero-rate b { font-size: 40px; line-height: 1.1; font-weight: 600; color: var(--pcr-text); letter-spacing: 0.5px; }
.hero-unit { font-size: 14px; color: var(--pcr-text-dim); }
.hero-sub { font-size: 12px; }
.hero-stale { color: #f5a623; margin-left: 4px; }

.hero-stats {
  flex: none;
  display: grid;
  grid-template-columns: repeat(3, minmax(96px, auto));
  column-gap: 28px;
  align-content: center;
  padding-left: 24px;
  border-left: 1px solid var(--pcr-border);
}
.hs { display: flex; flex-direction: column; gap: 4px; }
.hs-label { font-size: 12px; color: var(--pcr-text-dim); }
.hs b { font-size: 18px; font-weight: 500; color: var(--pcr-text); white-space: nowrap; }
.hs b small { font-size: 12px; margin-left: 4px; color: var(--pcr-text-dim); }
.hs b.is-up { color: var(--pcr-profit); }
.hs b.is-down { color: var(--pcr-loss); }
.hs-foot { grid-column: 1 / -1; font-size: 11px; margin-top: 8px; }

.fx-main { display: grid; grid-template-columns: minmax(0, 1fr) 340px; gap: 16px; align-items: stretch; }
.card-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; min-height: 24px; }
.head-note { margin-left: 8px; font-size: 12px; }

/* 计算器：两个金额框是这张卡的主角，做大；汇率与日期收在下面一行 */
.amt {
  display: flex;
  align-items: center;
  border: 1px solid var(--pcr-border);
  border-radius: 8px;
  background: var(--pcr-bg);
  overflow: hidden;
  transition: border-color 0.15s;
}
.amt:focus-within { border-color: var(--pcr-accent); }
.amt-cur {
  flex: none;
  width: 56px;
  align-self: stretch;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 1px;
  color: #f5a623;
  background: rgba(245, 166, 35, 0.08);
  border-right: 1px solid var(--pcr-border);
}
.amt-cur--cny { color: #4ade80; background: rgba(74, 222, 128, 0.08); }
.amt-input { flex: 1 1 auto; width: auto !important; min-width: 0; }
/* 万 / 零头 两格之间一条竖线隔开，单位字跟在各自的数后面 */
.amt-input--rest { border-left: 1px solid var(--pcr-border); }
.amt-unit { flex: none; padding-right: 12px; font-size: 14px; color: var(--pcr-text-dim); }
.amt-input + .amt-unit { margin-left: -8px; }
.amt-total { min-height: 18px; margin-top: 4px; text-align: right; font-size: 12px; color: #f5a623; }
.amt-input :deep(.el-input__wrapper) { box-shadow: none !important; background: transparent; padding: 0 14px; }
.amt-input :deep(.el-input__inner) {
  height: 48px;
  text-align: right;
  font-size: 22px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
  color: var(--pcr-text);
}
/* 两个金额框中间那颗药丸就是换算用的汇率，左右两条细线把它和上下两个框连成一组 */
.amt-rate { display: flex; align-items: center; gap: 10px; padding: 10px 0; }
.amt-rate::before, .amt-rate::after { content: ''; flex: 1 1 auto; height: 1px; background: var(--pcr-border); }
.amt-rate-pill {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 12px;
  border-radius: 999px;
  font-size: 12px;
  color: var(--pcr-text-dim);
  background: rgba(91, 140, 255, 0.1);
  border: 1px solid rgba(91, 140, 255, 0.28);
}
.amt-rate-pill b { color: var(--pcr-accent); font-size: 14px; font-weight: 600; }
.amt-rate-pill .el-icon { color: var(--pcr-accent); }
.calc-src { font-size: 12px; }

/* 卡片跟左边的图等高，速查表吃掉剩下的高度、放不下就在里面滚 */
.calc-card { display: flex; flex-direction: column; }
.calc-card :deep(.el-card__body) { flex: 1 1 auto; display: flex; flex-direction: column; min-height: 0; }
.quick { flex: 1 1 auto; display: flex; flex-direction: column; min-height: 0; margin-top: 16px; }
.quick-head { font-size: 12px; color: var(--pcr-text-dim); margin-bottom: 6px; }
.quick-list { flex: 1 1 auto; min-height: 0; overflow-y: auto; display: flex; flex-direction: column; gap: 2px; }
.quick-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 7px 10px;
  border: none;
  border-radius: 6px;
  background: transparent;
  font: inherit;
  font-size: 13px;
  cursor: pointer;
  transition: background-color 0.15s;
}
.quick-row:nth-child(odd) { background: rgba(255, 255, 255, 0.02); }
.quick-row:hover, .quick-row.is-on { background: rgba(91, 140, 255, 0.12); }
.quick-jpy { color: #f5a623; }
.quick-cny { color: var(--pcr-text); }

/* 设置：四格横排，窄了自动折行；开关格是「说明 —— 开关」左右排 */
.config-card { margin-top: 16px; }
.cfg-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }
.cfg-cell {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
  border: 1px solid var(--pcr-border);
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.015);
}
.cfg-cell--switch { flex-direction: row; align-items: center; justify-content: space-between; gap: 12px; }
.cfg-cell--switch > div { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.cfg-cell small { font-size: 12px; line-height: 1.5; }
.cfg-title { color: var(--pcr-text); font-size: 14px; }
.cfg-select { width: 100% !important; }
.sched-error { color: var(--el-color-danger); }

.open-usage { margin-bottom: 10px; }
.open-url { font-size: 12px; color: #8a94a6; word-break: break-all; }
.open-help { font-size: 12px; margin-top: 4px; }
.open-card .ml { margin-left: 6px; }
.open-card :deep(.el-table__row.is-off), .quote-item.is-off { opacity: 0.55; }
.key-head { display: flex; justify-content: space-between; align-items: center; color: #e6edf7; }
.key-line { margin: 4px 0; }
.key-stats { font-size: 12px; }
.key-actions { display: flex; justify-content: flex-end; }
.quotes-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }
.quotes-tools { display: flex; gap: 8px; align-items: center; }
.quotes-date { width: 150px !important; }
.quotes-card :deep(td.is-live), .quotes-card :deep(th.is-live) { color: #5b8cff; }
.pager { display: flex; justify-content: flex-end; margin-top: 12px; }
.quote-item { padding: 10px 0; border-bottom: 1px solid #1c2740; }
.quote-item:last-child { border-bottom: none; }
.quote-time { font-size: 13px; color: #c7d0de; margin-bottom: 6px; }
.quote-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px 10px; font-size: 12px; }
.quote-grid > div { display: flex; flex-direction: column; }
.quote-grid b { font-size: 14px; font-weight: 500; color: #e6edf7; }
.quote-grid .is-live b { color: #5b8cff; }

/* 平板：图和计算器并排时图只剩四百来像素宽，改成上下排；顶部那条仍然左右排 */
@media (min-width: 769px) and (max-width: 1200px) {
  .fx-main { grid-template-columns: minmax(0, 1fr); }
}

@media (max-width: 768px) {
  /* 顶部那条上下排：三格统计在大数下面排成一行，竖分隔线换成横的 */
  .fx-hero { flex-direction: column; gap: 14px; padding: 16px; }
  .hero-rate b { font-size: 32px; }
  .hero-stats {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    column-gap: 8px;
    padding: 12px 0 0;
    border-left: none;
    border-top: 1px solid var(--pcr-border);
  }
  .hs b { font-size: 15px; }
  .hs b small { display: block; margin-left: 0; }
  .fx-main { grid-template-columns: minmax(0, 1fr); }
  .quotes-tools { width: 100%; }
  .quotes-date { flex: 1; width: auto !important; }
  .pager { justify-content: center; }
}
</style>
