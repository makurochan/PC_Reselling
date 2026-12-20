<template>
  <!-- 收款银行卡：登记回款打进哪几张卡，各卡收到多少。卡号存完整号码，旁边一个复制按钮，
       要报给买家时不用另找地方抄。收过回款的卡删不掉，只能停用（后端 api/paybacks_api.py） -->
  <div>
    <div class="page-head">
      <el-button type="primary" :icon="Plus" @click="openEditor()">{{ t('bankCard.add') }}</el-button>
    </div>

    <el-card shadow="never" class="table-card">
      <div v-if="isMobile" class="b-list">
        <div v-for="row in items" :key="row.id" class="b-item" :class="{ 'is-off': !row.is_active }">
          <div class="b-head">
            <b>{{ row.bank }}</b>
            <span v-if="row.holder">{{ row.holder }}</span>
            <el-tag v-if="!row.is_active" size="small" type="info">{{ t('bankCard.inactive') }}</el-tag>
          </div>
          <div class="b-no">
            <span class="pcr-mono">{{ groupCardNo(row.card_no) }}</span>
            <el-button text circle size="small" :icon="CopyDocument" @click="copy(row.card_no)" />
          </div>
          <div class="b-line pcr-dim">
            {{ t('bankCard.received') }} <b class="pcr-mono">{{ cny(row.received) }}</b>
            · {{ t('bankCard.countN', { n: row.payback_count }) }}
            <template v-if="row.last_pay_date"> · {{ row.last_pay_date }}</template>
          </div>
          <div v-if="row.note" class="b-line pcr-dim">{{ row.note }}</div>
          <div class="b-actions">
            <el-button size="small" :icon="EditPen" @click="openEditor(row)">{{ t('common.edit') }}</el-button>
          </div>
        </div>
      </div>

      <el-table v-else :data="items" class="pcr-table" size="small" empty-text=" " :row-class-name="rowClass">
        <el-table-column :label="t('bankCard.bank')" min-width="150">
          <template #default="{ row }">
            <div>{{ row.bank }}</div>
            <div v-if="row.note" class="pcr-dim sub">{{ row.note }}</div>
          </template>
        </el-table-column>
        <el-table-column :label="t('bankCard.holder')" min-width="90">
          <template #default="{ row }">{{ row.holder || '—' }}</template>
        </el-table-column>
        <el-table-column :label="t('bankCard.cardNo')" min-width="230">
          <template #default="{ row }">
            <span class="pcr-mono">{{ groupCardNo(row.card_no) }}</span>
            <el-button text circle size="small" :icon="CopyDocument" :title="t('common.copy')" @click="copy(row.card_no)" />
          </template>
        </el-table-column>
        <el-table-column :label="t('bankCard.received')" align="right" width="140">
          <template #default="{ row }"><span class="pcr-mono">{{ cny(row.received) }}</span></template>
        </el-table-column>
        <el-table-column :label="t('bankCard.count')" align="center" width="90">
          <template #default="{ row }"><span class="pcr-mono">{{ row.payback_count }}</span></template>
        </el-table-column>
        <el-table-column :label="t('bankCard.lastPay')" width="110">
          <template #default="{ row }"><span class="pcr-mono">{{ row.last_pay_date || '—' }}</span></template>
        </el-table-column>
        <el-table-column :label="t('bankCard.status')" width="90" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="row.is_active ? 'success' : 'info'" effect="plain">
              {{ row.is_active ? t('bankCard.active') : t('bankCard.inactive') }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="t('common.actions')" width="150" align="center">
          <template #default="{ row }">
            <el-button size="small" :icon="EditPen" @click="openEditor(row)">{{ t('common.edit') }}</el-button>
            <el-button size="small" type="danger" plain :icon="Delete" :disabled="row.payback_count > 0"
              :title="row.payback_count ? t('bankCard.cannotDelete') : ''" @click="remove(row)" />
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!items.length" :description="t('bankCard.empty')" :image-size="60" />
    </el-card>

    <el-dialog v-model="visible" :title="form.id ? t('bankCard.edit') : t('bankCard.add')" width="480px">
      <el-form :model="form" label-position="top">
        <el-form-item :label="t('bankCard.bank')" required>
          <el-input v-model="form.bank" maxlength="64" :placeholder="t('bankCard.bankPlaceholder')" />
        </el-form-item>
        <el-form-item :label="t('bankCard.holder')">
          <el-input v-model="form.holder" maxlength="64" />
        </el-form-item>
        <el-form-item :label="t('bankCard.cardNo')" required>
          <el-input v-model="form.card_no" maxlength="48" inputmode="numeric" class="pcr-mono"
            autocapitalize="off" autocorrect="off" spellcheck="false" />
        </el-form-item>
        <el-form-item :label="t('card.note')">
          <el-input v-model="form.note" maxlength="255" />
        </el-form-item>
        <el-form-item :label="t('bankCard.status')">
          <el-switch v-model="form.is_active" :active-text="t('bankCard.active')" :inactive-text="t('bankCard.inactive')" />
        </el-form-item>
      </el-form>
      <template #footer>
        <div class="footer">
          <el-button v-if="form.id && isMobile && !form.payback_count" type="danger" plain :icon="Delete"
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
import { CopyDocument, Delete, EditPen, Plus } from '@element-plus/icons-vue'
import { paybacksApi } from '@/api'
import { ElMessage } from '@/utils/notify'
import { cny } from '@/utils/format'
import { useIsMobile } from '@/composables/useIsMobile'
import { groupCardNo } from './money'

defineProps({
  items: { type: Array, default: () => [] }
})
const emit = defineEmits(['changed'])
const { t } = useI18n()
const { isMobile } = useIsMobile()

const visible = ref(false)
const saving = ref(false)
const form = reactive({ id: null, bank: '', holder: '', card_no: '', note: '', is_active: true, payback_count: 0 })

const rowClass = ({ row }) => (row.is_active ? '' : 'is-off')

function openEditor(row = null) {
  Object.assign(form, {
    id: row?.id ?? null,
    bank: row?.bank ?? '',
    holder: row?.holder ?? '',
    card_no: row ? groupCardNo(row.card_no) : '',
    note: row?.note ?? '',
    is_active: row?.is_active ?? true,
    payback_count: row?.payback_count ?? 0
  })
  visible.value = true
}

async function save() {
  if (!form.bank.trim() || !form.card_no.trim()) return ElMessage.warning(t('bankCard.required'))
  const payload = { bank: form.bank, holder: form.holder, card_no: form.card_no, note: form.note, is_active: form.is_active }
  saving.value = true
  try {
    if (form.id) await paybacksApi.updateBankCard(form.id, payload)
    else await paybacksApi.createBankCard(payload)
    visible.value = false
    ElMessage.success(t('common.saved'))
    emit('changed')
  } catch { /* 拦截器已提示 */ } finally {
    saving.value = false
  }
}

async function remove(row) {
  try {
    await ElMessageBox.confirm(t('bankCard.deleteConfirm', { name: row.bank }), t('common.delete'), { type: 'warning' })
  } catch { return }
  try {
    await paybacksApi.removeBankCard(row.id)
    visible.value = false
    ElMessage.success(t('common.deleted'))
    emit('changed')
  } catch { /* 拦截器已提示 */ }
}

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
  } catch { /* 复制不了就算了，号码就在眼前 */ }
}
</script>

