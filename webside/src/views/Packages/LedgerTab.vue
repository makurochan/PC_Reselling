<template>
  <!-- 回款对账：上面一个买家一张卡（欠款余额 + 累计应收 / 回款），点一张只看他那本账、再点一下
       回到全部（同资金池的按出资人）；下面是流水，照原来手记的表格排：一行一个包裹（单号、每个型号的单价 × 数量、金额），
       回款插在中间，最右一列滚出欠款余额。余额全是后端现算的（api/paybacks_api.py），这里只排版 -->
  <div>
    <div class="page-head">
      <el-tag v-if="buyerKey" closable size="small" type="primary" effect="dark" class="filter-chip"
        @close="emit('update:buyerKey', '')">
        {{ t('payback.buyer') }}：{{ current?.name || t('payback.noBuyer') }}
      </el-tag>
      <div class="head-actions">
        <el-button :icon="Box" @click="emit('add-package', current?.id ?? null)">{{ t('package.add') }}</el-button>
        <el-button type="primary" :icon="Plus" @click="emit('add-payback', current?.id ?? null)">{{ t('payback.add') }}</el-button>
      </div>
    </div>

    <div v-if="ledger.buyers.length" class="buyer-grid">
      <div v-for="b in ledger.buyers" :key="keyOf(b.id)" class="buyer"
        :class="{ 'is-active': keyOf(b.id) === buyerKey, 'is-dimmed': buyerKey && keyOf(b.id) !== buyerKey }"
        @click="toggleBuyer(b)">
        <div class="buyer-head">
          <el-tag size="small" :type="b.id ? 'primary' : 'info'" effect="plain">{{ b.name || t('payback.noBuyer') }}</el-tag>
          <span v-if="!b.is_active" class="pcr-dim sub">{{ t('buyer.inactive') }}</span>
          <el-tooltip v-if="b.unpriced" :content="t('payback.unpricedWarn', { n: b.unpriced })">
            <el-icon class="warn-icon"><WarningFilled /></el-icon>
          </el-tooltip>
          <span class="buyer-count pcr-dim">{{ t('payback.countLine', { p: b.package_count, r: b.payback_count }) }}</span>
        </div>
        <div class="buyer-balance">
          <span class="pcr-dim">{{ t('payback.balance') }}</span>
          <b class="pcr-mono" :class="balanceClass(b.balance)">{{ cny(b.balance) }}</b>
        </div>
        <div class="buyer-metrics">
          <div><span>{{ t('payback.shipped') }}</span><b class="pcr-mono">{{ cny(b.shipped) }}</b></div>
          <div><span>{{ t('payback.paid') }}</span><b class="pcr-mono">{{ cny(b.paid) }}</b></div>
          <div><span>{{ t('payback.lastPay') }}</span><b class="pcr-mono">{{ b.last_pay_date || '—' }}</b></div>
        </div>
      </div>
    </div>

    <el-alert v-if="unpriced" type="warning" :closable="false" show-icon class="mb"
      :title="t('payback.unpricedWarn', { n: unpriced })" />

    <el-card shadow="never" class="table-card">
      <!-- 紧凑宽度（手机 + 平板）换卡片：型号列一多表格就摆不下。同一份数据、同一个点击处理 -->
      <div v-if="isCompact" class="l-list">
        <div v-for="e in entries" :key="e.type + e.id" class="l-item" :class="{ 'is-payback': e.type === 'payback' }"
          @click="onOpen(e)">
          <div class="l-head">
            <span class="pcr-mono" :class="{ 'pcr-dim': e.date_missing }">{{ e.date }}</span>
            <el-tag size="small" :type="e.buyer_id ? 'primary' : 'info'" effect="plain">{{ buyerName(e.buyer_id) }}</el-tag>
            <el-tag v-if="e.type === 'payback'" size="small" type="success" effect="dark">{{ t('payback.tag') }}</el-tag>
            <span v-else class="pcr-mono">{{ e.tracking_no || e.package_no }}</span>
            <b class="l-amount pcr-mono" :class="{ 'pcr-profit': e.type === 'payback' }">{{ amountText(e) }}</b>
          </div>
          <div v-if="e.type === 'package'" class="l-models">
            <span v-for="g in e.models" :key="g.model || ''" class="l-model">
              {{ g.model || t('payback.noModel') }} <b class="pcr-mono">×{{ g.qty }}</b>
              <i class="pcr-mono pcr-dim">@{{ unitText(g) }}</i>
            </span>
            <span v-if="e.contents" class="pcr-dim">{{ e.contents }}</span>
          </div>
          <div v-else class="l-models pcr-dim">
            {{ e.bank_card || t('payback.bankCardNone') }}<template v-if="e.note"> · {{ e.note }}</template>
          </div>
          <div class="l-foot">
            <span class="pcr-dim">{{ buyerKey ? t('payback.balanceCol') : t('payback.balanceOfBuyer') }}</span>
            <b class="pcr-mono" :class="balanceClass(e.balance)">{{ cny(e.balance) }}</b>
          </div>
        </div>
      </div>

      <el-table v-else :data="entries" class="pcr-table ledger-table" size="small" empty-text=" "
        :row-class-name="rowClass" @row-click="onOpen">
        <el-table-column :label="t('payback.dateCol')" width="104">
          <template #default="{ row }">
            <span class="pcr-mono" :class="{ 'pcr-dim': row.date_missing }"
              :title="row.date_missing ? t('payback.dateMissing') : ''">{{ row.date }}</span>
          </template>
        </el-table-column>
        <el-table-column :label="t('payback.buyer')" width="110">
          <template #default="{ row }">
            <span :class="{ 'pcr-dim': !row.buyer_id }">{{ buyerName(row.buyer_id) }}</span>
          </template>
        </el-table-column>
        <el-table-column :label="t('payback.trackingCol')" min-width="220">
          <template #default="{ row }">
            <template v-if="row.type === 'package'">
              <div class="cell-line">
                <span v-if="row.tracking_no" class="pcr-mono">{{ row.tracking_no }}</span>
                <span v-else class="pcr-dim">{{ t('package.trackingNone') }}</span>
                <el-tag v-if="row.paid_back" size="small" type="success" effect="plain">{{ t('package.paidBackYes') }}</el-tag>
              </div>
              <div class="pcr-dim sub ellipsis">
                <span class="pcr-mono">{{ row.package_no }}</span><template v-if="row.contents"> · {{ row.contents }}</template>
              </div>
            </template>
            <template v-else>
              <div class="cell-line">
                <el-tag size="small" type="success" effect="dark">{{ t('payback.tag') }}</el-tag>
                <span :class="{ 'pcr-dim': !row.bank_card }">{{ row.bank_card || t('payback.bankCardNone') }}</span>
              </div>
              <div class="pcr-dim sub ellipsis">
                {{ t('payback.before', { amount: cny(row.balance_before) }) }}<template v-if="row.note"> · {{ row.note }}</template>
              </div>
            </template>
          </template>
        </el-table-column>
        <!-- 每个型号两列：单价 / 数量，对应原来表格里的「4090单价 / 4090数量」 -->
        <el-table-column v-for="m in models" :key="m" :label="m || t('payback.noModel')" align="center">
          <el-table-column :label="t('payback.unitPrice')" align="right" width="96">
            <template #default="{ row }">
              <span v-if="groupOf(row, m)" class="pcr-mono" :class="{ 'warn-text': groupOf(row, m).missing }"
                :title="groupOf(row, m).unit_price == null ? t('payback.pricesMixed') : ''">{{ unitText(groupOf(row, m)) }}</span>
            </template>
          </el-table-column>
          <el-table-column :label="t('payback.qty')" align="center" width="64">
            <template #default="{ row }">
              <span v-if="groupOf(row, m)" class="pcr-mono">{{ groupOf(row, m).qty }}</span>
            </template>
          </el-table-column>
        </el-table-column>
        <el-table-column :label="t('payback.amountCol')" align="right" width="130">
          <template #default="{ row }">
            <span class="pcr-mono" :class="amountClass(row)" :title="amountTitle(row)">{{ amountText(row) }}</span>
          </template>
        </el-table-column>
        <!-- 余额永远是这一行所属买家那本账滚到这里的数，看全部时各行属于不同的账，表头说清楚 -->
        <el-table-column :label="buyerKey ? t('payback.balanceCol') : t('payback.balanceOfBuyer')" align="right" width="140">
          <template #default="{ row }">
            <b class="pcr-mono" :class="balanceClass(row.balance)">{{ cny(row.balance) }}</b>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!entries.length"
        :description="ledger.buyers.length ? t('payback.empty') : t('payback.buyerEmpty')" :image-size="60" />
    </el-card>
  </div>
