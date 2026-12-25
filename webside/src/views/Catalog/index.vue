<template>
  <!-- 品牌型号：按部件类型分的品牌 / 型号字典，录入显卡和整机部件时只能从这里选。
       型号上填预计售价，旁边对着「手上还有几件没卖」现算预计收入 / 预计利润——
       填价的时候就能看到这个价意味着什么，不用跑去库存列表里一件件对。
       内存这类按「型号 × 规格」定价的（enums.spec_priced_categories）多一张规格字典，
       型号表的价格列换成每个规格一列的价表（DDR5 那一行、8GB 那一格） -->
  <div class="catalog-page">
    <!-- el-tabs 只当标签条用：两块内容都按 active 取当前类型，切类型不重新挂载 -->
    <div class="tabs-row">
      <el-tabs v-model="active" class="catalog-tabs pcr-touch-tabs">
        <el-tab-pane v-for="c in categories" :key="c" :name="c">
          <template #label>
            {{ t('partType.' + c) }}<span class="pd-count pcr-mono">{{ meta.modelsOf(c).length }}</span>
          </template>
        </el-tab-pane>
      </el-tabs>
    </div>

    <div class="catalog-grid">
      <div class="side">
      <!-- ── 品牌：只有名字，排成一片标签，比一行一个省地方得多 ───────────── -->
      <section class="pane">
        <div class="pane-head">
          <span class="pane-title">{{ t('catalog.brands') }}</span>
          <span class="pd-count pcr-mono">{{ brands.length }}</span>
        </div>
        <div class="add-row">
          <el-input v-model="newBrand" maxlength="64" :placeholder="t('catalog.newBrand')" @keyup.enter="addBrand" />
          <el-button type="primary" :icon="Plus" :loading="adding.brand" @click="addBrand" />
        </div>
        <div class="chip-cloud">
          <span v-for="b in brands" :key="b.id" class="chip">
            <span class="chip-name">{{ b.name }}</span>
            <button type="button" class="chip-del" :aria-label="t('common.delete')" @click="removeBrand(b)">
              <el-icon><Close /></el-icon>
            </button>
          </span>
          <div v-if="!brands.length" class="pcr-dim empty">{{ t('common.noData') }}</div>
        </div>
      </section>

      <!-- ── 规格（内存的单条容量）：同样只是一串名字，部件上只能从这里选 ─────── -->
      <section v-if="specPriced" class="pane">
        <div class="pane-head">
          <span class="pane-title">{{ t(specLabelKey(active)) }}</span>
          <span class="pd-count pcr-mono">{{ specs.length }}</span>
        </div>
        <div class="add-row">
          <el-input v-model="newSpec" maxlength="128" :placeholder="t('catalog.newSpec')"
            autocapitalize="off" autocorrect="off" spellcheck="false" @keyup.enter="addSpec" />
          <el-button type="primary" :icon="Plus" :loading="adding.spec" @click="addSpec" />
        </div>
        <div class="chip-cloud">
          <span v-for="x in specs" :key="x.id" class="chip">
            <span class="chip-name">{{ x.name }}</span>
            <button type="button" class="chip-del" :aria-label="t('common.delete')" @click="removeSpec(x)">
              <el-icon><Close /></el-icon>
            </button>
          </span>
          <div v-if="!specs.length" class="pcr-dim empty">{{ t('common.noData') }}</div>
        </div>
      </section>
      </div>

      <!-- ── 型号 + 预计售价 ──────────────────────────────────────────── -->
      <section class="pane">
        <div class="pane-head">
          <span class="pane-title">{{ t('catalog.models') }}</span>
          <span class="pd-count pcr-mono">{{ models.length }}</span>
          <!-- 这一类在库的货按当前预计价全卖掉是什么数：改价时跟着变，缺价的件数一定要标出来，
               否则会把一个按 0 计了一部分的合计当成完整估算（src/catalog.py） -->
          <div class="summary">
            <span class="pd-stat">
              <span class="pd-stat-k">{{ t('catalog.stock') }}</span>
              <span class="pd-stat-v pcr-mono">{{ summary.stock }}</span>
            </span>
            <template v-if="priced">
              <el-tooltip :content="t('catalog.expectedRevenueHint')">
                <span class="pd-stat">
                  <span class="pd-stat-k">{{ t('catalog.expectedRevenue') }}</span>
                  <span class="pd-stat-v pcr-mono">{{ cny(summary.revenue) }}</span>
                </span>
              </el-tooltip>
              <el-tooltip v-if="active === 'gpu'" :content="t('catalog.cardsProfitHint')">
                <span class="pd-stat" :class="statClass(summary.cardsProfit)">
                  <span class="pd-stat-k">{{ t('catalog.cardsProfit') }}</span>
                  <span class="pd-stat-v pcr-mono">{{ cny(summary.cardsProfit) }}</span>
                </span>
              </el-tooltip>
              <button v-if="summary.missing" type="button" class="pd-flag warn missing-flag"
                :title="t('catalog.missingFilterHint')" @click="filter = 'noPrice'">
                <el-icon><WarningFilled /></el-icon>{{ t('catalog.missingShort', { n: summary.missing }) }}
              </button>
            </template>
          </div>
        </div>

        <div class="toolbar">
          <el-input v-model="keyword" clearable :prefix-icon="Search" :placeholder="t('catalog.searchModel')"
            autocapitalize="off" autocorrect="off" spellcheck="false" class="search" />
          <el-radio-group v-model="filter" class="filter">
            <el-radio-button value="all">{{ t('common.all') }}</el-radio-button>
            <el-radio-button value="inStock">{{ t('catalog.stock') }}</el-radio-button>
            <el-radio-button v-if="priced" value="noPrice">{{ t('catalog.filterNoPrice') }}</el-radio-button>
          </el-radio-group>
          <div class="add-row add-model">
            <el-input v-model="newModel.name" maxlength="128" :placeholder="t('catalog.newModel')" @keyup.enter="addModel" />
            <el-input-number v-if="priced && !specPriced" v-model="newModel.price" :min="0" :precision="2" :controls="false" inputmode="decimal"
              :placeholder="t('catalog.pricePlaceholder')" class="add-price" @keyup.enter="addModel" />
            <el-button type="primary" :icon="Plus" :loading="adding.model" @click="addModel" />
          </div>
        </div>

        <!-- 宽屏：表格。紧凑宽度换成一张张小卡片，同一批行、同一个改价处理（理由同库存列表） -->
        <el-table v-if="!isCompact" :data="sortedRows" size="small" v-loading="stockLoading"
          :row-class-name="rowClass" @sort-change="onSort">
          <el-table-column :label="t('catalog.modelName')" prop="name" min-width="160" sortable="custom"
            :fixed="specPriced ? 'left' : false" />
          <!-- 置顶 / 可选：只管录入时型号下拉里排不排前面、出不出现（stores/meta.js 的 pickableModelsOf），
               这张表照样列出全部。录入下拉只能选的是显卡（整机里别的部件是手填的），所以只在显卡下摆 -->
          <template v-if="active === 'gpu'">
            <!-- 绑定回收行情：绑了的预计售价自动取行情最新价、每次获取都会更新，价格框锁住（后端 src/buyback.py） -->
            <el-table-column width="210">
              <template #header>
                <el-tooltip :content="t('catalog.buybackBindHint')"><span class="th-hint">{{ t('catalog.buybackBind') }}</span></el-tooltip>
              </template>
              <template #default="{ row }">
                <el-select :model-value="row.buyback_model" size="small" clearable :placeholder="t('catalog.buybackUnbound')"
                  :no-data-text="t('buyback.empty')" class="bind-select" @change="(v) => saveBinding(row, v)">
                  <el-option v-for="o in buybackOptions" :key="o.value" :label="o.label" :value="o.value">
                    <span>{{ o.label }}</span><span class="opt-price pcr-mono">{{ o.price }}</span>
                  </el-option>
                </el-select>
              </template>
            </el-table-column>
            <el-table-column width="78" align="center">
              <template #header>
                <el-tooltip :content="t('catalog.pinnedHint')"><span class="th-hint">{{ t('catalog.pinned') }}</span></el-tooltip>
              </template>
              <template #default="{ row }">
                <el-switch :model-value="row.is_pinned" size="small" @change="(v) => saveFlag(row, 'is_pinned', v)" />
              </template>
            </el-table-column>
            <el-table-column width="78" align="center">
              <template #header>
                <el-tooltip :content="t('catalog.selectableHint')"><span class="th-hint">{{ t('catalog.selectable') }}</span></el-tooltip>
              </template>
              <template #default="{ row }">
                <el-switch :model-value="row.is_selectable" size="small" @change="(v) => saveFlag(row, 'is_selectable', v)" />
              </template>
            </el-table-column>
          </template>
          <!-- 按规格定价：每个规格一列，格子里是这个型号、这个规格单件的预计售价；
               格子下面标这一格手上有几件，有货没价的描警告色 -->
          <template v-if="specPriced">
            <el-table-column v-for="x in specs" :key="'spec-' + x.id" width="116">
              <template #header>
                <el-tooltip :content="t('catalog.specPriceHint')">
                  <span class="th-hint">{{ x.name }}</span>
                </el-tooltip>
              </template>
              <template #default="{ row }">
                <el-input-number :model-value="row.specPrice[x.id] ?? null" :min="0" :precision="2" :controls="false"
                  inputmode="decimal" size="small" :placeholder="t('catalog.noPrice')"
                  class="price-input" :class="{ 'is-missing': row.specMissing[x.id] }"
                  @change="(v) => saveSpecPrice(row, x, v)" />
                <div v-if="row.specStock[x.id]" class="cell-stock pcr-dim">{{ t('catalog.stockParts', { n: row.specStock[x.id] }) }}</div>
              </template>
            </el-table-column>
          </template>
          <el-table-column v-if="priced && !specPriced" :label="t('catalog.expectedPrice')" prop="expected_price" width="160" sortable="custom">
            <template #default="{ row }">
              <el-input-number :model-value="row.expected_price" :min="0" :precision="2" :controls="false"
                inputmode="decimal" size="small" :placeholder="t('catalog.noPrice')" :disabled="!!row.buyback_model"
                :title="row.buyback_model ? t('catalog.priceLocked') : ''"
                class="price-input" :class="{ 'is-missing': row.missing }" @change="(v) => savePrice(row, v)" />
            </template>
          </el-table-column>
          <el-table-column :label="t('catalog.stock')" prop="total" min-width="130" sortable="custom">
            <template #default="{ row }">
              <span v-if="!row.total" class="pcr-dim">—</span>
              <span v-else class="stock">
                <span v-if="row.cards" class="stock-tag">{{ t('catalog.stockCards', { n: row.cards }) }}</span>
                <span v-if="row.parts" class="stock-tag">{{ t('catalog.stockParts', { n: row.parts }) }}</span>
              </span>
            </template>
          </el-table-column>
          <el-table-column v-if="priced" :label="t('catalog.expectedRevenue')" prop="revenue" width="140"
            align="right" sortable="custom">
            <template #default="{ row }"><span class="pcr-mono">{{ cny(row.revenue) }}</span></template>
          </el-table-column>
          <el-table-column v-if="active === 'gpu'" prop="cardsProfit" width="150" align="right" sortable="custom">
            <template #header>
              <el-tooltip :content="t('catalog.cardsProfitHint')">
                <span class="th-hint">{{ t('catalog.cardsProfit') }}</span>
              </el-tooltip>
            </template>
            <template #default="{ row }">
              <span class="pcr-mono" :class="profitClass(row.cardsProfit)">{{ cny(row.cardsProfit) }}</span>
            </template>
          </el-table-column>
          <el-table-column width="52" align="center">
            <template #default="{ row }">
              <el-button size="small" text type="danger" :icon="Delete" @click="removeModel(row)" />
            </template>
          </el-table-column>
          <template #empty><span class="pcr-dim">{{ emptyText }}</span></template>
        </el-table>

        <div v-else class="model-cards" v-loading="stockLoading">
          <div v-for="row in sortedRows" :key="row.id" class="model-card"
            :class="{ 'is-idle': !row.total, 'is-missing': row.missing }">
            <div class="model-card__head">
              <b>{{ row.name }}</b>
              <span v-if="row.cards" class="stock-tag">{{ t('catalog.stockCards', { n: row.cards }) }}</span>
              <span v-if="row.parts" class="stock-tag">{{ t('catalog.stockParts', { n: row.parts }) }}</span>
              <el-button size="small" text type="danger" :icon="Delete" class="model-card__del" @click="removeModel(row)" />
            </div>
            <el-select v-if="active === 'gpu'" :model-value="row.buyback_model" clearable :placeholder="t('catalog.buybackUnbound')"
              :no-data-text="t('buyback.empty')" class="bind-select bind-select--card" @change="(v) => saveBinding(row, v)">
              <el-option v-for="o in buybackOptions" :key="o.value" :label="o.label" :value="o.value">
                <span>{{ o.label }}</span><span class="opt-price pcr-mono">{{ o.price }}</span>
              </el-option>
            </el-select>
            <el-input-number v-if="priced && !specPriced" :model-value="row.expected_price" :min="0" :precision="2" :controls="false"
              inputmode="decimal" :placeholder="t('catalog.pricePlaceholder')" :disabled="!!row.buyback_model"
              class="price-input" :class="{ 'is-missing': row.missing }" @change="(v) => savePrice(row, v)" />
            <div v-if="specPriced" class="spec-grid">
              <label v-for="x in specs" :key="x.id" class="spec-cell">
                <span class="spec-cell__k">
                  {{ x.name }}<span v-if="row.specStock[x.id]" class="pcr-dim"> · {{ t('catalog.stockParts', { n: row.specStock[x.id] }) }}</span>
                </span>
                <el-input-number :model-value="row.specPrice[x.id] ?? null" :min="0" :precision="2" :controls="false"
                  inputmode="decimal" :placeholder="t('catalog.noPrice')"
                  class="price-input" :class="{ 'is-missing': row.specMissing[x.id] }"
                  @change="(v) => saveSpecPrice(row, x, v)" />
              </label>
            </div>
            <div v-if="active === 'gpu'" class="model-card__flags">
              <label class="flag-toggle">
                <el-switch :model-value="row.is_pinned" size="small" @change="(v) => saveFlag(row, 'is_pinned', v)" />
                <span>{{ t('catalog.pinned') }}</span>
              </label>
              <label class="flag-toggle">
                <el-switch :model-value="row.is_selectable" size="small" @change="(v) => saveFlag(row, 'is_selectable', v)" />
                <span>{{ t('catalog.selectable') }}</span>
              </label>
            </div>
            <div v-if="priced && row.total" class="model-card__meta pcr-dim">
              <span>{{ t('catalog.expectedRevenue') }} <b class="pcr-mono">{{ cny(row.revenue) }}</b></span>
              <span v-if="active === 'gpu' && row.cards">{{ t('catalog.cardsProfit') }}
                <b class="pcr-mono" :class="profitClass(row.cardsProfit)">{{ cny(row.cardsProfit) }}</b></span>
            </div>
          </div>
          <div v-if="!sortedRows.length" class="pcr-dim empty">{{ emptyText }}</div>
        </div>
      </section>
    </div>

    <!-- ── 回收行情（cdgpu.cn 看板，只在显卡下）：对着它填上面的预计售价，规则见后端 src/buyback.py ── -->
    <section v-if="active === 'gpu'" class="pane buyback-pane">
      <div class="pane-head">
        <span class="pane-title">{{ t('buyback.title') }}</span>
      </div>
      <BuybackBoard :items="board" :loading="boardLoading" :bound="boundMap" :adding="addingKey" @add="addFromBoard" />
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import { Close, Delete, Plus, Search, WarningFilled } from '@element-plus/icons-vue'
import { buybackApi, optionsApi } from '@/api'
import { useMetaStore } from '@/stores/meta'
import { useIsCompact } from '@/composables/useIsMobile'
import { ElMessage } from '@/utils/notify'
import { cny, profitClass, wholeMoney } from '@/utils/format'
import { specLabelKey } from '@/constants/parts'
import BuybackBoard from '@/components/BuybackBoard.vue'

