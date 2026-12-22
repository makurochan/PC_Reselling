<template>
  <!-- 已打包：还没发出（没填快递单号）的包裹。发出去的进「回款对账」，在那边点开编辑；
       同一个包裹只在一处出现（口径同后端 packages_api._package_stage）。
       表格照回款对账的流水排：日期、打包编号、买家、每个型号的单价 × 数量、金额，点一行打开编辑弹窗。
       列表上没有删除——包裹是打过的包的记录，不在页面上删。数据与弹窗都在页面上（index.vue），这里只排版 -->
  <div>
    <el-card shadow="never" class="table-card">
      <!-- 紧凑宽度（手机 + 平板）换卡片：型号列一多表格就摆不下。同一批行、同一个点击处理（理由同库存列表） -->
      <div v-if="isCompact" class="l-list">
        <div v-for="row in rows" :key="row.id" class="l-item" @click="emit('open', row)">
          <div class="l-head">
            <span class="pcr-mono" :class="{ 'pcr-dim': !row.pack_date }">{{ row.pack_date || '—' }}</span>
            <el-tag size="small" :type="row.buyer_id ? 'primary' : 'info'" effect="plain">{{ row.buyer || t('payback.noBuyer') }}</el-tag>
            <span class="pcr-mono">{{ row.package_no }}</span>
            <b class="l-amount pcr-mono" :class="amountClass(row)">{{ cny(shownValue(row)) }}</b>
          </div>
          <div class="l-models">
            <span v-for="g in row.groups" :key="g.model || ''" class="l-model">
              {{ g.model || t('payback.noModel') }} <b class="pcr-mono">×{{ g.qty }}</b>
              <i class="pcr-mono pcr-dim">@{{ unitText(g) }}</i>
            </span>
            <span v-if="!row.groups.length" class="pcr-dim">{{ t('package.noCardsShort') }}</span>
          </div>
        </div>
      </div>

      <el-table v-else :data="rows" class="pcr-table packed-table" size="small" empty-text=" "
        @row-click="(row) => emit('open', row)">
        <el-table-column :label="t('payback.dateCol')" width="104">
          <template #default="{ row }">
            <span class="pcr-mono" :class="{ 'pcr-dim': !row.pack_date }">{{ row.pack_date || '—' }}</span>
          </template>
        </el-table-column>
        <el-table-column :label="t('package.packageNo')" width="132">
          <template #default="{ row }"><span class="pcr-mono">{{ row.package_no }}</span></template>
        </el-table-column>
        <el-table-column :label="t('payback.buyer')" width="120">
          <template #default="{ row }">
            <span :class="{ 'pcr-dim': !row.buyer_id }">{{ row.buyer || t('payback.noBuyer') }}</span>
          </template>
        </el-table-column>
        <!-- 每个型号两列：单价 / 数量，与回款对账同一种排法 -->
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
        <!-- 占位列吃掉多出来的宽度：型号紧跟着买家从左边排，金额钉在最右，中间空着 -->
        <el-table-column min-width="1" />
        <el-table-column :label="t('payback.amountCol')" align="right" width="130">
          <template #default="{ row }">
            <span class="pcr-mono" :class="amountClass(row)"
              :title="row.value_cny == null ? t('package.valueFromCards') : ''">{{ cny(shownValue(row)) }}</span>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!rows.length" :description="t('package.emptyPacked')" :image-size="60" />
    </el-card>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { cny } from '@/utils/format'
import { useIsCompact } from '@/composables/useIsMobile'
import { isSent, modelGroups, shownValue, unitText } from './money'

const props = defineProps({
  packages: { type: Array, default: () => [] }
})
// 「新建包裹」在页面那一层的标签条上（index.vue）
const emit = defineEmits(['open'])
const { t } = useI18n()
const { isCompact } = useIsCompact()

// 只列没发出的；型号分组先算好挂在行上，表格每格都要查
const rows = computed(() => props.packages.filter((p) => !isSent(p))
  .map((p) => ({ ...p, groups: modelGroups(p.cards) })))

// 这些包裹里出现过的型号，按件数多的排前面（同回款对账）
const models = computed(() => {
  const count = new Map()
  for (const r of rows.value) {
    for (const g of r.groups) count.set(g.model || '', (count.get(g.model || '') || 0) + g.qty)
  }
  return [...count.entries()].sort((a, b) => b[1] - a[1]).map(([m]) => m)
})
const groupOf = (row, model) => row.groups.find((g) => (g.model || '') === model)

const amountClass = (row) => (shownValue(row) == null ? 'warn-text' : row.value_cny == null ? 'pcr-dim' : '')
</script>

<style scoped>
.warn-text { color: #e6a23c; }

.packed-table :deep(.el-table__row) { cursor: pointer; }

/* ── 卡片列表（紧凑宽度）── 与回款对账的卡片同一套样子 */
.l-list { display: flex; flex-direction: column; gap: 8px; }
.l-item {
  padding: 10px 12px;
  border: 1px solid var(--pcr-border);
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.015);
  min-width: 0;
  cursor: pointer;
}
.l-item:active { background: rgba(91, 140, 255, 0.08); }
.l-head { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; color: #e6edf7; }
.l-amount { margin-left: auto; font-size: 14px; }
.l-models { display: flex; flex-wrap: wrap; gap: 4px 12px; margin-top: 6px; font-size: 13px; color: #c7d0de; overflow-wrap: anywhere; }
.l-model i { font-style: normal; font-size: 12px; }

/* 平板：卡片两列 */
@media (min-width: 769px) and (max-width: 1200px) {
  .l-list { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); align-items: start; gap: 10px; }
}
@media (max-width: 768px) {
  .table-card :deep(.el-card__body) { padding: 8px; }
}
</style>