</template>

<script setup>
import { computed, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Box, Plus, WarningFilled } from '@element-plus/icons-vue'
import { cny } from '@/utils/format'
import { useIsCompact } from '@/composables/useIsMobile'
import { plain } from './money'

const props = defineProps({
  ledger: { type: Object, default: () => ({ buyers: [], entries: [] }) },
  // 只看哪本账：买家 id 的字符串，未指定买家那本是 'none'（null 当不了「选中了」），空串 = 全部
  buyerKey: { type: String, default: '' }
})
const emit = defineEmits(['update:buyerKey', 'open-package', 'open-payback', 'add-package', 'add-payback'])
const { t } = useI18n()
const { isCompact } = useIsCompact()

const keyOf = (id) => (id == null ? 'none' : String(id))
const current = computed(() => props.ledger.buyers.find((b) => keyOf(b.id) === props.buyerKey) || null)
const entries = computed(() => (props.buyerKey
  ? props.ledger.entries.filter((e) => keyOf(e.buyer_id) === props.buyerKey)
  : props.ledger.entries))
const unpriced = computed(() => (current.value
  ? current.value.unpriced
  : props.ledger.buyers.reduce((s, b) => s + (b.unpriced || 0), 0)))
const buyerName = (id) => (id == null ? t('payback.noBuyer')
  : props.ledger.buyers.find((b) => b.id === id)?.name ?? String(id))

