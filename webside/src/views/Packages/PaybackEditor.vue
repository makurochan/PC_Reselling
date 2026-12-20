<template>
  <!-- 记一笔回款：哪个买家、哪天、多少钱、打进哪张卡。只记流水，不碰包裹的「已回款」标记
       （理由见后端 api/paybacks_api.py）。没有保存按钮，自动保存的做法同 PackageEditor；
       日期和金额填齐之前不落盘。关掉时这一轮存过或删过就发 saved，由页面重拉对账 -->
  <el-dialog v-model="visible" width="520px" :before-close="beforeClose" @closed="onClosed">
    <template #header>
      <div class="dlg-head">
        <span class="dlg-title">{{ form.id ? t('payback.edit') : t('payback.add') }}</span>
        <AutoSaveBadge :saving="autosave.saving.value" :saved-once="autosave.savedOnce.value" />
        <span class="spacer" />
        <el-button v-if="form.id" size="small" type="danger" plain :icon="Delete" :loading="removing" @click="remove">
          {{ t('common.delete') }}
        </el-button>
      </div>
    </template>
    <el-form :model="form" label-position="top">
      <el-row :gutter="12">
        <el-col :xs="24" :sm="12">
          <el-form-item :label="t('payback.buyer')">
            <el-select v-model="form.buyer_id" clearable class="full" :placeholder="t('payback.noBuyer')"
              :no-data-text="t('payback.buyerEmpty')">
              <el-option v-for="b in buyerOptions" :key="b.id" :label="b.name" :value="b.id" />
            </el-select>
          </el-form-item>
        </el-col>
        <el-col :xs="24" :sm="12">
          <el-form-item :label="t('payback.date')" required>
            <el-date-picker v-model="form.pay_date" type="date" value-format="YYYY-MM-DD" class="full"
              :clearable="false" :editable="!isTouch" />
          </el-form-item>
        </el-col>
      </el-row>
      <el-form-item :label="t('payback.amount') + '（' + t('currency.CNY_short') + '）'" required>
        <el-input-number v-model="form.amount_cny" :min="0" :precision="2" :controls="false" inputmode="decimal" class="full" />
        <!-- 新记一笔时预演一下：回完还欠多少。编辑老记录时不算（那笔已经在余额里了） -->
        <div v-if="!form.id && balanceNow != null" class="hint pcr-dim">
          {{ t('payback.before', { amount: cny(balanceNow) }) }}
          <template v-if="form.amount_cny"> → {{ t('payback.after') }} <b class="pcr-mono">{{ cny(balanceNow - form.amount_cny) }}</b></template>
        </div>
      </el-form-item>
      <el-form-item :label="t('payback.bankCard')">
        <el-select v-model="form.bank_card_id" clearable class="full" :placeholder="t('payback.bankCardNone')"
          :no-data-text="t('payback.bankCardEmpty')">
          <el-option v-for="c in cardOptions" :key="c.id" :label="c.label" :value="c.id">
            <span>{{ c.label }}</span>
            <span class="pcr-dim pcr-mono opt-sub">{{ groupCardNo(c.card_no) }}</span>
          </el-option>
        </el-select>
      </el-form-item>
      <el-form-item :label="t('card.note')">
        <el-input v-model="form.note" type="textarea" :rows="2" maxlength="500" />
      </el-form-item>
    </el-form>
  </el-dialog>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessageBox } from 'element-plus'
import { Delete } from '@element-plus/icons-vue'
import { paybacksApi } from '@/api'
import { ElMessage } from '@/utils/notify'
import { cny, todayIso } from '@/utils/format'
import AutoSaveBadge from '@/components/AutoSaveBadge.vue'
import { useAutoSave } from '@/composables/useAutoSave'
import { useIsTouch } from '@/composables/useIsMobile'
import { groupCardNo } from './money'

const props = defineProps({
  buyers: { type: Array, default: () => [] },
  bankCards: { type: Array, default: () => [] },
  // 对账汇总（ledger.buyers），只拿来预演回款后的余额
  books: { type: Array, default: () => [] }
})
const emit = defineEmits(['saved'])
const { t } = useI18n()
const { isTouch } = useIsTouch()