const { t } = useI18n()
const meta = useMetaStore()
const route = useRoute()
const router = useRouter()
// 型号表有六列，iPad 竖屏的内容区摆不下，和库存列表一样在紧凑宽度就换卡片
const { isCompact } = useIsCompact()

// 类型清单由后端下发（schema.CATALOG_CATEGORIES），还没拉到时先给显卡，免得标签条空着闪一下
const categories = computed(() => meta.enums.catalog_categories?.length ? meta.enums.catalog_categories : ['gpu'])
// 停在哪个类型记在 URL 上，刷新还在同一类
const active = ref(route.query.type || 'gpu')

// 这一类估不估预计售价（后端 schema.PRICED_CATEGORIES，目前只有显卡）。不估的类型只是品牌 /
// 型号清单，预计售价、预计收入这几列不摆——填了也不会被读
const priced = computed(() => (meta.enums.priced_categories || []).includes(active.value))
const brands = computed(() => meta.brandsOf(active.value))
const models = computed(() => meta.modelsOf(active.value))
// 价由型号 × 规格一起定的类型（内存）：多一张规格字典，价格在价表里按格子填
const specPriced = computed(() => meta.isSpecPriced(active.value))
const specs = computed(() => meta.specsOf(active.value))
const priceGrid = computed(() => {
  const map = new Map()
  for (const x of meta.specPrices) map.set(x.model_id + ':' + x.spec_id, x.expected_price)
  return map
})
const lower = (v) => String(v ?? '').trim().toLowerCase()

