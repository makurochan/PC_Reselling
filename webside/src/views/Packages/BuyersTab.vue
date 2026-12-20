<template>
  <!-- 买家：每个买家一本回款账。名下有包裹或回款的删不掉，不再往来的停用——
       包裹与回款弹窗的下拉里不再列出，历史照常显示（后端 api/paybacks_api.py） -->
  <div>
    <div class="page-head">
      <el-button type="primary" :icon="Plus" @click="openEditor()">{{ t('buyer.add') }}</el-button>
    </div>

    <el-card shadow="never" class="table-card">
      <div v-if="isMobile" class="b-list">
        <div v-for="row in items" :key="row.id" class="b-item" :class="{ 'is-off': !row.is_active }" @click="openEditor(row)">
          <div class="b-head">
            <b>{{ row.name }}</b>
            <el-tag v-if="!row.is_active" size="small" type="info">{{ t('buyer.inactive') }}</el-tag>
            <b class="b-balance pcr-mono">{{ cny(balanceOf(row.id)) }}</b>
          </div>
          <div class="b-line pcr-dim">{{ t('payback.countLine', { p: row.package_count, r: row.payback_count }) }}</div>
          <div v-if="row.note" class="b-line pcr-dim">{{ row.note }}</div>
        </div>
      </div>

      <el-table v-else :data="items" class="pcr-table" size="small" empty-text=" " :row-class-name="rowClass">
        <el-table-column :label="t('buyer.name')" min-width="140">
          <template #default="{ row }">{{ row.name }}</template>
        </el-table-column>
        <el-table-column :label="t('card.note')" min-width="200">
          <template #default="{ row }"><span class="pcr-dim">{{ row.note || '' }}</span></template>
        </el-table-column>
        <el-table-column :label="t('payback.packages')" align="center" width="90">
          <template #default="{ row }"><span class="pcr-mono">{{ row.package_count }}</span></template>
        </el-table-column>
        <el-table-column :label="t('payback.paybacks')" align="center" width="90">
          <template #default="{ row }"><span class="pcr-mono">{{ row.payback_count }}</span></template>
        </el-table-column>
        <el-table-column :label="t('payback.balance')" align="right" width="140">
          <template #default="{ row }"><span class="pcr-mono">{{ cny(balanceOf(row.id)) }}</span></template>
        </el-table-column>
        <el-table-column :label="t('buyer.status')" width="90" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="row.is_active ? 'success' : 'info'" effect="plain">
              {{ row.is_active ? t('buyer.active') : t('buyer.inactive') }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="t('common.actions')" width="150" align="center">
          <template #default="{ row }">
            <el-button size="small" :icon="EditPen" @click="openEditor(row)">{{ t('common.edit') }}</el-button>
            <el-button size="small" type="danger" plain :icon="Delete" :disabled="inUse(row)"
              :title="inUse(row) ? t('buyer.cannotDelete') : ''" @click="remove(row)" />
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!items.length" :description="t('buyer.empty')" :image-size="60" />
    </el-card>

    <el-dialog v-model="visible" :title="form.id ? t('buyer.edit') : t('buyer.add')" width="440px">
      <el-form :model="form" label-position="top">
        <el-form-item :label="t('buyer.name')" required>
          <el-input v-model="form.name" maxlength="64" />
        </el-form-item>
        <el-form-item :label="t('card.note')">
          <el-input v-model="form.note" maxlength="255" />
        </el-form-item>
        <el-form-item :label="t('buyer.status')">
          <el-switch v-model="form.is_active" :active-text="t('buyer.active')" :inactive-text="t('buyer.inactive')" />
        </el-form-item>
      </el-form>
      <template #footer>
        <div class="footer">
          <el-button v-if="form.id && isMobile && !inUse(form)" type="danger" plain :icon="Delete"
            @click="remove(form)">{{ t('common.delete') }}</el-button>
          <span class="spacer" />
          <el-button @click="visible = false">{{ t('common.cancel') }}</el-button>
          <el-button type="primary" :loading="saving" @click="save">{{ t('common.save') }}</el-button>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessageBox } from 'element-plus'
import { Delete, EditPen, Plus } from '@element-plus/icons-vue'
import { paybacksApi } from '@/api'
import { ElMessage } from '@/utils/notify'
import { cny } from '@/utils/format'
import { useIsMobile } from '@/composables/useIsMobile'

const props = defineProps({
  items: { type: Array, default: () => [] },
  // 对账汇总（ledger.buyers），欠款余额从这里取，不在买家接口里再算一遍
  books: { type: Array, default: () => [] }
})
const emit = defineEmits(['changed'])
const { t } = useI18n()
const { isMobile } = useIsMobile()

const visible = ref(false)
const saving = ref(false)
const form = reactive({ id: null, name: '', note: '', is_active: true, package_count: 0, payback_count: 0 })

const balanceOf = (id) => props.books.find((b) => b.id === id)?.balance ?? null
const inUse = (row) => Boolean(row.package_count || row.payback_count)
const rowClass = ({ row }) => (row.is_active ? '' : 'is-off')

function openEditor(row = null) {
  Object.assign(form, {
    id: row?.id ?? null,
    name: row?.name ?? '',
    note: row?.note ?? '',
    is_active: row?.is_active ?? true,
    package_count: row?.package_count ?? 0,
    payback_count: row?.payback_count ?? 0
  })
  visible.value = true
}

async function save() {
  if (!form.name.trim()) return ElMessage.warning(t('buyer.nameRequired'))
  const payload = { name: form.name, note: form.note, is_active: form.is_active }
  saving.value = true
  try {
    if (form.id) await paybacksApi.updateBuyer(form.id, payload)
    else await paybacksApi.createBuyer(payload)
    visible.value = false
    ElMessage.success(t('common.saved'))
    emit('changed')
  } catch { /* 拦截器已提示 */ } finally {
    saving.value = false
  }
}

async function remove(row) {
  try {
    await ElMessageBox.confirm(t('buyer.deleteConfirm', { name: row.name }), t('common.delete'), { type: 'warning' })
  } catch { return }
  try {
    await paybacksApi.removeBuyer(row.id)
    visible.value = false
    ElMessage.success(t('common.deleted'))
    emit('changed')
  } catch { /* 拦截器已提示 */ }
}
</script>

<style scoped>
.page-head { display: flex; justify-content: flex-end; margin-bottom: 12px; }
.table-card :deep(.el-table__row.is-off) { opacity: 0.55; }
.footer { display: flex; align-items: center; gap: 8px; }
.footer .el-button { margin-left: 0; }
.spacer { flex: 1; }

.b-list { display: flex; flex-direction: column; gap: 8px; }
.b-item {
  padding: 10px 12px; border: 1px solid var(--pcr-border); border-radius: 10px;
  background: rgba(255, 255, 255, 0.015); display: flex; flex-direction: column; gap: 4px; min-width: 0; cursor: pointer;
}
.b-item.is-off { opacity: 0.55; }
.b-item:active { background: rgba(91, 140, 255, 0.08); }
.b-head { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; color: #e6edf7; }
.b-balance { margin-left: auto; }
.b-line { font-size: 12px; overflow-wrap: anywhere; }

@media (max-width: 768px) {
  .page-head .el-button { width: 100%; }
  .table-card :deep(.el-card__body) { padding: 8px; }
}
</style>
