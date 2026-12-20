<template>
  <!-- 包裹列表：只摆编号、买家、单号、价值、回款没有；装了哪几张卡、其他物品、回款按钮都在编辑弹窗里。
       列表上没有删除——包裹是打过的包的记录，不在页面上删。数据与弹窗都在页面上（index.vue），这里只排版 -->
  <div>
    <div class="page-head">
      <el-radio-group v-model="filter" class="filter">
        <el-radio-button value="all">{{ t('common.all') }} <span class="count">{{ packages.length }}</span></el-radio-button>
        <el-radio-button value="unpaid">{{ t('package.paidBackNo') }} <span class="count">{{ unpaidCount }}</span></el-radio-button>
        <el-radio-button value="paid">{{ t('package.paidBackYes') }} <span class="count">{{ packages.length - unpaidCount }}</span></el-radio-button>
      </el-radio-group>
      <el-button type="primary" :icon="Plus" @click="emit('add')">{{ t('package.add') }}</el-button>
    </div>

    <el-card shadow="never">
      <!-- 窄屏换卡片列表：同一批行、同一组处理函数，不持有自己的状态（理由同库存列表） -->
      <div v-if="isMobile" class="p-list">
        <div v-for="row in shown" :key="row.id" class="p-item">
          <div class="p-head">
            <b class="pcr-mono">{{ row.package_no }}</b>
            <span v-if="row.pack_date" class="pcr-mono pcr-dim">{{ row.pack_date }}</span>
            <el-tag size="small" class="p-paid" :type="row.paid_back ? 'success' : 'info'" :effect="row.paid_back ? 'dark' : 'plain'">
              {{ row.paid_back ? t('package.paidBackYes') : t('package.paidBackNo') }}
            </el-tag>
          </div>
          <div class="p-line">
            <span class="pcr-dim">{{ t('payback.buyer') }}</span>
            <span :class="{ 'pcr-dim': !row.buyer }">{{ row.buyer || t('payback.noBuyer') }}</span>
          </div>
          <div class="p-line">
            <span class="pcr-dim">{{ t('package.trackingNo') }}</span>
            <span v-if="row.tracking_no" class="pcr-mono">{{ row.tracking_no }}</span>
            <span v-else class="pcr-dim">—</span>
          </div>
          <div class="p-line">
            <span class="pcr-dim">{{ t('package.value') }}</span>
            <span class="pcr-mono" :class="{ 'pcr-dim': row.value_cny == null }"
              :title="row.value_cny == null ? t('package.valueFromCards') : ''">{{ cny(shownValue(row)) }}</span>
          </div>
          <div class="p-actions">
            <el-button size="small" :icon="EditPen" @click="emit('open', row)">{{ t('common.edit') }}</el-button>
          </div>
        </div>
      </div>

      <el-table v-else :data="shown" class="pcr-table" size="small" empty-text=" ">
        <el-table-column :label="t('package.packageNo')" width="150">
          <template #default="{ row }">
            <div class="pcr-mono">{{ row.package_no }}</div>
            <div v-if="row.pack_date" class="pcr-mono pcr-dim sub">{{ row.pack_date }}</div>
          </template>
        </el-table-column>
        <el-table-column :label="t('payback.buyer')" min-width="110">
          <template #default="{ row }">
            <span :class="{ 'pcr-dim': !row.buyer }">{{ row.buyer || t('payback.noBuyer') }}</span>
          </template>
        </el-table-column>
        <el-table-column :label="t('package.trackingNo')" min-width="160">
          <template #default="{ row }">
            <span v-if="row.tracking_no" class="pcr-mono">{{ row.tracking_no }}</span>
            <span v-else class="pcr-dim">{{ t('package.trackingNone') }}</span>
          </template>
        </el-table-column>
        <el-table-column :label="t('package.value')" align="right" width="130">
          <template #default="{ row }">
            <!-- 没存价值的（价值框是后来才有的）按里面的卡合计显示，灰字区分 -->
            <span class="pcr-mono" :class="{ 'pcr-dim': row.value_cny == null }"
              :title="row.value_cny == null ? t('package.valueFromCards') : ''">{{ cny(shownValue(row)) }}</span>
          </template>
        </el-table-column>
        <!-- 回款只在编辑弹窗里改（那里是按钮），列表上只读 -->
        <el-table-column :label="t('package.paidBack')" width="100" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="row.paid_back ? 'success' : 'info'" :effect="row.paid_back ? 'dark' : 'plain'">
              {{ row.paid_back ? t('package.paidBackYes') : t('package.paidBackNo') }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="t('common.actions')" width="100" align="center">
          <template #default="{ row }">
            <el-button size="small" :icon="EditPen" @click="emit('open', row)">{{ t('common.edit') }}</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!shown.length" :description="t('package.empty')" :image-size="60" />
    </el-card>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { EditPen, Plus } from '@element-plus/icons-vue'
import { cny } from '@/utils/format'
import { useIsMobile } from '@/composables/useIsMobile'
import { shownValue } from './money'

const props = defineProps({
  packages: { type: Array, default: () => [] }
})
const emit = defineEmits(['open', 'add'])
const { t } = useI18n()
const { isMobile } = useIsMobile()

// 回款筛选在前端做：一个包裹一行，量不大，切筛选不必再请求一次
const filter = ref('all')
const unpaidCount = computed(() => props.packages.filter((p) => !p.paid_back).length)
const shown = computed(() => {
  if (filter.value === 'all') return props.packages
  const want = filter.value === 'paid'
  return props.packages.filter((p) => p.paid_back === want)
})
</script>

<style scoped>
.page-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-bottom: 12px; }
.count { font-size: 11px; opacity: 0.7; margin-left: 2px; }
.sub { font-size: 11px; }

/* ── 卡片列表（手机）── */
.p-list { display: flex; flex-direction: column; gap: 8px; }
.p-item {
  padding: 10px 12px; border: 1px solid var(--pcr-border); border-radius: 10px;
  background: rgba(255, 255, 255, 0.015); display: flex; flex-direction: column; gap: 6px; min-width: 0;
}
.p-head { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; color: #e6edf7; }
.p-paid { margin-left: auto; }
.p-line { display: flex; gap: 8px; font-size: 13px; overflow-wrap: anywhere; }
.p-actions { display: flex; gap: 8px; }
.p-actions .el-button { flex: 1 1 0; margin-left: 0; }

@media (max-width: 768px) {
  .filter { display: flex; width: 100%; }
  .filter :deep(.el-radio-button) { flex: 1 1 0; }
  .filter :deep(.el-radio-button__inner) { width: 100%; }
  :deep(.el-card__body) { padding: 8px; }
}
</style>