// ---- 在库与预计 ----
// 后端只给件数与单卡成本合计（按小写型号名），金额在这里按当前价现算：改价时边敲边变，
// 不必每改一次就请求一次
const stock = ref({})
const stockLoading = ref(false)
async function loadStock() {
  const category = active.value
  stockLoading.value = true
  try {
    const res = await optionsApi.modelStock(category)
    if (category === active.value) stock.value = res.items || {}
  } finally {
    stockLoading.value = false
  }
}

const rows = computed(() => models.value.map((m) => {
  const s = stock.value[lower(m.name)] || { cards: 0, parts: 0, cards_cost_cny: 0 }
  const total = s.cards + s.parts
  if (specPriced.value) return specRow(m, s, total)
  const price = m.expected_price
  // 没填价、或者手上一件都没有，就没有可估的东西；单卡成本缺汇率时利润给「—」（缺一项不当零）
  const revenue = price === null || !total ? null : price * total
  const cardsProfit = price === null || !s.cards || s.cards_cost_cny === null
    ? null : price * s.cards - s.cards_cost_cny
  // 手上有货却没填价：合计里这几件按 0 收入计，页面上要把它标出来
  const missing = priced.value && price === null && total > 0
  return {
    ...m, cards: s.cards, parts: s.parts, cards_cost_cny: s.cards_cost_cny, total, revenue, cardsProfit,
    missing, missingCount: missing ? total : 0, unpriced: price === null
  }
}))