function toggleBuyer(b) {
  const key = keyOf(b.id)
  emit('update:buyerKey', key === props.buyerKey ? '' : key)
}

// 只看的那本账没了（刚删 / 刚停用的买家）就退回看全部
watch(() => props.ledger.buyers, (list) => {
  if (props.buyerKey && list.length && !list.some((b) => keyOf(b.id) === props.buyerKey)) emit('update:buyerKey', '')
})

// 这本账里出现过的型号，按件数多的排前面（原来的表格是 4090 / 5090 两组列）
const models = computed(() => {
  const count = new Map()
  for (const e of entries.value) {
    for (const g of e.models || []) count.set(g.model || '', (count.get(g.model || '') || 0) + g.qty)
  }
  return [...count.entries()].sort((a, b) => b[1] - a[1]).map(([m]) => m)
})
const groupOf = (row, model) => (row.models || []).find((g) => (g.model || '') === model)

// 同型号单价不一样时把几个价都列出来，不取平均；有卡连价都没有的打个问号
function unitText(g) {
  const base = g.unit_price != null ? plain(g.unit_price) : g.prices.map(plain).join(' / ')
  return (base || '') + (g.missing ? ' ?' : '')
}

function amountText(e) {
  if (e.type === 'payback') return '−' + cny(e.amount)
  return cny(e.amount)
}
function amountClass(e) {
  if (e.type === 'payback') return 'pcr-profit'
  if (e.amount == null) return 'warn-text'
  return e.amount_source === 'cards' ? 'pcr-dim' : ''
}
function amountTitle(e) {
  if (e.type !== 'package') return ''
  if (e.amount == null) return t('payback.unpricedOne')
  return e.amount_source === 'cards' ? t('package.valueFromCards') : ''
}
// 买家欠着的（正数）标暖色：等人打钱；多打了（负数）标红：要退或抵下一批
const balanceClass = (v) => (v == null ? 'pcr-dim' : v > 0 ? 'owed' : v < 0 ? 'pcr-loss' : '')