<style scoped>
.page-head { display: flex; justify-content: flex-end; margin-bottom: 12px; }
.sub { font-size: 11px; }
.table-card :deep(.el-table__row.is-off) { opacity: 0.55; }
.footer { display: flex; align-items: center; gap: 8px; }
.footer .el-button { margin-left: 0; }
.spacer { flex: 1; }

.b-list { display: flex; flex-direction: column; gap: 8px; }
.b-item {
  padding: 10px 12px; border: 1px solid var(--pcr-border); border-radius: 10px;
  background: rgba(255, 255, 255, 0.015); display: flex; flex-direction: column; gap: 4px; min-width: 0;
}
.b-item.is-off { opacity: 0.55; }
.b-head { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; color: #e6edf7; }
.b-no { display: flex; align-items: center; gap: 4px; font-size: 15px; color: #e6edf7; overflow-wrap: anywhere; }
.b-line { font-size: 12px; overflow-wrap: anywhere; }
.b-line b { color: var(--pcr-text); }
.b-actions { display: flex; margin-top: 4px; }
.b-actions .el-button { flex: 1 1 0; }

@media (max-width: 768px) {
  .page-head .el-button { width: 100%; }
  .table-card :deep(.el-card__body) { padding: 8px; }
}
@media (hover: none) {
  .b-no .el-button { width: 36px; height: 36px; }
}
</style>