// 按规格定价的一行：后端按规格给了件数（小写名字 → 件数），逐格乘价。没选规格、或规格
// 已经从字典里删了的那几件没有格子可查，一律算缺价
function specRow(m, s, total) {
  const specStock = {}
  let missingCount = 0
  for (const [name, n] of Object.entries(s.specs || {})) {
    const hit = specs.value.find((x) => lower(x.name) === name)
    if (hit) specStock[hit.id] = (specStock[hit.id] || 0) + n
    else missingCount += n
  }
  const specPrice = {}
  const specMissing = {}
  let revenue = 0
  for (const x of specs.value) {
    const price = priceGrid.value.get(m.id + ':' + x.id)
    if (price !== undefined && price !== null) specPrice[x.id] = price
    const n = specStock[x.id] || 0
    if (!n) continue
    if (x.id in specPrice) revenue += specPrice[x.id] * n
    else { specMissing[x.id] = true; missingCount += n }
  }
  return {
    ...m, cards: 0, parts: s.parts, cards_cost_cny: 0, total,
    revenue: total && missingCount < total ? revenue : null, cardsProfit: null,
    specStock, specPrice, specMissing,
    missing: missingCount > 0, missingCount,
    // 「未填价」：一格都没填，或者有货的那几格没填
    unpriced: !Object.keys(specPrice).length || missingCount > 0
  }
}