const rowClass = ({ row }) => (row.type === 'payback' ? 'is-payback' : '')

function onOpen(e) {
  if (e.type === 'package') emit('open-package', e.id)
  else emit('open-payback', e)
}
</script>

<style scoped>
.page-head { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 12px; }
.head-actions { display: flex; gap: 8px; flex-wrap: wrap; margin-left: auto; }
.mb { margin-bottom: 12px; }
.sub { font-size: 11px; }
.ellipsis { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cell-line { display: flex; align-items: center; gap: 6px; }
.warn-icon { color: #e6a23c; }
.warn-text { color: #e6a23c; }
.owed { color: #e6a23c; }

/* ── 买家卡：样子照资金池的按出资人 ── */
.buyer-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 12px;
  margin-bottom: 12px;
}
.buyer {
  padding: 12px 14px;
  border: 1px solid var(--pcr-border);
  border-radius: 8px;
  background: var(--pcr-card);
  cursor: pointer;
  min-width: 0;
  transition: border-color .15s, opacity .15s, background .15s;
}
.buyer:hover { border-color: #3d5a99; }
.buyer.is-active { border-color: var(--pcr-accent); background: rgba(91, 140, 255, 0.08); }
.buyer.is-dimmed { opacity: 0.6; }
.buyer-head { display: flex; align-items: center; gap: 6px; }
.buyer-count { margin-left: auto; font-size: 12px; }
.buyer-balance { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; margin-top: 10px; }
.buyer-balance span { font-size: 12px; }
.buyer-balance b { font-size: 20px; font-weight: 700; color: var(--pcr-text); overflow-wrap: anywhere; }
.buyer-balance b.owed { color: #e6a23c; }
.buyer-balance b.pcr-loss { color: var(--pcr-loss); }
.buyer-metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  margin-top: 10px;
}
.buyer-metrics > div { display: flex; flex-direction: column; gap: 1px; min-width: 0; }
.buyer-metrics span { font-size: 11px; color: #8a94a6; }
.buyer-metrics b { font-size: 13px; font-weight: 600; color: var(--pcr-text); overflow-wrap: anywhere; }

/* ── 流水表 ── 回款行整行染绿，和包裹行一眼分开（原来表格里回款也是单独一行） */
.ledger-table :deep(.el-table__row) { cursor: pointer; }
.ledger-table :deep(.el-table__row.is-payback > td.el-table__cell) { background: rgba(74, 222, 128, 0.06); }

/* ── 卡片列表（紧凑宽度）── */
.l-list { display: flex; flex-direction: column; gap: 8px; }
.l-item {
  padding: 10px 12px;
  border: 1px solid var(--pcr-border);
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.015);
  min-width: 0;
  cursor: pointer;
}
.l-item.is-payback { background: rgba(74, 222, 128, 0.06); }
.l-item:active { background: rgba(91, 140, 255, 0.08); }
.l-head { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; color: #e6edf7; }
.l-amount { margin-left: auto; font-size: 14px; }
.l-models { display: flex; flex-wrap: wrap; gap: 4px 12px; margin-top: 6px; font-size: 13px; color: #c7d0de; overflow-wrap: anywhere; }
.l-model i { font-style: normal; font-size: 12px; }
.l-foot { display: flex; justify-content: space-between; align-items: baseline; margin-top: 8px; padding-top: 6px; border-top: 1px solid var(--pcr-border); font-size: 12px; }
.l-foot b { font-size: 14px; }

/* 平板：卡片两列 */
@media (min-width: 769px) and (max-width: 1200px) {
  .l-list { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); align-items: start; gap: 10px; }
}
@media (max-width: 768px) {
  .head-actions { width: 100%; }
  .head-actions .el-button { flex: 1 1 40%; margin-left: 0; }
  .buyer-grid { grid-template-columns: minmax(0, 1fr); gap: 8px; }
  .table-card :deep(.el-card__body) { padding: 8px; }
}
</style>