const visible = ref(false)
const removing = ref(false)
// 这次打开之后存过 / 删过没有：有才在关闭时通知页面重拉
let changed = false
const form = reactive({ id: null, buyer_id: null, bank_card_id: null, pay_date: null, amount_cny: null, note: '' })

// 停用的买家 / 卡不再列出，但当前选中的留着，否则框里显示的是一个裸 id
const buyerOptions = computed(() => props.buyers.filter((b) => b.is_active || b.id === form.buyer_id))
const cardOptions = computed(() => props.bankCards.filter((c) => c.is_active || c.id === form.bank_card_id))
const balanceNow = computed(() => props.books.find((b) => (b.id ?? null) === (form.buyer_id || null))?.balance ?? null)

// entry 是对账流水里的回款行；defaults 只给新建用（对账页上选着哪个买家就预选哪个）。
// 新记一笔默认打进上一次用的那张卡：回款基本都进同一张卡
async function open(entry = null, defaults = {}) {
  autosave.pause()
  autosave.savedOnce.value = false
  changed = false
  const lastCard = props.bankCards.filter((c) => c.is_active && c.last_pay_date)
    .sort((a, b) => b.last_pay_date.localeCompare(a.last_pay_date))[0]
  Object.assign(form, {
    id: entry?.id ?? null,
    buyer_id: entry ? (entry.buyer_id ?? null) : (defaults.buyer_id ?? null),
    bank_card_id: entry ? (entry.bank_card_id ?? null) : (lastCard?.id ?? null),
    pay_date: entry?.date ?? todayIso(),
    amount_cny: entry?.amount ?? null,
    note: entry?.note ?? ''
  })
  visible.value = true
  await autosave.begin()
}

// 日期、金额没填齐就先不存：金额框敲到一半是空的，拿去提交只会弹一条校验错误。
// 新记的这笔在填齐之前不会建出来；老记录把金额清空了，库里留着原来的数。
// 用抛错而不是 return 跳过：return 会被 useAutoSave 当成存成功，角标就亮「已自动保存」了
async function doSave() {
  if (!form.pay_date || !(form.amount_cny > 0)) throw new Error('incomplete')
  const payload = {
    buyer_id: form.buyer_id || null,
    bank_card_id: form.bank_card_id || null,
    pay_date: form.pay_date,
    amount_cny: form.amount_cny,
    note: form.note
  }
  if (form.id) {
    await paybacksApi.update(form.id, payload)
  } else {
    const { id } = await paybacksApi.create(payload)
    await autosave.silently(() => { form.id = id })
  }
  changed = true
}

const autosave = useAutoSave(doSave)
watch(form, autosave.schedule, { deep: true })

// 关弹窗（右上角、遮罩、Esc）先把没落盘的改动存完；金额没填就关掉的新记录不会留下
async function beforeClose(done) {
  await autosave.flush()
  if (!form.id && form.amount_cny) ElMessage.warning(t('payback.notSaved'))
  done()
}
function onClosed() {
  autosave.pause()
  if (changed) emit('saved')
}

async function remove() {
  try {
    await ElMessageBox.confirm(t('payback.deleteConfirm'), t('common.delete'), { type: 'warning' })
  } catch { return }
  removing.value = true
  try {
    // 等在途的那次存完再删，别删完又被它建回来 / 写回去
    await autosave.flush()
    autosave.pause()
    await paybacksApi.remove(form.id)
    changed = true
    visible.value = false
    ElMessage.success(t('common.deleted'))
  } catch { /* 拦截器已提示 */ } finally {
    removing.value = false
  }
}

defineExpose({ open })
</script>

<style scoped>
.full { width: 100% !important; }
.hint { margin-top: 4px; font-size: 12px; line-height: 1.6; }
.hint b { color: var(--pcr-text); }
.opt-sub { float: right; margin-left: 12px; font-size: 12px; }
.dlg-head { display: flex; align-items: center; gap: 12px; padding-right: 24px; }
.dlg-title { font-size: 18px; color: var(--el-text-color-primary); }
.spacer { flex: 1; }
</style>