// 整个类型的合计，口径与库存页的预计利润一致（src/catalog.py）：没填价的按 0 收入计入、
// 并报出缺几件；单卡成本有一张折不出来，利润合计就给「—」，不拿一个偏高的数糊过去
const summary = computed(() => {
  let stockN = 0
  let revenue = 0
  let missing = 0
  let profit = 0
  let profitKnown = true
  for (const r of rows.value) {
    stockN += r.total
    if (r.revenue !== null) revenue += r.revenue
    missing += r.missingCount
    if (r.cards) {
      if (r.cards_cost_cny === null) profitKnown = false
      else profit += (r.expected_price ?? 0) * r.cards - r.cards_cost_cny
    }
  }
  return { stock: stockN, revenue, missing, cardsProfit: profitKnown ? profit : null }
})

function statClass(v) {
  if (v === null || v === undefined || v === 0) return ''
  return v > 0 ? 'is-up' : 'is-down'
}

// ---- 搜索 / 筛选 / 排序：都只是看法，不改字典本身 ----
const keyword = ref('')
const filter = ref('all')
const sort = reactive({ prop: null, order: null })

const visibleRows = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  return rows.value.filter((r) => {
    if (kw && !r.name.toLowerCase().includes(kw)) return false
    if (filter.value === 'inStock') return r.total > 0
    if (filter.value === 'noPrice') return r.unpriced
    return true
  })
})

