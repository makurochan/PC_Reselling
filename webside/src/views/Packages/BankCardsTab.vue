<template>
  <!-- 收款银行卡：登记回款打进哪几张卡，各卡收到多少。卡号存完整号码，操作里的「复制」把
       开户行、户名、卡号三行一起复制，要报给买家时直接粘过去。删除在编辑弹窗里；收过回款的卡删不掉（后端 api/paybacks_api.py）。
       页面上不再有启用 / 停用：存的时候一律按启用提交，老库里停用过的卡编辑一次就回来了 -->
  <div>

    <el-card shadow="never" class="table-card">
      <div v-if="isMobile" class="b-list">
        <div v-for="row in items" :key="row.id" class="b-item">
          <div class="b-head">
            <b>{{ row.bank }}</b>
            <span v-if="row.holder">{{ row.holder }}</span>
          </div>
          <div class="b-no pcr-mono">{{ groupCardNo(row.card_no) }}</div>
          <div class="b-line pcr-dim">
            {{ t('bankCard.received') }} <b class="pcr-mono">{{ cny(row.received) }}</b>
            · {{ t('bankCard.countN', { n: row.payback_count }) }}
            <template v-if="row.last_pay_date"> · {{ row.last_pay_date }}</template>
          </div>
          <div v-if="row.note" class="b-line pcr-dim">{{ row.note }}</div>
          <div class="b-actions">
            <el-button size="small" :icon="CopyDocument" @click="copy(cardText(row))">{{ t('common.copy') }}</el-button>
            <el-button size="small" :icon="EditPen" @click="openEditor(row)">{{ t('common.edit') }}</el-button>
          </div>
        </div>
      </div>

      <el-table v-else :data="items" class="pcr-table" size="small" empty-text=" ">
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
        <el-table-column :label="t('common.actions')" width="190" align="center">
          <template #default="{ row }">
            <el-button size="small" :icon="CopyDocument" @click="copy(cardText(row))">{{ t('common.copy') }}</el-button>
            <el-button size="small" :icon="EditPen" @click="openEditor(row)">{{ t('common.edit') }}</el-button>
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
      </el-form>
      <template #footer>
        <div class="footer">
          <!-- 收过回款的卡删不掉：按钮照样摆着但点不了，悬停说明原因 -->
          <el-button v-if="form.id" type="danger" plain :icon="Delete" :disabled="form.payback_count > 0"
            :title="form.payback_count ? t('bankCard.cannotDelete') : ''" @click="remove(form)">{{ t('common.delete') }}</el-button>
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
import { CopyDocument, Delete, EditPen } from '@element-plus/icons-vue'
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
const form = reactive({ id: null, bank: '', holder: '', card_no: '', note: '', payback_count: 0 })

function openEditor(row = null) {
  Object.assign(form, {
    id: row?.id ?? null,
    bank: row?.bank ?? '',
    holder: row?.holder ?? '',
    card_no: row ? groupCardNo(row.card_no) : '',
    note: row?.note ?? '',
    payback_count: row?.payback_count ?? 0
  })
  visible.value = true
}

async function save() {
  if (!form.bank.trim() || !form.card_no.trim()) return ElMessage.warning(t('bankCard.required'))
  const payload = { bank: form.bank, holder: form.holder, card_no: form.card_no, note: form.note, is_active: true }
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

// 复制给买家的那段：开户行、户名、卡号各一行，带上标签，粘进聊天里对方一眼看得懂。
// 卡号用库里的完整原号（不带分组空格），对方照着往网银里填不用再删空格；没填户名的那行省掉
function cardText(row) {
  return [
    `${t('bankCard.bank')}：${row.bank}`,
    row.holder ? `${t('bankCard.holder')}：${row.holder}` : null,
    `${t('bankCard.cardNo')}：${row.card_no}`
  ].filter(Boolean).join('\n')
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
// 「新增」按钮在页面那一层的标签条上（index.vue），经 ref 调这里
defineExpose({ openEditor })
</script>

<style scoped>
.sub { font-size: 11px; }
.footer { display: flex; align-items: center; gap: 8px; }
.footer .el-button { margin-left: 0; }
.spacer { flex: 1; }

.b-list { display: flex; flex-direction: column; gap: 8px; }
.b-item {
  padding: 10px 12px; border: 1px solid var(--pcr-border); border-radius: 10px;
  background: rgba(255, 255, 255, 0.015); display: flex; flex-direction: column; gap: 4px; min-width: 0;
}
.b-head { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; color: #e6edf7; }
.b-no { font-size: 15px; color: #e6edf7; overflow-wrap: anywhere; }
.b-line { font-size: 12px; overflow-wrap: anywhere; }
.b-line b { color: var(--pcr-text); }
.b-actions { display: flex; gap: 8px; margin-top: 4px; }
.b-actions .el-button { flex: 1 1 0; margin-left: 0; }

@media (max-width: 768px) {
  .table-card :deep(.el-card__body) { padding: 8px; }
}
</style>