// 自己排而不交给 el-table：没值（没填价、没货）的行不管升降序都沉底，
// 交给表格的话降序时它们会整片顶到最上面
const sortedRows = computed(() => {
  const list = visibleRows.value
  const { prop, order } = sort
  if (!prop || !order) return list
  const dir = order === 'ascending' ? 1 : -1
  return [...list].sort((a, b) => {
    const x = a[prop]
    const y = b[prop]
    const xEmpty = x === null || x === undefined || (prop === 'total' && !x)
    const yEmpty = y === null || y === undefined || (prop === 'total' && !y)
    if (xEmpty || yEmpty) return xEmpty === yEmpty ? 0 : (xEmpty ? 1 : -1)
    if (typeof x === 'string') return x.localeCompare(y, undefined, { numeric: true, sensitivity: 'base' }) * dir
    return (x - y) * dir
  })
})

function onSort({ prop, order }) {
  sort.prop = prop
  sort.order = order
}

function rowClass({ row }) {
  if (row.missing) return 'row-missing'
  return row.total ? '' : 'row-idle'
}

const emptyText = computed(() => (models.value.length ? t('catalog.noMatch') : t('common.noData')))

// ---- 回收行情：看板与「绑定行情」下拉共用一份，只在显卡下拉 ----
const board = ref([])
const boardLoading = ref(false)
const addingKey = ref('')
async function loadBoard() {
  if (active.value !== 'gpu' || boardLoading.value) return
  boardLoading.value = true
  try {
    board.value = (await buybackApi.board()).items
  } catch { /* 拦截器已提示 */ } finally {
    boardLoading.value = false
  }
}
// 下拉候选：看板上的型号，后面标着行情价，挑的时候就知道绑上去预计售价会变成多少
const buybackOptions = computed(() => [...board.value]
  .sort((a, b) => (b.price ?? -1) - (a.price ?? -1))
  .map((r) => ({ value: r.model, label: r.label, price: wholeMoney(r.price) + (r.is_floor ? t('buyback.floor') : '') })))
// 行情型号键 → 绑了它的字典型号名，看板卡片上据此标「已绑定」或给「加入型号」
const boundMap = computed(() => {
  const map = {}
  for (const m of meta.modelsOf('gpu')) {
    if (m.buyback_model) (map[m.buyback_model] ||= []).push(m.name)
  }
  return map
})

// 绑定 / 解绑：后端当场把预计售价改成行情价（解绑留着当前价），返回整行贴回 meta
async function saveBinding(row, value) {
  try {
    const res = await optionsApi.updateModelBinding(row.id, value || null)
    const target = meta.models.find((m) => m.id === row.id)
    if (target) Object.assign(target, { buyback_model: res.buyback_model, expected_price: res.expected_price })
    ElMessage.success(t(res.buyback_model ? 'catalog.buybackBound' : 'catalog.buybackUnboundDone'))
  } catch { /* 拦截器已提示 */ }
}

// 看板卡片上的「加入型号」：用行情的显示名建型号并绑上（字典里已有同名的就直接绑那一条）
async function addFromBoard(item) {
  addingKey.value = item.model
  try {
    await optionsApi.createModel({ name: item.label, category: 'gpu', buyback_model: item.model })
    await meta.reloadModels()
    ElMessage.success(t('catalog.buybackAdded', { name: item.label }))
  } catch { /* 拦截器已提示 */ } finally {
    addingKey.value = ''
  }
}

watch(active, (v) => {
  router.replace({ query: { ...route.query, type: v } })
  loadBoard()
  // 「未填价」只在估价的类型下有，切到别的类型时退回全部，免得列表莫名其妙是空的
  if (filter.value === 'noPrice' && !priced.value) filter.value = 'all'
  loadStock()
})

onMounted(async () => {
  await meta.ensure()
  if (!categories.value.includes(active.value)) active.value = 'gpu'
  loadStock()
  loadBoard()
})

// ---- 增删 ----
const newBrand = ref('')
const newSpec = ref('')
const newModel = reactive({ name: '', price: null })
const adding = reactive({ brand: false, spec: false, model: false })

async function addBrand() {
  const name = newBrand.value.trim()
  if (!name) return
  adding.brand = true
  try {
    await optionsApi.createBrand({ name, category: active.value })
    newBrand.value = ''
    await meta.reloadBrands()
  } finally {
    adding.brand = false
  }
}

async function addSpec() {
  const name = newSpec.value.trim()
  if (!name) return
  adding.spec = true
  try {
    await optionsApi.createSpec({ name, category: active.value })
    newSpec.value = ''
    await meta.reloadSpecs()
  } finally {
    adding.spec = false
  }
}

async function addModel() {
  const name = newModel.name.trim()
  if (!name) return
  adding.model = true
  try {
    await optionsApi.createModel({
      name, category: active.value, expected_price: priced.value && !specPriced.value ? newModel.price ?? null : null
    })
    newModel.name = ''
    newModel.price = null
    await meta.reloadModels()
  } finally {
    adding.model = false
  }
}

// 删只删字典：已经录进货里的名字原样留着，只是以后选不到（后端 src/catalog.py）
async function confirmRemove(name) {
  try {
    await ElMessageBox.confirm(t('catalog.removeConfirm', { name }), t('common.delete'), { type: 'warning' })
    return true
  } catch { return false }
}
async function removeBrand(b) {
  if (!(await confirmRemove(b.name))) return
  await optionsApi.removeBrand(b.id)
  await meta.reloadBrands()
}
async function removeModel(m) {
  if (!(await confirmRemove(m.name))) return
  await optionsApi.removeModel(m.id)
  // 价表里这个型号的那一行随外键删了，一起重拉
  await Promise.all([meta.reloadModels(), specPriced.value ? meta.reloadSpecs() : null])
}
async function removeSpec(x) {
  if (!(await confirmRemove(x.name))) return
  await optionsApi.removeSpec(x.id)
  await meta.reloadSpecs()
}

// 改价：存完把返回值贴回 meta 里那一行，详情页的下拉与预计提示跟着就是新价，不必整份重拉
async function savePrice(row, value) {
  const price = value === undefined || value === null || value === '' ? null : Number(value)
  if (price === row.expected_price) return
  const res = await optionsApi.updateModelPrice(row.id, price)
  const target = meta.models.find((m) => m.id === row.id)
  if (target) target.expected_price = res.expected_price
  ElMessage.success(t('catalog.priceSaved'))
}

// 拨置顶 / 可选：与改价同一个路数，存完把返回值贴回 meta 里那一行，录入下拉马上跟着变。
// 开关绑的是 :model-value，没存成功时 meta 没动，开关自己就弹回原位
async function saveFlag(row, key, value) {
  try {
    const res = await optionsApi.updateModelFlags(row.id, { [key]: value })
    const target = meta.models.find((m) => m.id === row.id)
    if (target) target[key] = res[key]
    ElMessage.success(t('common.saved'))
  } catch { /* 拦截器已提示 */ }
}

// 改一格：同样直接改 meta 里的价表，详情页容量下拉上的单价与预计提示马上跟着变
async function saveSpecPrice(row, spec, value) {
  const price = value === undefined || value === null || value === '' ? null : Number(value)
  if (price === (row.specPrice[spec.id] ?? null)) return
  const res = await optionsApi.setSpecPrice(row.id, spec.id, price)
  const rest = meta.specPrices.filter((x) => !(x.model_id === row.id && x.spec_id === spec.id))
  if (res.expected_price !== null) rest.push({ model_id: row.id, spec_id: spec.id, expected_price: res.expected_price })
  meta.specPrices = rest
  ElMessage.success(t('catalog.priceSaved'))
}
</script>

<style scoped>
.tabs-row { margin-bottom: 16px; }
.catalog-tabs :deep(.el-tabs__content) { display: none; }
.catalog-tabs :deep(.el-tabs__header) { margin-bottom: 0; }
.catalog-tabs :deep(.el-tabs__nav-wrap::after) { background-color: var(--pcr-border); }

/* 品牌只是一串名字，给固定窄栏；型号表吃掉剩下的宽度 */
.catalog-grid { display: grid; grid-template-columns: 300px minmax(0, 1fr); gap: 16px; align-items: start; }
.side { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.pane {
  padding: 14px 16px 16px;
  border: 1px solid var(--pcr-border);
  border-radius: 8px;
  background: var(--pcr-card);
  min-width: 0;
}
.pane-head { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; min-height: 28px; margin-bottom: 12px; }
.pane-title { font-size: 14px; font-weight: 600; color: var(--pcr-text); }
.pane-head .pd-count { margin-left: 0; }
.summary { margin-left: auto; display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.missing-flag { border: 0; cursor: pointer; font: inherit; font-size: 12px; }
.missing-flag:hover { background: rgba(230, 162, 60, 0.2); }

.add-row { display: flex; gap: 8px; }
.buyback-pane { margin-top: 16px; }
.bind-select { width: 100%; }
.bind-select--card { margin-bottom: 8px; }
.opt-price { float: right; margin-left: 12px; color: var(--pcr-text-dim); font-size: 12px; }
.model-card__flags { display: flex; gap: 16px; margin-top: 8px; }
.flag-toggle { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--pcr-text-dim); cursor: pointer; }
.add-price { width: 160px; flex: 0 0 auto; }
.add-price :deep(.el-input__inner) { text-align: left; }

.chip-cloud { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 12px; max-height: 560px; overflow-y: auto; }
.chip {
  display: inline-flex; align-items: center; gap: 2px;
  padding: 0 4px 0 10px; height: 26px;
  border: 1px solid var(--pcr-border); border-radius: 13px;
  background: rgba(255, 255, 255, 0.03);
  font-size: 13px; color: var(--pcr-text);
}
.chip-del {
  display: inline-flex; align-items: center; justify-content: center;
  width: 18px; height: 18px; padding: 0; border: 0; border-radius: 50%;
  background: transparent; color: var(--pcr-text-dim); cursor: pointer;
  opacity: 0; transition: opacity 0.15s, background-color 0.15s;
}
.chip:hover .chip-del, .chip-del:focus-visible { opacity: 1; }
.chip-del:hover { background: rgba(245, 108, 108, 0.18); color: var(--pcr-loss); }
.empty { width: 100%; padding: 16px 0; text-align: center; font-size: 13px; }

.toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 12px; }
.search { width: 200px; }
.add-model { margin-left: auto; }
.add-model .el-input { width: 200px; }

.price-input { width: 100%; }
.price-input :deep(.el-input__inner) { text-align: left; }
/* 有货没价：输入框描一圈警告色，和顶上的「缺 n 件」对得上 */
.price-input.is-missing :deep(.el-input__wrapper) { box-shadow: 0 0 0 1px rgba(230, 162, 60, 0.7) inset; }
.stock { display: inline-flex; flex-wrap: wrap; gap: 6px; }
.stock-tag {
  padding: 0 7px; border-radius: 8px;
  background: rgba(91, 140, 255, 0.12); color: #cbd5e1;
  font-size: 12px; line-height: 20px; white-space: nowrap;
}
.th-hint { border-bottom: 1px dashed #5b667a; cursor: help; }
.cell-stock { margin-top: 2px; font-size: 11px; line-height: 14px; }
/* 卡片里的价表：每个规格一格，标题在上 */
.spec-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(104px, 1fr)); gap: 8px; }
.spec-cell { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.spec-cell__k { font-size: 12px; color: var(--pcr-text); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
/* 没货的型号只是候选，压暗一档，让手上有货的那几行先跳出来 */
:deep(.row-idle) td.el-table__cell { color: var(--pcr-text-dim); }

.model-cards { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; min-height: 60px; }
.model-card {
  border: 1px solid var(--pcr-border); border-radius: 8px; padding: 10px 12px;
  display: flex; flex-direction: column; gap: 8px; min-width: 0;
}
.model-card.is-missing { border-color: rgba(230, 162, 60, 0.5); }
.model-card.is-idle .model-card__head b { color: var(--pcr-text-dim); }
.model-card__head { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; color: var(--pcr-text); }
.model-card__head b { font-weight: 600; overflow-wrap: anywhere; }
.model-card__del { margin-left: auto; }
.model-card__meta { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 12px; }
.model-card__meta b { color: var(--pcr-text); font-weight: 500; }
.model-cards .empty { grid-column: 1 / -1; }

/* 触屏没有悬浮：品牌的删除叉常显，热区也放大 */
@media (hover: none) {
  .add-row .el-button { min-width: 48px; }
  .chip { height: 32px; border-radius: 16px; }
  .chip-del { opacity: 1; width: 26px; height: 26px; }
}

@media (max-width: 1200px) {
  .catalog-grid { grid-template-columns: minmax(0, 1fr); }
  .chip-cloud { max-height: none; }
}

@media (max-width: 768px) {
  .pane { padding: 12px; }
  .summary { margin-left: 0; width: 100%; }
  .search { width: auto; flex: 1 1 100%; }
  .filter { width: 100%; display: flex; }
  .filter :deep(.el-radio-button) { flex: 1; }
  .filter :deep(.el-radio-button__inner) { width: 100%; }
  .add-model { margin-left: 0; width: 100%; flex-wrap: wrap; }
  .add-model .el-input { width: auto; flex: 1 1 100%; }
  .add-price { flex: 1 1 0; width: auto; }
  .model-cards { grid-template-columns: minmax(0, 1fr); }
}
</style>
